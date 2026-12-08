from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from app.config import APP_VERSION
from app.core.audit_matrix import run_full_network_audit
from app.core.live_state import collect_live_topology_state
from app.core.safety import (
    diff_snapshots,
    find_dangerous_commands,
    generate_rollback_commands,
    get_snapshot,
    list_snapshots,
    save_config_snapshot,
)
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
    {
        "name": "ensp_run_audit",
        "description": "执行全网连通性自动验收矩阵：核查拓扑物理链路 UP/DOWN、路由表/OSPF/BGP/VRRP 摘要，并并发执行跨设备三层接口（可选含 LoopBack 及自定义目标 IP）ping -a 交叉互测，输出验收得分与异常清单。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_loopback": {
                    "type": "boolean",
                    "default": False,
                    "description": "是否将 LoopBack 环回接口纳入跨设备 ping 互测矩阵（默认 false）",
                },
                "custom_targets": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选，额外必测目标 IP 列表（例如 ['8.8.8.8', '10.0.0.1']）",
                },
                "include_live_state": {
                    "type": "boolean",
                    "default": False,
                    "description": "是否在返回中附带完整 live_state 详情（默认 false 以精简上下文）",
                },
            },
        },
    },
    {
        "name": "ensp_list_snapshots",
        "description": "列出当前拓扑下已保存的设备配置快照列表（可按设备名筛选），返回快照 ID、时间、标签与行数。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {
                    "type": "string",
                    "description": "可选，指定设备名称（如 LSW1）；留空则返回全部设备快照",
                }
            },
        },
    },
    {
        "name": "ensp_diff_snapshots",
        "description": "对比两份配置快照的差异，返回标准 unified diff 文本。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "from_snapshot_id": {"type": "string", "description": "基准快照 ID（旧）"},
                "to_snapshot_id": {"type": "string", "description": "对比快照 ID（新）"},
            },
            "required": ["from_snapshot_id", "to_snapshot_id"],
        },
    },
    {
        "name": "ensp_rollback_snapshot",
        "description": "将指定华为设备回滚到历史配置快照。默认 dry_run=true 仅预览自动生成的最小化 VRP 回滚命令；确认后传 dry_run=false 执行回滚、自动留存前后快照并可选保存。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string", "description": "目标设备名称，如 LSW1"},
                "snapshot_id": {"type": "string", "description": "要回滚到的目标快照 ID"},
                "dry_run": {
                    "type": "boolean",
                    "default": True,
                    "description": "true 仅预览生成的回滚命令，false 实际下发执行（默认 true）",
                },
                "commands": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选，自定义覆写要执行的回滚命令列表（留空则自动计算最小回滚命令）",
                },
                "save_after": {
                    "type": "boolean",
                    "default": True,
                    "description": "回滚执行完成后是否自动 save 持久化（默认 true）",
                },
            },
            "required": ["device_name", "snapshot_id"],
        },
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
                snap = save_config_snapshot(
                    dev.id,
                    dev.name,
                    cfg,
                    label="mcp",
                    topo_name=self.pool.topology.topo_name,
                )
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
            save_config_snapshot(
                sess.device.id,
                sess.device.name,
                pre,
                label="pre-mcp",
                topo_name=self.pool.topology.topo_name,
            )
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

        if name == "ensp_run_audit":
            report = await run_full_network_audit(
                self.pool,
                include_loopback=bool(args.get("include_loopback", False)),
                custom_targets=list(args.get("custom_targets") or []),
            )
            if not bool(args.get("include_live_state", False)):
                report.pop("live_state", None)
            return report

        if name == "ensp_list_snapshots":
            dev_name = str(args.get("device_name") or "").strip() or None
            snaps = list_snapshots(device_name=dev_name, topo_name=self.pool.topology.topo_name)
            return {
                "topo_name": self.pool.topology.topo_name,
                "device_name": dev_name,
                "count": len(snaps),
                "snapshots": [s.model_dump() for s in snaps],
            }

        if name == "ensp_diff_snapshots":
            from_id = str(args["from_snapshot_id"]).strip()
            to_id = str(args["to_snapshot_id"]).strip()
            try:
                return diff_snapshots(from_id, to_id, topo_name=self.pool.topology.topo_name).model_dump()
            except KeyError as exc:
                return {"error": str(exc)}

        if name == "ensp_rollback_snapshot":
            dev_name = str(args["device_name"]).strip()
            snap_id = str(args["snapshot_id"]).strip()
            dry_run = bool(args.get("dry_run", True))
            save_after = bool(args.get("save_after", True))
            custom_cmds = args.get("commands")

            sess = self.pool.get_session_by_name(dev_name)
            if not sess or not sess.connected:
                return {"error": f"设备 {dev_name} 未连接，无法回滚"}

            topo_name = self.pool.topology.topo_name
            snap = get_snapshot(snap_id, topo_name=topo_name)
            if not snap:
                return {"error": f"目标快照不存在: {snap_id}"}

            current_cfg = await sess.get_current_configuration(by_ai=True)
            cmds = (
                [str(c).strip() for c in custom_cmds if str(c).strip()]
                if custom_cmds is not None
                else generate_rollback_commands(current_cfg, snap.content)
            )

            dangerous = find_dangerous_commands(cmds)
            if dangerous:
                return {"error": f"回滚命令包含高危操作，已拦截: {dangerous}", "commands": cmds}

            if dry_run:
                return {
                    "device": sess.device.name,
                    "target_snapshot": snap_id,
                    "dry_run": True,
                    "commands": cmds,
                }

            if not cmds:
                return {
                    "device": sess.device.name,
                    "target_snapshot": snap_id,
                    "dry_run": False,
                    "executed": 0,
                    "has_error": False,
                    "results": [],
                    "message": "当前配置与目标快照一致，无需回滚。",
                }

            save_config_snapshot(
                sess.device.id,
                sess.device.name,
                current_cfg,
                label="pre-mcp-rollback",
                topo_name=topo_name,
            )
            await sess.ensure_user_view(by_ai=True)
            results = []
            has_error = False
            for c in cmds:
                r = await sess.execute_command(c, timeout=15.0, by_ai=True)
                results.append(r.model_dump())
                if r.has_error:
                    has_error = True

            if save_after:
                sres = await sess.save_configuration(by_ai=True)
                results.append(sres.model_dump())
                if sres.has_error:
                    has_error = True

            post_cfg = await sess.get_current_configuration(by_ai=True)
            post_snap = save_config_snapshot(
                sess.device.id,
                sess.device.name,
                post_cfg,
                label="post-mcp-rollback",
                topo_name=topo_name,
            )
            return {
                "device": sess.device.name,
                "target_snapshot": snap_id,
                "dry_run": False,
                "executed": len(results),
                "has_error": has_error,
                "post_snapshot_id": post_snap.id,
                "results": results,
            }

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
                    "serverInfo": {"name": "ensp-ai-copilot", "version": APP_VERSION},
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
