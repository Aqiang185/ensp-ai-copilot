import pytest

from app.config import LLMProfile, LLMSettings
from app.core.live_state import (
    parse_display_vlan_ports,
    parse_interface_brief,
    parse_ip_interface_brief,
    parse_stp_brief,
)
from app.mcp_server import EnspMcpServer
from app.core.safety import generate_rollback_commands


def test_live_state_parsers():
    ip_out = """
Interface                         IP Address/Mask      Physical   Protocol
GigabitEthernet0/0/0              1.1.1.1/25           up         up
GigabitEthernet0/0/1              unassigned           up         down
Vlanif10                          192.168.1.254/24     up         up
"""
    parsed_ip = parse_ip_interface_brief(ip_out)
    assert parsed_ip["GigabitEthernet0/0/0"]["ip"] == "1.1.1.1/25"
    assert parsed_ip["GigabitEthernet0/0/0"]["proto"] == "up"
    assert parsed_ip["GigabitEthernet0/0/1"]["ip"] == ""
    assert parsed_ip["GigabitEthernet0/0/1"]["proto"] == "down"
    assert parsed_ip["Vlanif10"]["ip"] == "192.168.1.254/24"

    if_out = """
Interface                   PHY   Protocol InUti OutUti   inErrors  outErrors
Eth0/0/1                    up    up       0%    0%       0         0
GE0/0/2                     down  down     0%    0%       0         0
"""
    parsed_if = parse_interface_brief(if_out)
    assert parsed_if["Ethernet0/0/1"]["phy"] == "up"
    assert parsed_if["GigabitEthernet0/0/2"]["phy"] == "down"

    stp_root_out = """
 MSTID  Port                        Role  STP State     Protection
   0    Ethernet0/0/1               DESI  FORWARDING      NONE
   0    Ethernet0/0/4               DESI  FORWARDING      NONE
"""
    is_root, ports = parse_stp_brief(stp_root_out)
    assert is_root is True
    assert ports["Ethernet0/0/1"]["stp_role"] == "DESI"

    stp_non_root = """
 MSTID  Port                        Role  STP State     Protection
   0    GigabitEthernet0/0/1        ROOT  FORWARDING      NONE
   0    GigabitEthernet0/0/2        ALTE  DISCARDING      NONE
"""
    is_root2, ports2 = parse_stp_brief(stp_non_root)
    assert is_root2 is False
    assert ports2["GigabitEthernet0/0/2"]["stp_state"] == "DISCARDING"

    vlan_out = """
VID  Type    Ports
10   common  UT:Eth0/0/1(U)  Eth0/0/2(U)
             TG:GE0/0/1(U)
"""
    vports = parse_display_vlan_ports(vlan_out)
    assert 10 in vports["Ethernet0/0/1"]
    assert 10 in vports["GigabitEthernet0/0/1"]


def test_generate_rollback_commands():
    old_cfg = """
#
sysname Huawei
#
interface GigabitEthernet0/0/2
#
return
"""
    new_cfg = """
#
sysname Huawei
#
vlan batch 10 20
#
interface GigabitEthernet0/0/2
 description To-AR3
 port link-type trunk
 port trunk allow-pass vlan 10 20
#
return
"""
    cmds = generate_rollback_commands(new_cfg, old_cfg)
    assert cmds[0] == "system-view"
    assert cmds[-1] == "return"
    assert "interface GigabitEthernet0/0/2" in cmds
    assert "undo description" in cmds
    assert "undo port link-type" in cmds
    assert "undo vlan batch 10 20" in cmds


def test_llm_multi_profile_sync():
    s = LLMSettings(
        active_profile_id="p2",
        profiles=[
            LLMProfile(id="p1", name="Fast", base_url="https://a/v1", api_key="k1", model="m1", context_limit=64000),
            LLMProfile(id="p2", name="Strong", base_url="https://b/v1", api_key="k2", model="m2", context_limit=200000),
        ],
    ).ensure_profiles()
    assert s.model == "m2"
    assert s.base_url == "https://b/v1"
    assert s.api_key == "k2"
    assert s.context_limit == 200000


def test_extract_model_context_limit():
    from app.api.routes_settings import _extract_model_context

    assert _extract_model_context({"id": "custom", "context_length": 262144}, "custom") == 262144
    assert _extract_model_context({"id": "custom2", "max_model_len": 32768}, "custom2") == 32768
    assert _extract_model_context({"id": "deepseek-chat"}, "deepseek-chat") == 128000
    assert _extract_model_context({"id": "gemini-2.5-pro"}, "gemini-2.5-pro") == 1000000
    assert _extract_model_context({"id": "claude-3.7-sonnet"}, "claude-3.7-sonnet") == 200000
    assert _extract_model_context({"id": "llama3-8b"}, "llama3-8b") == 32768


@pytest.mark.asyncio
async def test_mcp_server_jsonrpc_handshake():
    srv = EnspMcpServer()
    init_resp = await srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "ensp-ai-copilot"

    tools_resp = await srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert tools_resp is not None
    names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert {"ensp_load_topology", "ensp_scan_ports", "ensp_refresh_live_state", "ensp_apply_commands"}.issubset(names)


def test_parse_vrp_ping_and_topo_isolation():
    from app.core.audit_matrix import parse_vrp_ping
    from app.core.persistence import clear_persisted_chat_history, load_chat_history, save_chat_history

    ok_out = """
  PING 192.168.2.254: 56 data bytes, press CTRL_C to break
    Reply from 192.168.2.254: bytes=56 Sequence=1 ttl=255 time=20 ms
    Reply from 192.168.2.254: bytes=56 Sequence=2 ttl=255 time=10 ms
  --- 192.168.2.254 ping statistics ---
    2 packet(s) transmitted, 2 packet(s) received, 0.00% packet loss
    round-trip min/avg/max = 10/15/20 ms
"""
    p_ok = parse_vrp_ping(ok_out)
    assert p_ok["reachable"] is True
    assert p_ok["loss_pct"] == 0.0
    assert p_ok["avg_ms"] == 15.0

    fail_out = "2 packet(s) transmitted, 0 packet(s) received, 100.00% packet loss"
    p_fail = parse_vrp_ping(fail_out)
    assert p_fail["reachable"] is False
    assert p_fail["loss_pct"] == 100.0

    # Verify per-topology chat history isolation
    save_chat_history([{"role": "user", "content": "topo A msg"}], topo_name="__test_topo_A")
    save_chat_history([{"role": "user", "content": "topo B msg"}], topo_name="__test_topo_B")
    assert load_chat_history("__test_topo_A")[0]["content"] == "topo A msg"
    assert load_chat_history("__test_topo_B")[0]["content"] == "topo B msg"
    clear_persisted_chat_history("__test_topo_A")
    clear_persisted_chat_history("__test_topo_B")
