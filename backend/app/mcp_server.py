from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from app.core.live_state import collect_live_topology_state
from app.core.safety import find_dangerous_commands, save_config_snapshot
from app.core.session_pool import SessionPool
from app.core.topo_parser import decode_topo_bytes, parse_ensp_topo

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "ensp_load_topology",
        "description": "从本机路径加载华为 eNSP .topo 拓扑文件，解析设备、端口与链路。",
        "inputSchema": {
            "type": "object",
            "properties": {"topo_path": {"type": "string", "description": ".topo 文件绝对路径"}},
            "required": ["topo_path"],
        },
    },
    {
        "name": "ensp_scan_ports",
        "description": "扫描本机 127.0.0.1 开放的 eNSP Console Telnet 端口（默认 2000-2050）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start": {"type": "integer", "default": 2000},
                "end": {"type": "integer", "default": 2050},
            },
        },
    },
    {
        "name": "ensp_connect_all",
        "description": "一键连接当前拓扑中所有可配置 CLI 设备（交换机/路由器/防火墙）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ensp_get_topology",
        "description": "获取当前拓扑的设备清单、端口连线关系及画布实验要求标注。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ensp_get_all_configs",
        "description": "并发采集所有已连接设备的当前运行配置（display current-configuration）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ensp_run_display",
        "description": "在指定设备上执行只读 display 查询命令或 ping 测试。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string"},
                "command": {"type": "string"},
            },
            "required": ["device_name", "command"],
        },
    },
    {
        "name": "ensp_apply_commands",
        "description": "向指定华为设备按顺序下发 VRP 配置命令列表（自动快照与报错检测；禁止高危命令）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string"},
                "commands": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["device_name", "commands"],
        },
    },
    {
        "name": "ensp_save_config",
        "description": "安全保存指定华为设备配置（自动处理 [Y/N] 与文件名提示）。",
        "inputSchema": {
            "type": "object",
            "properties": {"device_name": {"type": "string"}},
            "required": ["device_name"],
        },
    },
    {
        "name": "ensp_refresh_live_state",
        "description": "并发抓取所有已连接设备的接口 UP/DOWN、IP、VLAN 及 STP 根桥/阻塞端口实时状态。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class EnspMcpServer:
    """Minimal zero-dependency JSON-RPC 2.0 stdio MCP Server for local Huawei eNSP automation."""

    def __init__(self) -> None:
        self.pool = SessionPool()

    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "ensp_load_topology":
            p = Path(str(args["topo_path"]))
            if not p.exists():
                return {"error": f"文件不存在: {p}"}
            topo = parse_ensp_topo(decode_topo_bytes(p.read_bytes()), p.name)
            await self.pool.load_topology(topo)
            return self.pool.get_topology_summary()

        if name == "ensp_scan_ports":
            start = int(args.get("start", 2000))
            end = int(args.get("end", 2050))

            async def probe(port: int) -> int | None:
                try:
                    _, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=0.25)
                    w.close()
                    try:
                        await w.wait_closed()
                    except Exception:
                        pass
                    return port
                except Exception:
                    return None

            res = await asyncio.gather(*[probe(pt) for pt in range(start, end + 1)])
            return {"open_ports": [pt for pt in res if pt is not None]}

        if name == "ensp_connect_all":
            return await self.pool.connect_all()

        if name == "ensp_get_topology":
            return self.pool.get_topology_summary()

        if name == "ensp_get_all_configs":
            connected = [d for d in self.pool.list_devices() if d.connected and d.cli_capable]

            async def fetch(dev):
                sess = self.pool.get_session(dev.id)
                assert sess is not None
                cfg = await sess.get_current_configuration(by_ai=True)
                snap = save_config_snapshot(dev.id, dev.name, cfg, label="mcp")
                return dev.name, {"snapshot_id": snap.id, "config": cfg}

            items = await asyncio.gather(*[fetch(d) for d in connected], return_exceptions=True)
            out: dict[str, Any] = {}
            for d, item in zip(connected, items):
                out[d.name] = {"error": str(item)} if isinstance(item, Exception) else item[1]
            return {"device_count": len(out), "configs": out}

        if name == "ensp_run_display":
            dev_name = str(args["device_name"])
            cmd = str(args["command"]).strip()
            sess = self.pool.get_session_by_name(dev_name)
            if not sess or not sess.connected:
                return {"error": f"设备 {dev_name} 未连接"}
            if not cmd.lower().startswith(("display ", "dis ", "ping ", "tracert ")):
                return {"error": "仅允许执行 display / ping / tracert 只读命令"}
            await sess.ensure_user_view(by_ai=True)
            res = await sess.execute_command(cmd, timeout=20.0, by_ai=True, expect_user_view=True)
            return res.model_dump()

        if name == "ensp_apply_commands":
            dev_name = str(args["device_name"])
            commands = [str(c).strip() for c in (args.get("commands") or []) if str(c).strip()]
            dangerous = find_dangerous_commands(commands)
            if dangerous:
                return {"error": f"拒绝执行高危命令: {dangerous}"}
            sess = self.pool.get_session_by_name(dev_name)
            if not sess or not sess.connected:
                return {"error": f"设备 {dev_name} 未连接"}
            pre = await sess.get_current_configuration(by_ai=True)
            save_config_snapshot(sess.device.id, sess.device.name, pre, label="pre-mcp")
            await sess.ensure_user_view(by_ai=True)
            results = []
            for c in commands:
                r = (
                    await sess.save_configuration(by_ai=True)
                    if c.lower() == "save"
                    else await sess.execute_command(c, timeout=15.0, by_ai=True)
                )
                results.append(r.model_dump())
            return {"device": dev_name, "results": results}

        if name == "ensp_save_config":
            dev_name = str(args["device_name"])
            sess = self.pool.get_session_by_name(dev_name)
            if not sess or not sess.connected:
                return {"error": f"设备 {dev_name} 未连接"}
            return (await sess.save_configuration(by_ai=True)).model_dump()

        if name == "ensp_refresh_live_state":
            return await collect_live_topology_state(self.pool)

        return {"error": f"未知工具: {name}"}

    async def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "ensp-ai-copilot", "version": "0.2.0"},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

        if method == "tools/call":
            tname = str(params.get("name", ""))
            targs = params.get("arguments") or {}
            try:
                res = await self.call_tool(tname, targs)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                        "isError": "error" in res,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                }

        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    async def serve_stdio(self) -> None:
        await self.pool.restore_persisted_topology()
        loop = asyncio.get_running_loop()
        try:
            while True:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    req = json.loads(line)
                except json.JSONDecodeError:
                    continue
                resp = await self.handle_request(req)
                if resp is not None:
                    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                    sys.stdout.flush()
        finally:
            await self.pool.disconnect_all()


def run_mcp_stdio() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    server = EnspMcpServer()
    asyncio.run(server.serve_stdio())


if __name__ == "__main__":
    run_mcp_stdio()
