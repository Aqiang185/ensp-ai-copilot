from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, Awaitable, Callable

from openai import AsyncOpenAI

from app.config import LLMSettings
from app.core.prompts import DEEP_MODE_ADDON, SIMPLE_MODE_ADDON, SYSTEM_PROMPT
from app.core.safety import compact_vrp_config, find_dangerous_commands, save_config_snapshot
from app.core.session_pool import SessionPool

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_topology",
            "description": "获取当前已加载 eNSP 拓扑的完整设备列表、连接状态、接口连线关系及画布标注信息（注意：拓扑摘要已自动注入系统上下文，通常无需重复调用）。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_device_config",
            "description": "按需获取指定一台或多台已连接 CLI 设备的当前运行配置。内置智能缓存、增量无变化跳过与 VRP 噪音精简；只需查看部分设备时优先用此工具替代 get_all_configs。",
            "parameters": {
                "type": "object",
                "properties": {
                    "device_names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要获取配置的设备名称列表，例如 ['LSW1', 'AR1']",
                    },
                    "force_refresh": {
                        "type": "boolean",
                        "description": "是否强制绕过缓存重新从设备抓取（默认 false）",
                    },
                    "full_raw": {
                        "type": "boolean",
                        "description": "是否返回未经精简的完整原始配置（包含默认 aaa/user-interface/空白接口等，默认 false）",
                    },
                },
                "required": ["device_names"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_all_configs",
            "description": "批量获取所有已连接 CLI 设备的当前运行配置（支持智能缓存、增量无变化跳过与 VRP 默认噪音精简），并自动记录配置快照。若只需查看个别设备，请优先使用 get_device_config。",
            "parameters": {
                "type": "object",
                "properties": {
                    "force_refresh": {
                        "type": "boolean",
                        "description": "是否强制绕过缓存重新从所有设备抓取（默认 false）",
                    },
                    "full_raw": {
                        "type": "boolean",
                        "description": "是否返回未经精简的完整原始配置（默认 false）",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_display_command",
            "description": "在指定华为设备上执行一条只读诊断命令（如 display vlan、display interface brief、display ip routing-table）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "device_name": {"type": "string", "description": "设备名称，如 LSW1"},
                    "command": {"type": "string", "description": "只读查询命令，如 display vlan"},
                },
                "required": ["device_name", "command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_config_commands",
            "description": "在指定华为设备上按顺序执行一组 VRP 配置命令（无需包含 save，保存请使用 save_device_config）。系统会自动先回到用户视图并做好执行前快照。",
            "parameters": {
                "type": "object",
                "properties": {
                    "device_name": {"type": "string", "description": "目标设备名称，如 LSW1"},
                    "commands": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要顺序执行的华为 VRP 命令列表，例如 ['system-view', 'vlan batch 10 20', 'interface Ethernet0/0/1', 'port link-type access', 'port default vlan 10', 'quit', 'return']",
                    },
                    "reason": {"type": "string", "description": "本次配置目的说明"},
                },
                "required": ["device_name", "commands"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_device_config",
            "description": "安全保存指定设备的配置（自动回到用户视图执行 save 并确认 [Y/N]）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "device_name": {"type": "string", "description": "设备名称，如 LSW1"},
                },
                "required": ["device_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ping_from_device",
            "description": "从指定网络设备向目标 IP 发起 ping 测试以验证连通性。",
            "parameters": {
                "type": "object",
                "properties": {
                    "device_name": {"type": "string", "description": "源设备名称"},
                    "target_ip": {"type": "string", "description": "目标 IP 地址"},
                },
                "required": ["device_name", "target_ip"],
            },
        },
    },
]


class ApprovalGate:
    """Coordinates user approval (with optional inline command editing) for config batches."""

    def __init__(self) -> None:
        self._pending: dict[str, asyncio.Future[tuple[bool, list[str] | None]]] = {}

    async def request_approval(
        self,
        emit: EventEmitter,
        device_name: str,
        commands: list[str],
        reason: str,
        dangerous: bool = False,
    ) -> tuple[bool, list[str] | None]:
        plan_id = f"plan-{uuid.uuid4().hex[:8]}"
        fut: asyncio.Future[tuple[bool, list[str] | None]] = asyncio.get_running_loop().create_future()
        self._pending[plan_id] = fut
        await emit(
            {
                "type": "approval_required",
                "plan_id": plan_id,
                "device": device_name,
                "commands": commands,
                "reason": reason,
                "dangerous": dangerous,
            }
        )
        try:
            return await fut
        finally:
            self._pending.pop(plan_id, None)

    def resolve(self, plan_id: str, approved: bool, edited_commands: list[str] | None = None) -> bool:
        fut = self._pending.get(plan_id)
        if fut and not fut.done():
            fut.set_result((approved, edited_commands))
            return True
        return False

    def cancel_all(self) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_result((False, None))
        self._pending.clear()


def _estimate_tokens(text: str) -> int:
    """Fast heuristic token estimator for mixed CJK + ASCII/CLI text."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk * 0.7 + other / 3.8))


def _infer_context_limit(model_name: str) -> int:
    m = (model_name or "").lower()
    if any(k in m for k in ("gemini-2", "gemini-3", "gemini-4", "1m")):
        return 1_000_000
    if any(k in m for k in ("claude-3", "claude-4", "sonnet", "opus")):
        return 200_000
    if any(k in m for k in ("deepseek", "gpt-4o", "gpt-5", "qwen", "kimi", "glm-4")):
        return 128_000
    if any(k in m for k in ("llama3", "mistral", "7b", "8b", "14b")):
        return 32_768
    return 128_000


class EnspAgentOrchestrator:
    """Runs Simple or Deep ReAct network automation loops via OpenAI-compatible Tool Calling."""

    def __init__(
        self,
        pool: SessionPool,
        settings: LLMSettings,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self.pool = pool
        self.settings = settings
        self._client = client
        self.approval_gate = ApprovalGate()

    def _get_client(self) -> AsyncOpenAI:
        if self._client is not None:
            return self._client
        if not self.settings.api_key:
            raise ValueError(
                "尚未配置大模型 API Key。请点击右上角「模型设置」填写 OpenAI 兼容接口的 Base URL、API Key 与模型名称。"
            )
        return AsyncOpenAI(
            api_key=self.settings.api_key,
            base_url=self.settings.base_url.rstrip("/"),
            timeout=90.0,
        )

    def _device_not_found_error(self, dev_name: str) -> dict[str, Any]:
        available = [d.name for d in self.pool.list_devices() if d.connected and d.cli_capable]
        return {
            "error": f"设备 {dev_name} 不存在或未连接。当前已连接的设备列表: {', '.join(available) if available else '无'}"
        }

    def _format_topology_context(self) -> str:
        """Render a compact, token-efficient summary of the currently loaded topology for System Context."""
        summary = self.pool.get_topology_summary()
        topo_name = summary.get("topo_name") or "untitled"
        devices = summary.get("devices") or []
        links = summary.get("links") or []
        notes = summary.get("canvas_notes") or []

        if not devices:
            return f"\n### 当前拓扑上下文（{topo_name}）\n当前尚未加载任何设备。\n"

        lines = [f"\n### 当前拓扑上下文（{topo_name}，共 {len(devices)} 台设备，已自动注入无需重复调用 get_topology）"]
        lines.append("**设备清单**：")
        for d in devices:
            cli_flag = "" if d.get("cli_capable", True) else " [无CLI/PC]"
            conn_flag = "已连接" if d.get("connected") else ("仅标注" if not d.get("cli_capable", True) else "未连接")
            ann = d.get("annotations") or []
            ann_str = f" | 标注: {'; '.join(ann[:3])}" if ann else ""
            lines.append(
                f"- `{d.get('name')}` ({d.get('model')}, {d.get('role')}{cli_flag}, {conn_flag}){ann_str}"
            )

        if links:
            lines.append("**连线关系**：")
            for ln in links[:60]:
                s_if = ln.get("src_interface") or "?"
                d_if = ln.get("dst_interface") or "?"
                lines.append(f"- `{ln.get('src_device')}` {s_if} <-> `{ln.get('dst_device')}` {d_if}")
            if len(links) > 60:
                lines.append(f"- ...（其余 {len(links) - 60} 条连线可用 `get_topology` 查看）")

        if notes:
            lines.append("**画布要求/标注**：")
            for note in notes[:10]:
                txt = str(note).strip()
                if txt:
                    lines.append(f"- {txt[:240]}")

        return "\n".join(lines) + "\n"

    async def _fetch_configs_for_devices(
        self,
        devs: list[Any],
        force_refresh: bool,
        full_raw: bool,
        emit: EventEmitter,
        seen_config_hashes: dict[str, str] | None,
    ) -> tuple[dict[str, Any], int, int, int]:
        """Fetch configs with cache lookup, concurrent live fallback, VRP compaction, and incremental diff."""
        cached_entries: dict[str, dict[str, Any]] = {}
        need_fetch: list[Any] = []
        for dev in devs:
            entry = None if force_refresh else self.pool.get_cached_config(dev.id)
            if entry is not None:
                cached_entries[dev.id] = entry
            else:
                need_fetch.append(dev)

        if cached_entries and not need_fetch:
            await emit(
                {
                    "type": "status",
                    "message": f"命中配置缓存（{len(cached_entries)} 台设备，0ms）",
                }
            )
        elif cached_entries and need_fetch:
            await emit(
                {
                    "type": "status",
                    "message": f"命中 {len(cached_entries)} 台缓存，正在并发采集其余 {len(need_fetch)} 台设备配置...",
                }
            )
        elif need_fetch:
            await emit(
                {
                    "type": "status",
                    "message": f"正在并发采集 {len(need_fetch)} 台设备的配置信息...",
                }
            )

        async def _fetch_one(dev: Any):
            sess = self.pool.get_session(dev.id)
            if not sess:
                return dev.id, dev.name, {"error": "会话不存在"}, None
            cfg = await sess.get_current_configuration(by_ai=True)
            snap = save_config_snapshot(
                dev.id, dev.name, cfg, label="collect", topo_name=self.pool.topology.topo_name
            )
            entry = self.pool.set_cached_config(dev.id, cfg, snapshot_id=snap.id)
            return dev.id, dev.name, None, entry

        fetched_entries: dict[str, dict[str, Any]] = {}
        fetch_errors: dict[str, str] = {}
        if need_fetch:
            raw_results = await asyncio.gather(
                *[_fetch_one(d) for d in need_fetch],
                return_exceptions=True,
            )
            for dev, item in zip(need_fetch, raw_results):
                if isinstance(item, Exception):
                    fetch_errors[dev.id] = str(item)
                else:
                    did, _dname, err_obj, entry = item
                    if err_obj:
                        fetch_errors[did] = err_obj["error"]
                    elif entry is not None:
                        fetched_entries[did] = entry

        configs: dict[str, Any] = {}
        cache_hits = 0
        live_fetches = 0
        unchanged_count = 0

        for dev in devs:
            if dev.id in fetch_errors:
                configs[dev.name] = {"error": fetch_errors[dev.id]}
                continue
            from_cache = dev.id in cached_entries
            entry = cached_entries.get(dev.id) or fetched_entries.get(dev.id)
            if entry is None:
                configs[dev.name] = {"error": "未能获取设备配置"}
                continue

            if from_cache:
                cache_hits += 1
            else:
                live_fetches += 1

            cfg_hash = entry["hash"]
            if (
                seen_config_hashes is not None
                and not force_refresh
                and not full_raw
                and seen_config_hashes.get(dev.name) == cfg_hash
            ):
                unchanged_count += 1
                configs[dev.name] = {
                    "status": "unchanged",
                    "cached": from_cache,
                    "snapshot_id": entry.get("snapshot_id"),
                    "note": "配置自本会话上次查看后无变化，直接参考前文配置即可",
                }
                continue

            if seen_config_hashes is not None:
                seen_config_hashes[dev.name] = cfg_hash

            raw_cfg = entry["config"]
            out_cfg = raw_cfg if full_raw else compact_vrp_config(raw_cfg)
            configs[dev.name] = {
                "snapshot_id": entry.get("snapshot_id"),
                "cached": from_cache,
                "compacted": not full_raw,
                "config": out_cfg,
            }

        return configs, cache_hits, live_fetches, unchanged_count

    async def _execute_tool(
        self,
        name: str,
        args: dict[str, Any],
        emit: EventEmitter,
        auto_approve: bool,
        cancel_event: asyncio.Event,
        seen_config_hashes: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if cancel_event.is_set():
            raise asyncio.CancelledError("任务已停止")

        if name == "get_topology":
            return self.pool.get_topology_summary()

        if name == "get_device_config":
            raw_names = args.get("device_names") or []
            if isinstance(raw_names, str):
                raw_names = [raw_names]
            req_names = [str(n).strip() for n in raw_names if str(n).strip()]
            if not req_names:
                return {"error": "请通过 device_names 指定至少一台设备名称。"}
            force_refresh = bool(args.get("force_refresh", False))
            full_raw = bool(args.get("full_raw", False))

            target_devs = []
            missing_configs: dict[str, Any] = {}
            seen_ids: set[str] = set()
            all_devs = self.pool.list_devices()
            by_lower = {d.name.strip().lower(): d for d in all_devs}

            for rname in req_names:
                dev = by_lower.get(rname.lower())
                if not dev:
                    missing_configs[rname] = self._device_not_found_error(rname)
                elif not dev.cli_capable:
                    missing_configs[dev.name] = {"error": f"{dev.name} 为非 CLI 设备（如虚拟 PC），无 VRP 配置。"}
                elif not dev.connected:
                    missing_configs[dev.name] = {"error": f"设备 {dev.name} 当前未连接，请先在左侧连接设备。"}
                elif dev.id not in seen_ids:
                    seen_ids.add(dev.id)
                    target_devs.append(dev)

            configs: dict[str, Any] = dict(missing_configs)
            cache_hits = live_fetches = unchanged_count = 0
            if target_devs:
                fetched_map, cache_hits, live_fetches, unchanged_count = await self._fetch_configs_for_devices(
                    devs=target_devs,
                    force_refresh=force_refresh,
                    full_raw=full_raw,
                    emit=emit,
                    seen_config_hashes=seen_config_hashes,
                )
                configs.update(fetched_map)

            return {
                "device_count": len(configs),
                "cache_hits": cache_hits,
                "live_fetches": live_fetches,
                "unchanged_count": unchanged_count,
                "configs": configs,
            }

        if name == "get_all_configs":
            connected_devs = [d for d in self.pool.list_devices() if d.connected and d.cli_capable]
            if not connected_devs:
                return {"error": "当前没有已连接的 CLI 设备，请先在左侧连接设备。"}
            force_refresh = bool(args.get("force_refresh", False))
            full_raw = bool(args.get("full_raw", False))
            configs, cache_hits, live_fetches, unchanged_count = await self._fetch_configs_for_devices(
                devs=connected_devs,
                force_refresh=force_refresh,
                full_raw=full_raw,
                emit=emit,
                seen_config_hashes=seen_config_hashes,
            )
            return {
                "device_count": len(configs),
                "cache_hits": cache_hits,
                "live_fetches": live_fetches,
                "unchanged_count": unchanged_count,
                "configs": configs,
            }

        if name == "run_display_command":
            dev_name = str(args.get("device_name", "")).strip()
            cmd = str(args.get("command", "")).strip()
            sess = self.pool.get_session_by_name(dev_name)
            if not sess or not sess.connected:
                return self._device_not_found_error(dev_name)
            if not (cmd.lower().startswith("display") or cmd.lower().startswith("dis ")):
                return {"error": "run_display_command 仅允许执行 display 只读查询命令"}
            await emit(
                {
                    "type": "cmd_progress",
                    "device": dev_name,
                    "command": cmd,
                    "status": "running",
                }
            )
            await sess.ensure_user_view(by_ai=True)
            res = await sess.execute_command(cmd, timeout=15.0, by_ai=True, expect_user_view=True, cancel_event=cancel_event)
            await emit(
                {
                    "type": "cmd_progress",
                    "device": dev_name,
                    "command": cmd,
                    "status": "error" if res.has_error else "ok",
                    "error": res.error_message,
                    "duration_ms": res.duration_ms,
                }
            )
            return res.model_dump()

        if name == "ping_from_device":
            dev_name = str(args.get("device_name", "")).strip()
            target_ip = str(args.get("target_ip", "")).strip()
            sess = self.pool.get_session_by_name(dev_name)
            if not sess or not sess.connected:
                return self._device_not_found_error(dev_name)
            cmd = f"ping -c 3 {target_ip}"
            await sess.ensure_user_view(by_ai=True)
            res = await sess.execute_command(cmd, timeout=20.0, by_ai=True, cancel_event=cancel_event)
            return res.model_dump()

        if name == "apply_config_commands":
            dev_name = str(args.get("device_name", "")).strip()
            raw_cmds = args.get("commands") or []
            commands = [str(c).strip() for c in raw_cmds if str(c).strip()]
            reason = str(args.get("reason", "执行网络配置"))
            sess = self.pool.get_session_by_name(dev_name)
            if not sess or not sess.connected:
                return self._device_not_found_error(dev_name)

            dangerous = find_dangerous_commands(commands)
            needs_approval = bool(dangerous) or (not auto_approve)
            if needs_approval:
                approved, edited = await self.approval_gate.request_approval(
                    emit=emit,
                    device_name=dev_name,
                    commands=commands,
                    reason=f"{reason}（包含高危命令: {', '.join(dangerous)}）" if dangerous else reason,
                    dangerous=bool(dangerous),
                )
                if not approved:
                    return {
                        "device": dev_name,
                        "status": "rejected_by_user",
                        "message": "用户拒绝了本次配置下发。",
                    }
                if edited is not None:
                    commands = [str(c).strip() for c in edited if str(c).strip()]
                    if not commands:
                        return {
                            "device": dev_name,
                            "status": "rejected_by_user",
                            "message": "编辑后的命令列表为空，已取消下发。",
                        }

            # Take pre-change snapshot (reuse fresh <=30s cache to avoid redundant Telnet pull)
            try:
                cached_pre = self.pool.get_cached_config(sess.device.id, max_age_s=30.0)
                if cached_pre is not None:
                    pre_cfg = cached_pre["config"]
                else:
                    pre_cfg = await sess.get_current_configuration(by_ai=True)
                pre_snap = save_config_snapshot(
                    sess.device.id,
                    sess.device.name,
                    pre_cfg,
                    label="pre-ai",
                    topo_name=self.pool.topology.topo_name,
                )
                pre_snap_id = pre_snap.id
            except Exception:
                pre_snap_id = None

            # Mark dirty before applying mutations so any cancel/failure won't serve stale cache
            self.pool.mark_config_dirty(sess.device.id)
            await sess.ensure_user_view(by_ai=True)
            results: list[dict[str, Any]] = []
            had_error = False

            for cmd in commands:
                if cancel_event.is_set():
                    raise asyncio.CancelledError("任务已停止")

                # Intercept accidental 'save' inside config batch
                if cmd.lower() == "save":
                    await emit({"type": "cmd_progress", "device": dev_name, "command": "save", "status": "running"})
                    res = await sess.save_configuration(by_ai=True, cancel_event=cancel_event)
                else:
                    await emit({"type": "cmd_progress", "device": dev_name, "command": cmd, "status": "running"})
                    res = await sess.execute_command(cmd, timeout=15.0, by_ai=True, cancel_event=cancel_event)

                await emit(
                    {
                        "type": "cmd_progress",
                        "device": dev_name,
                        "command": cmd,
                        "status": "error" if res.has_error else "ok",
                        "error": res.error_message,
                        "duration_ms": res.duration_ms,
                    }
                )
                results.append(res.model_dump())
                if res.has_error:
                    had_error = True

            # Post-change snapshot & refresh cache with latest config
            try:
                post_cfg = await sess.get_current_configuration(by_ai=True)
                post_snap = save_config_snapshot(
                    sess.device.id,
                    sess.device.name,
                    post_cfg,
                    label="post-ai",
                    topo_name=self.pool.topology.topo_name,
                )
                post_snap_id = post_snap.id
                self.pool.set_cached_config(sess.device.id, post_cfg, snapshot_id=post_snap_id)
            except Exception:
                post_snap_id = None
                self.pool.mark_config_dirty(sess.device.id)

            await emit({"type": "device_done", "device": dev_name, "has_error": had_error})
            return {
                "device": dev_name,
                "pre_snapshot_id": pre_snap_id,
                "post_snapshot_id": post_snap_id,
                "has_error": had_error,
                "results": results,
            }

        if name == "save_device_config":
            dev_name = str(args.get("device_name", "")).strip()
            sess = self.pool.get_session_by_name(dev_name)
            if not sess or not sess.connected:
                return self._device_not_found_error(dev_name)
            await emit({"type": "cmd_progress", "device": dev_name, "command": "save", "status": "running"})
            res = await sess.save_configuration(by_ai=True, cancel_event=cancel_event)
            await emit(
                {
                    "type": "cmd_progress",
                    "device": dev_name,
                    "command": "save",
                    "status": "error" if res.has_error else "ok",
                    "error": res.error_message,
                    "duration_ms": res.duration_ms,
                }
            )
            return res.model_dump()

        return {"error": f"未知工具: {name}"}

    async def _create_stream(self, client: AsyncOpenAI, **kwargs: Any):
        """Create streaming completion with include_usage=True, falling back if gateway rejects stream_options."""
        try:
            return await client.chat.completions.create(
                **kwargs,
                stream=True,
                stream_options={"include_usage": True},
            )
        except Exception as exc:
            err_l = str(exc).lower()
            if "stream_options" in err_l or "include_usage" in err_l or "unrecognized" in err_l or "400" in err_l:
                return await client.chat.completions.create(**kwargs, stream=True)
            raise

    async def run(
        self,
        prompt: str,
        history: list[dict[str, Any]],
        mode: str,
        images: list[str],
        auto_approve: bool,
        emit: EventEmitter,
        cancel_event: asyncio.Event,
        session_usage: dict[str, int] | None = None,
        seen_config_hashes: dict[str, str] | None = None,
    ) -> str:
        client = self._get_client()
        base_sys_prompt = (self.settings.system_prompt or "").strip() or SYSTEM_PROMPT
        topo_ctx = self._format_topology_context()
        sys_prompt = (
            base_sys_prompt
            + "\n"
            + (DEEP_MODE_ADDON if mode == "deep" else SIMPLE_MODE_ADDON)
            + "\n"
            + topo_ctx
        )
        max_turns = self.settings.max_agent_turns if mode == "deep" else min(6, self.settings.max_agent_turns)
        context_limit = (
            self.settings.context_limit
            if self.settings.context_limit and self.settings.context_limit >= 4096
            else _infer_context_limit(self.settings.model)
        )
        if session_usage is None:
            session_usage = {"prompt": 0, "completion": 0, "total": 0}

        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        for h in history[-12:]:
            if h.get("role") in ("user", "assistant") and h.get("content"):
                messages.append({"role": h["role"], "content": h["content"]})

        if images:
            content_parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            for img in images:
                content_parts.append({"type": "image_url", "image_url": {"url": img}})
            messages.append({"role": "user", "content": content_parts})
        else:
            messages.append({"role": "user", "content": prompt})

        final_text = ""
        ended_with_tool_calls = False
        run_t0 = time.monotonic()

        async def emit_usage(
            turn_prompt: int,
            turn_comp: int,
            tps: float,
            ttft_ms: int | None,
            estimated: bool,
            live_add: bool = False,
        ) -> None:
            s_prompt = session_usage["prompt"] + (turn_prompt if live_add else 0)
            s_comp = session_usage["completion"] + (turn_comp if live_add else 0)
            s_total = s_prompt + s_comp
            await emit(
                {
                    "type": "usage",
                    "turn_prompt_tokens": turn_prompt,
                    "turn_completion_tokens": turn_comp,
                    "session_prompt_tokens": s_prompt,
                    "session_completion_tokens": s_comp,
                    "session_total_tokens": s_total,
                    "context_tokens": turn_prompt + turn_comp,
                    "context_limit": context_limit,
                    "speed_tps": round(tps, 1),
                    "ttft_ms": ttft_ms,
                    "elapsed_s": round(time.monotonic() - run_t0, 1),
                    "estimated": estimated,
                }
            )

        for turn in range(1, max_turns + 1):
            if cancel_event.is_set():
                raise asyncio.CancelledError("任务已停止")

            ended_with_tool_calls = False
            await emit({"type": "status", "message": f"AI 思考中（第 {turn} 轮）..."})

            est_prompt = _estimate_tokens(json.dumps(messages, ensure_ascii=False)) + _estimate_tokens(
                json.dumps(TOOLS_SCHEMA, ensure_ascii=False)
            )
            turn_t0 = time.monotonic()
            first_token_t: float | None = None
            last_usage_ping = 0.0

            stream = await self._create_stream(
                client,
                model=self.settings.model,
                messages=messages,
                tools=TOOLS_SCHEMA,
                tool_choice="auto",
                temperature=self.settings.temperature,
            )

            turn_content = ""
            turn_reasoning = ""
            turn_tc_text = ""
            tool_calls_acc: dict[int, dict[str, Any]] = {}
            reasoning_chars = 0
            last_reasoning_ping = 0.0
            real_prompt_tokens: int | None = None
            real_comp_tokens: int | None = None

            async for chunk in stream:
                if cancel_event.is_set():
                    raise asyncio.CancelledError("任务已停止")

                chunk_usage = getattr(chunk, "usage", None)
                if chunk_usage is not None:
                    pt = getattr(chunk_usage, "prompt_tokens", None)
                    ct = getattr(chunk_usage, "completion_tokens", None)
                    if isinstance(pt, int) and pt > 0:
                        real_prompt_tokens = pt
                    if isinstance(ct, int) and ct >= 0:
                        real_comp_tokens = ct

                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                reasoning_piece = getattr(delta, "reasoning_content", None)
                if reasoning_piece:
                    if first_token_t is None:
                        first_token_t = time.monotonic()
                    turn_reasoning += reasoning_piece
                    reasoning_chars += len(reasoning_piece)
                    now_ts = time.monotonic()
                    if now_ts - last_reasoning_ping >= 1.5:
                        last_reasoning_ping = now_ts
                        await emit(
                            {
                                "type": "status",
                                "message": f"AI 深度思考中（第 {turn} 轮，已推理 {reasoning_chars} 字）...",
                            }
                        )
                if delta.content:
                    if first_token_t is None:
                        first_token_t = time.monotonic()
                    turn_content += delta.content
                    await emit({"type": "token", "data": delta.content})
                if delta.tool_calls:
                    if first_token_t is None:
                        first_token_t = time.monotonic()
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls_acc:
                            tool_calls_acc[idx] = {
                                "id": tc.id or f"call_{uuid.uuid4().hex[:8]}",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            }
                        if tc.id:
                            tool_calls_acc[idx]["id"] = tc.id
                        if tc.function:
                            if tc.function.name:
                                tool_calls_acc[idx]["function"]["name"] += tc.function.name
                                turn_tc_text += tc.function.name
                            if tc.function.arguments:
                                tool_calls_acc[idx]["function"]["arguments"] += tc.function.arguments
                                turn_tc_text += tc.function.arguments

                # Periodic live speed/token update (~every 0.45s while streaming)
                now_ts = time.monotonic()
                if first_token_t is not None and now_ts - last_usage_ping >= 0.45:
                    last_usage_ping = now_ts
                    live_comp = _estimate_tokens(turn_content + turn_reasoning + turn_tc_text)
                    gen_sec = max(0.05, now_ts - first_token_t)
                    await emit_usage(
                        turn_prompt=real_prompt_tokens or est_prompt,
                        turn_comp=live_comp,
                        tps=live_comp / gen_sec,
                        ttft_ms=int((first_token_t - turn_t0) * 1000),
                        estimated=True,
                        live_add=True,
                    )

            # Finalize turn usage
            turn_end = time.monotonic()
            final_prompt = real_prompt_tokens if real_prompt_tokens is not None else est_prompt
            final_comp = (
                real_comp_tokens
                if real_comp_tokens is not None
                else _estimate_tokens(turn_content + turn_reasoning + turn_tc_text)
            )
            session_usage["prompt"] += final_prompt
            session_usage["completion"] += final_comp
            session_usage["total"] = session_usage["prompt"] + session_usage["completion"]
            gen_dur = max(0.05, turn_end - (first_token_t or turn_t0))
            await emit_usage(
                turn_prompt=final_prompt,
                turn_comp=final_comp,
                tps=final_comp / gen_dur,
                ttft_ms=int((first_token_t - turn_t0) * 1000) if first_token_t else None,
                estimated=(real_prompt_tokens is None),
                live_add=False,
            )

            if turn_content:
                final_text = turn_content

            if not tool_calls_acc:
                break

            ended_with_tool_calls = True
            tool_calls_list = [tool_calls_acc[i] for i in sorted(tool_calls_acc.keys())]
            # Always use "" instead of None for assistant content: many DeepSeek/OpenAI-compatible
            # gateways stall 60-90s when assistant.content is null alongside tool_calls!
            messages.append(
                {
                    "role": "assistant",
                    "content": turn_content or "",
                    "tool_calls": tool_calls_list,
                }
            )

            for tc in tool_calls_list:
                fn_name = tc["function"]["name"]
                raw_args = tc["function"]["arguments"] or "{}"
                try:
                    fn_args = json.loads(raw_args)
                except json.JSONDecodeError:
                    fn_args = {}

                await emit(
                    {
                        "type": "tool_start",
                        "tool": fn_name,
                        "args": fn_args,
                    }
                )
                try:
                    result = await self._execute_tool(
                        name=fn_name,
                        args=fn_args,
                        emit=emit,
                        auto_approve=auto_approve,
                        cancel_event=cancel_event,
                        seen_config_hashes=seen_config_hashes,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    result = {"error": str(exc)}

                await emit(
                    {
                        "type": "tool_result",
                        "tool": fn_name,
                        "summary": "error" if "error" in result else "ok",
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )

        # If max_turns ended right after tool execution, do one final tool-free summary turn
        if ended_with_tool_calls and not cancel_event.is_set():
            await emit({"type": "status", "message": "正在生成最终总结报告..."})
            messages.append(
                {
                    "role": "user",
                    "content": "请根据以上所有工具执行结果，直接输出简洁清晰的中文总结报告（无需再调用工具）。",
                }
            )
            stream = await client.chat.completions.create(
                model=self.settings.model,
                messages=messages,
                temperature=self.settings.temperature,
                stream=True,
            )
            summary_content = ""
            async for chunk in stream:
                if cancel_event.is_set():
                    raise asyncio.CancelledError("任务已停止")
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    summary_content += delta.content
                    await emit({"type": "token", "data": delta.content})
            if summary_content:
                final_text = summary_content

        return final_text

    async def compact_history(self, history: list[dict[str, Any]]) -> tuple[str, int, int]:
        """Summarize conversation history into a compact engineering state brief to free context tokens."""
        before_tokens = _estimate_tokens(json.dumps(history, ensure_ascii=False))
        if not history:
            return "", 0, 0
        client = self._get_client()
        digest_prompt = (
            "请将以下网络自动化配置对话历史压缩为一份精炼的中文工程状态摘要（不超过 400 字），"
            "必须保留：1) 已完成配置的设备清单及关键参数（VLAN、IP、路由、STP 等）；"
            "2) 已通过/未通过的验证结果；3) 尚未完成或待排查的事项。直接输出摘要正文。"
        )
        msgs = [
            {"role": "system", "content": "你是网络工程对话上下文压缩助手，只保留关键配置事实与进度。"},
            {
                "role": "user",
                "content": f"{digest_prompt}\n\n---\n{json.dumps(history[-16:], ensure_ascii=False)}",
            },
        ]
        resp = await client.chat.completions.create(
            model=self.settings.model,
            messages=msgs,
            temperature=0.1,
            stream=False,
        )
        summary = (resp.choices[0].message.content or "").strip() if resp.choices else ""
        after_tokens = _estimate_tokens(summary)
        return summary, before_tokens, after_tokens
