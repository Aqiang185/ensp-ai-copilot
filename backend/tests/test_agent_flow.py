import asyncio
import json
from types import SimpleNamespace

import pytest

from app.config import LLMSettings, SAMPLES_DIR
from app.core.agent import EnspAgentOrchestrator
from app.core.mock_vrp import MockHuaweiSwitch, MockVrpTelnetServer
from app.core.safety import diff_snapshots, list_snapshots
from app.core.session_pool import SessionPool
from app.core.topo_parser import parse_ensp_topo


def _make_chunk(content=None, tool_calls=None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


def _make_tool_call_delta(index: int, call_id: str, name: str, args: dict):
    return SimpleNamespace(
        index=index,
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)),
    )


class FakeOpenAIClient:
    """Scripted streaming Tool Calling LLM simulating the article's Enterprise VLAN Lab."""

    def __init__(self) -> None:
        self.turn = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.turn += 1
        turn = self.turn

        async def gen():
            if turn == 1:
                yield _make_chunk(
                    tool_calls=[
                        _make_tool_call_delta(0, "c1", "get_topology", {}),
                        _make_tool_call_delta(1, "c2", "get_all_configs", {}),
                    ]
                )
            elif turn == 2:
                yield _make_chunk(content="已完成拓扑与现网配置分析，开始为 LSW1 和 LSW2 下发 VLAN 隔离配置。\n")
                yield _make_chunk(
                    tool_calls=[
                        _make_tool_call_delta(
                            0,
                            "c3",
                            "apply_config_commands",
                            {
                                "device_name": "LSW1",
                                "reason": "配置一楼 VLAN 10/20 与互联 Trunk",
                                "commands": [
                                    "system-view",
                                    "vlan batch 10 20",
                                    "interface Ethernet0/0/1",
                                    "port link-type access",
                                    "port default vlan 10",
                                    "quit",
                                    "interface Ethernet0/0/2",
                                    "port link-type access",
                                    "port default vlan 10",
                                    "quit",
                                    "interface Ethernet0/0/3",
                                    "port link-type access",
                                    "port default vlan 20",
                                    "quit",
                                    "interface Ethernet0/0/5",
                                    "port link-type trunk",
                                    "port trunk allow-pass vlan all",
                                    "quit",
                                    "return",
                                ],
                            },
                        ),
                        _make_tool_call_delta(
                            1,
                            "c4",
                            "apply_config_commands",
                            {
                                "device_name": "LSW2",
                                "reason": "配置二楼 VLAN 30/40 与互联 Trunk",
                                "commands": [
                                    "system-view",
                                    "vlan batch 30 40",
                                    "interface Ethernet0/0/1",
                                    "port link-type access",
                                    "port default vlan 30",
                                    "quit",
                                    "interface Ethernet0/0/2",
                                    "port link-type access",
                                    "port default vlan 40",
                                    "quit",
                                    "interface Ethernet0/0/5",
                                    "port link-type trunk",
                                    "port trunk allow-pass vlan all",
                                    "quit",
                                    "return",
                                ],
                            },
                        ),
                    ]
                )
            elif turn == 3:
                yield _make_chunk(
                    tool_calls=[
                        _make_tool_call_delta(0, "c5", "save_device_config", {"device_name": "LSW1"}),
                        _make_tool_call_delta(1, "c6", "save_device_config", {"device_name": "LSW2"}),
                        _make_tool_call_delta(2, "c7", "run_display_command", {"device_name": "LSW1", "command": "display vlan"}),
                        _make_tool_call_delta(3, "c8", "run_display_command", {"device_name": "LSW2", "command": "display vlan"}),
                    ]
                )
            else:
                yield _make_chunk(content="所有交换机配置已下发、保存并通过 `display vlan` 验证。")

        return gen()


@pytest.mark.asyncio
async def test_agent_end_to_end_enterprise_vlan_lab():
    sw1 = MockHuaweiSwitch("Huawei")
    sw2 = MockHuaweiSwitch("Huawei")
    srv1 = MockVrpTelnetServer("127.0.0.1", 0, sw1)
    srv2 = MockVrpTelnetServer("127.0.0.1", 0, sw2)
    p1 = await srv1.start()
    p2 = await srv2.start()

    pool = SessionPool()
    xml = (SAMPLES_DIR / "enterprise_vlan.topo").read_text(encoding="utf-8")
    topo = parse_ensp_topo(xml, "enterprise_vlan.topo")
    for d in topo.devices:
        if d.name == "LSW1":
            d.port = p1
        elif d.name == "LSW2":
            d.port = p2

    await pool.load_topology(topo)
    await pool.connect_all()

    events: list[dict] = []

    async def emit(ev: dict):
        events.append(ev)

    try:
        orch = EnspAgentOrchestrator(
            pool=pool,
            settings=LLMSettings(api_key="test-key", model="mock-model"),
            client=FakeOpenAIClient(),  # type: ignore[arg-type]
        )
        reply = await orch.run(
            prompt="按实验要求配置 VLAN 10/20/30/40 隔离",
            history=[],
            mode="deep",
            images=[],
            auto_approve=True,
            emit=emit,
            cancel_event=asyncio.Event(),
        )

        assert "验证" in reply
        # Verify switch states directly!
        assert {1, 10, 20}.issubset(sw1.vlans)
        assert sw1.interfaces["Ethernet0/0/1"].default_vlan == 10
        assert sw1.interfaces["Ethernet0/0/2"].default_vlan == 10
        assert sw1.interfaces["Ethernet0/0/3"].default_vlan == 20
        assert sw1.interfaces["Ethernet0/0/5"].link_type == "trunk"
        assert sw1.interfaces["Ethernet0/0/5"].trunk_all is True

        assert {1, 30, 40}.issubset(sw2.vlans)
        assert sw2.interfaces["Ethernet0/0/1"].default_vlan == 30
        assert sw2.interfaces["Ethernet0/0/2"].default_vlan == 40
        assert sw2.interfaces["Ethernet0/0/5"].link_type == "trunk"
        assert sw2.interfaces["Ethernet0/0/5"].trunk_all is True

        # Verify save succeeded on both
        assert "vlan batch 10 20" in sw1.saved_config
        assert "vlan batch 30 40" in sw2.saved_config

        # Verify snapshots and diff exist
        snaps = list_snapshots("LSW1")
        assert len(snaps) >= 2
        diff = diff_snapshots(snaps[1].id, snaps[0].id)
        assert "+vlan batch 10 20" in diff.diff

        # Verify progress events emitted with zero errors
        cmd_errors = [e for e in events if e.get("type") == "cmd_progress" and e.get("status") == "error"]
        assert cmd_errors == []
    finally:
        await pool.disconnect_all()
        await srv1.stop()
        await srv2.stop()
