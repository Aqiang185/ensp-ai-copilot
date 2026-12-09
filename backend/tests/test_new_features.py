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
async def test_app_info_and_semver_parser():
    from app.api.routes_settings import _parse_semver, get_app_info

    info = await get_app_info()
    assert info["author"] == "阿强"
    assert info["github_url"] == "https://github.com/Aqiang185/ensp-ai-copilot"
    assert _parse_semver("v0.4.2") > _parse_semver("0.4.1")
    assert _parse_semver("v1.0.0") > _parse_semver("v0.9.9")
    assert _parse_semver("0.4.2") == _parse_semver("v0.4.2")


def test_custom_system_prompt_serialization():
    from app.api.routes_settings import _serialize_settings
    from app.core.prompts import SYSTEM_PROMPT

    s_default = LLMSettings().ensure_profiles()
    ser_def = _serialize_settings(s_default)
    assert ser_def["system_prompt"] == ""
    assert ser_def["default_system_prompt"] == SYSTEM_PROMPT

    s_custom = LLMSettings(system_prompt="你是自定义华为数通助手").ensure_profiles()
    ser_custom = _serialize_settings(s_custom)
    assert ser_custom["system_prompt"] == "你是自定义华为数通助手"
    assert ser_custom["default_system_prompt"] == SYSTEM_PROMPT


@pytest.mark.asyncio
async def test_mcp_server_jsonrpc_handshake():
    srv = EnspMcpServer()
    init_resp = await srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "ensp-ai-copilot"

    tools_resp = await srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert tools_resp is not None
    names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert {
        "ensp_load_topology",
        "ensp_scan_ports",
        "ensp_refresh_live_state",
        "ensp_apply_commands",
        "ensp_run_audit",
        "ensp_list_snapshots",
        "ensp_diff_snapshots",
        "ensp_rollback_snapshot",
    }.issubset(names)


@pytest.mark.asyncio
async def test_mcp_audit_and_snapshot_rollback_flow(tmp_path):
    import json
    from app.core.mock_vrp import MockHuaweiSwitch, MockVrpTelnetServer
    from app.schemas import DeviceInfo, TopologyModel

    sw = MockHuaweiSwitch("LSW_MCP")
    mock_srv = MockVrpTelnetServer("127.0.0.1", 0, sw)
    mock_port = await mock_srv.start()
    try:
        mcp = EnspMcpServer()
        topo = TopologyModel(
            topo_name="__test_mcp_rollback",
            devices=[
                DeviceInfo(
                    id="dev-mcp-1",
                    name="LSW_MCP",
                    model="S3700",
                    role="switch",
                    host="127.0.0.1",
                    port=mock_port,
                    cli_capable=True,
                )
            ],
            links=[],
        )
        await mcp.pool.load_topology(topo)
        await mcp.pool.connect_all()

        # 1. Collect initial baseline snapshot via MCP
        cfg1 = await mcp.call_tool("ensp_get_all_configs", {})
        base_snap_id = cfg1["configs"]["LSW_MCP"]["snapshot_id"]

        # 2. Apply a VLAN change via MCP
        apply_res = await mcp.call_tool(
            "ensp_apply_commands",
            {"device_name": "LSW_MCP", "commands": ["system-view", "vlan batch 50", "return"]},
        )
        assert not any(r["has_error"] for r in apply_res["results"])

        # 3. Collect second snapshot & diff via MCP
        cfg2 = await mcp.call_tool("ensp_get_all_configs", {})
        after_snap_id = cfg2["configs"]["LSW_MCP"]["snapshot_id"]

        list_res = await mcp.call_tool("ensp_list_snapshots", {"device_name": "LSW_MCP"})
        assert list_res["count"] >= 2

        diff_res = await mcp.call_tool(
            "ensp_diff_snapshots",
            {"from_snapshot_id": base_snap_id, "to_snapshot_id": after_snap_id},
        )
        assert "+vlan batch 50" in diff_res["diff"]

        # 4. Dry-run rollback preview via MCP
        preview = await mcp.call_tool(
            "ensp_rollback_snapshot",
            {"device_name": "LSW_MCP", "snapshot_id": base_snap_id, "dry_run": True},
        )
        assert preview["dry_run"] is True
        assert "undo vlan batch 50" in preview["commands"]

        # 5. Execute real rollback via MCP
        exec_res = await mcp.call_tool(
            "ensp_rollback_snapshot",
            {"device_name": "LSW_MCP", "snapshot_id": base_snap_id, "dry_run": False, "save_after": False},
        )
        assert exec_res["dry_run"] is False
        assert exec_res["has_error"] is False
        assert 50 not in sw.vlans

        # 6. Run full network audit via MCP JSON-RPC tools/call
        audit_rpc = await mcp.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {"name": "ensp_run_audit", "arguments": {"include_live_state": False}},
            }
        )
        assert audit_rpc is not None
        assert audit_rpc["result"]["isError"] is False
        audit_data = json.loads(audit_rpc["result"]["content"][0]["text"])
        assert audit_data["connected_devices"] == 1
        assert "live_state" not in audit_data
    finally:
        await mcp.pool.disconnect_all()
        await mock_srv.stop()
        # Cleanup test snapshots directory
        import shutil
        from app.core.safety import _snapshot_dir_for
        shutil.rmtree(_snapshot_dir_for("__test_mcp_rollback"), ignore_errors=True)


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


def test_multi_chat_sessions_lifecycle():
    from app.core.persistence import (
        _sessions_path,
        clear_persisted_chat_history,
        create_chat_session,
        delete_chat_session,
        get_active_chat_session,
        load_chat_sessions,
        rename_chat_session,
        switch_chat_session,
        update_chat_session_messages,
    )

    topo = "__test_multi_sessions"
    try:
        store = load_chat_sessions(topo)
        assert len(store["sessions"]) == 1
        s1_id = store["active_session_id"]

        # Update messages & auto-title on first message
        store = update_chat_session_messages(
            topo,
            s1_id,
            [{"role": "user", "content": "配置核心交换机 VLAN 10 和 OSPF"}],
            auto_title_from="配置核心交换机 VLAN 10 和 OSPF",
        )
        assert get_active_chat_session(store)["title"].startswith("配置核心交换机")

        # Create second independent session
        store, s2 = create_chat_session(topo)
        assert len(store["sessions"]) == 2
        assert store["active_session_id"] == s2["id"]
        assert get_active_chat_session(store)["messages"] == []

        # Rename second session
        store = rename_chat_session(topo, s2["id"], "故障排查窗口")
        assert get_active_chat_session(store)["title"] == "故障排查窗口"

        # Switch back to first session and verify history preserved
        store, s1 = switch_chat_session(topo, s1_id)
        assert s1 is not None
        assert len(s1["messages"]) == 1

        # Delete both sessions -> deleting last creates a fresh empty session
        store = delete_chat_session(topo, s2["id"])
        assert len(store["sessions"]) == 1
        store = delete_chat_session(topo, s1_id)
        assert len(store["sessions"]) == 1
        assert get_active_chat_session(store)["messages"] == []
    finally:
        clear_persisted_chat_history(topo)
        sp = _sessions_path(topo)
        if sp.exists():
            sp.unlink()


@pytest.mark.asyncio
async def test_bgp_vrrp_parsers_and_custom_templates():
    from app.api.routes_settings import (
        PromptTemplateUpsert,
        delete_prompt_template,
        get_prompt_templates,
        upsert_prompt_template,
    )
    from app.core.audit_matrix import parse_bgp_peers, parse_vrrp_brief

    bgp_out = """
 BGP local router ID : 1.1.1.1
 Peer            V          AS  MsgRcvd  MsgSent  OutQ  Up/Down       State PrefRcv
 2.2.2.2         4       65001       12       14     0 00:05:12 Established       3
 3.3.3.3         4       65002        0        0     0 00:00:00      Active       0
"""
    assert parse_bgp_peers(bgp_out) == 1

    vrrp_out = """
VRID  State        Interface                Type     Virtual IP
----------------------------------------------------------------
Total:2     Master:1     Backup:1     Non-active:0
Interface                VRID  State        Admin-VRRP  Virtual IP
Vlanif10                 10    Master       -           192.168.10.254
Vlanif20                 20    Backup       -           192.168.20.254
"""
    groups = parse_vrrp_brief(vrrp_out)
    assert len(groups) == 2
    assert groups[0] == {"interface": "Vlanif10", "vrid": "10", "state": "Master"}
    assert groups[1] == {"interface": "Vlanif20", "vrid": "20", "state": "Backup"}

    # Custom template CRUD roundtrip
    created = await upsert_prompt_template(
        PromptTemplateUpsert(label="__test_bgp_tpl", desc="测试模板", prompt="配置 BGP 与 RR")
    )
    custom = next((t for t in created["templates"] if t["label"] == "__test_bgp_tpl"), None)
    assert custom is not None and custom["builtin"] is False

    listed = await get_prompt_templates()
    assert any(t["id"] == custom["id"] for t in listed["templates"])

    deleted = await delete_prompt_template(custom["id"])
    assert not any(t["id"] == custom["id"] for t in deleted["templates"])


def test_compact_vrp_config_and_session_pool_cache():
    from app.core.safety import compact_vrp_config
    from app.core.session_pool import SessionPool

    raw_cfg = """
!Software Version V200R003C00
#
sysname LSW1
#
vlan batch 10 20
#
aaa
 authentication-scheme default
 authorization-scheme default
 accounting-scheme default
 domain default
 domain default_admin
 local-user admin password cipher %$%$xxxx%$%$
 local-user admin service-type http
#
interface Vlanif10
 ip address 192.168.10.1 255.255.255.0
#
interface Ethernet0/0/1
 port link-type access
 port default vlan 10
#
interface Ethernet0/0/2
#
interface Ethernet0/0/3
#
interface NULL0
#
user-interface con 0
 authentication-mode password
user-interface vty 0 4
#
return
"""
    compacted = compact_vrp_config(raw_cfg)
    assert "sysname LSW1" in compacted
    assert "vlan batch 10 20" in compacted
    assert "interface Vlanif10" in compacted
    assert "192.168.10.1 255.255.255.0" in compacted
    assert "interface Ethernet0/0/1" in compacted
    assert "port default vlan 10" in compacted
    # Noise stripped
    assert "interface Ethernet0/0/2" not in compacted
    assert "interface Ethernet0/0/3" not in compacted
    assert "interface NULL0" not in compacted
    assert "Software Version" not in compacted
    assert "authentication-scheme default" not in compacted
    assert "user-interface vty 0 4" not in compacted

    # SessionPool cache lifecycle
    pool = SessionPool()
    entry = pool.set_cached_config("dev-1", raw_cfg, snapshot_id="snap-1")
    assert entry["snapshot_id"] == "snap-1"
    hit = pool.get_cached_config("dev-1")
    assert hit is not None and hit["hash"] == entry["hash"]

    assert pool.mark_config_dirty("dev-1") == 1
    assert pool.get_cached_config("dev-1") is None

    pool.set_cached_config("dev-1", raw_cfg, snapshot_id="snap-2")
    pool.clear_config_cache()
    assert pool.get_cached_config("dev-1") is None


@pytest.mark.asyncio
async def test_agent_config_cache_and_incremental_diff():
    import asyncio

    from app.config import LLMSettings
    from app.core.agent import EnspAgentOrchestrator
    from app.core.mock_vrp import MockHuaweiSwitch, MockVrpTelnetServer
    from app.core.session_pool import SessionPool
    from app.schemas import DeviceInfo, LinkInfo, TopologyModel

    sw1 = MockHuaweiSwitch("LSW1")
    sw2 = MockHuaweiSwitch("LSW2")
    srv1 = MockVrpTelnetServer("127.0.0.1", 0, sw1)
    srv2 = MockVrpTelnetServer("127.0.0.1", 0, sw2)
    p1 = await srv1.start()
    p2 = await srv2.start()

    pool = SessionPool()
    topo = TopologyModel(
        topo_name="cache_test",
        devices=[
            DeviceInfo(id="d1", name="LSW1", model="S3700", role="switch", host="127.0.0.1", port=p1),
            DeviceInfo(id="d2", name="LSW2", model="S3700", role="switch", host="127.0.0.1", port=p2),
        ],
        links=[
            LinkInfo(
                src_device="LSW1",
                src_interface="Ethernet0/0/5",
                dst_device="LSW2",
                dst_interface="Ethernet0/0/5",
            )
        ],
        raw_notes=["VLAN 10 互通"],
    )
    await pool.load_topology(topo, persist=False)
    await pool.connect_all()

    events: list[dict] = []

    async def emit(ev: dict):
        events.append(ev)

    try:
        orch = EnspAgentOrchestrator(pool=pool, settings=LLMSettings(api_key="test", model="mock"))
        topo_ctx = orch._format_topology_context()
        assert "LSW1" in topo_ctx and "LSW2" in topo_ctx and "Ethernet0/0/5" in topo_ctx and "VLAN 10 互通" in topo_ctx

        seen: dict[str, str] = {}
        cancel = asyncio.Event()

        # 1. First targeted get_device_config -> live fetch, compacted
        res1 = await orch._execute_tool(
            "get_device_config",
            {"device_names": ["LSW1"]},
            emit,
            True,
            cancel,
            seen_config_hashes=seen,
        )
        assert res1["live_fetches"] == 1
        assert res1["cache_hits"] == 0
        assert res1["configs"]["LSW1"]["cached"] is False
        assert res1["configs"]["LSW1"]["compacted"] is True
        assert "LSW1" in seen

        # 2. Second call in same session -> cache hit AND unchanged skip!
        res2 = await orch._execute_tool(
            "get_device_config",
            {"device_names": ["LSW1"]},
            emit,
            True,
            cancel,
            seen_config_hashes=seen,
        )
        assert res2["cache_hits"] == 1
        assert res2["live_fetches"] == 0
        assert res2["unchanged_count"] == 1
        assert res2["configs"]["LSW1"]["status"] == "unchanged"

        # 3. Call with fresh seen dict -> still hits memory cache (0ms, no Telnet) and returns config
        res3 = await orch._execute_tool(
            "get_device_config",
            {"device_names": ["LSW1"]},
            emit,
            True,
            cancel,
            seen_config_hashes={},
        )
        assert res3["cache_hits"] == 1
        assert res3["live_fetches"] == 0
        assert res3["configs"]["LSW1"]["cached"] is True
        assert "config" in res3["configs"]["LSW1"]

        # 4. force_refresh=True bypasses both cache & unchanged
        res4 = await orch._execute_tool(
            "get_device_config",
            {"device_names": ["LSW1"], "force_refresh": True},
            emit,
            True,
            cancel,
            seen_config_hashes=seen,
        )
        assert res4["live_fetches"] == 1
        assert res4["cache_hits"] == 0
        assert "config" in res4["configs"]["LSW1"]

        # 5. get_all_configs reuses LSW1 cache and live-fetches LSW2
        res5 = await orch._execute_tool(
            "get_all_configs",
            {},
            emit,
            True,
            cancel,
            seen_config_hashes=seen,
        )
        assert res5["cache_hits"] == 1
        assert res5["live_fetches"] == 1
        assert res5["configs"]["LSW1"]["status"] == "unchanged"
        assert "config" in res5["configs"]["LSW2"]
    finally:
        await pool.disconnect_all()
        await srv1.stop()
        await srv2.stop()
