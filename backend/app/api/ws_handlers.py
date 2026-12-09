from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.config import load_llm_settings
from app.core.agent import EnspAgentOrchestrator, _infer_context_limit
from app.core.persistence import (
    create_chat_session,
    delete_chat_session,
    get_active_chat_session,
    load_chat_sessions,
    rename_chat_session,
    summarize_chat_sessions,
    switch_chat_session,
    update_chat_session_messages,
)
from app.core.session_pool import session_pool

router = APIRouter()


@router.websocket("/ws/terminal/{device_id}")
async def terminal_ws(websocket: WebSocket, device_id: str):
    await websocket.accept()
    sess = session_pool.get_session(device_id)
    if not sess:
        await websocket.send_json({"type": "error", "data": "设备不存在"})
        await websocket.close()
        return

    history = sess.get_history()
    if history:
        await websocket.send_json({"type": "output", "data": history})

    await websocket.send_json(
        {
            "type": "status",
            "connected": sess.connected,
            "busy_by_ai": sess.busy_by_ai,
            "current_view": sess.current_view,
        }
    )

    queue = sess.subscribe()

    async def forward_output() -> None:
        try:
            while True:
                chunk = await queue.get()
                await websocket.send_json({"type": "output", "data": chunk})
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    forward_task = asyncio.create_task(forward_output())

    # Gently auto-wake a sleepy/idle eNSP Console when opening its terminal tab
    if sess.connected and not sess.busy_by_ai and (
        not sess.current_view or (time.monotonic() - sess._last_rx_ts >= 20.0)
    ):
        asyncio.create_task(sess.wakeup(force_reconnect=False))

    try:
        while True:
            msg = await websocket.receive_json()
            msg_type = msg.get("type")
            if msg_type == "input":
                data = str(msg.get("data", ""))
                if sess.connected:
                    await sess.send_user_input(data)
                    if "\r" in data or "\n" in data:
                        session_pool.mark_config_dirty(device_id)
            elif msg_type == "ping":
                await websocket.send_json(
                    {
                        "type": "status",
                        "connected": sess.connected,
                        "busy_by_ai": sess.busy_by_ai,
                        "current_view": sess.current_view,
                    }
                )
    except WebSocketDisconnect:
        pass
    finally:
        forward_task.cancel()
        sess.unsubscribe(queue)


@router.websocket("/ws/agent/{session_id}")
async def agent_ws(websocket: WebSocket, session_id: str):
    await websocket.accept()
    current_topo_name: str = session_pool.topology.topo_name or "default"
    session_store: dict[str, Any] = load_chat_sessions(current_topo_name)
    active_sess = get_active_chat_session(session_store)
    active_chat_id: str = active_sess["id"]
    chat_history: list[dict[str, Any]] = list(active_sess.get("messages") or [])
    session_usage: dict[str, int] = {"prompt": 0, "completion": 0, "total": 0}
    seen_config_hashes: dict[str, str] = {}
    active_task: asyncio.Task[None] | None = None
    active_cancel: asyncio.Event | None = None
    active_orchestrator: EnspAgentOrchestrator | None = None
    send_lock = asyncio.Lock()

    async def emit(event: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(event)

    async def emit_sessions(replace_messages: bool = True) -> None:
        await emit(
            {
                "type": "sessions",
                "topo_name": current_topo_name,
                "active_session_id": active_chat_id,
                "sessions": summarize_chat_sessions(session_store),
                "messages": chat_history if replace_messages else None,
                "replace": replace_messages,
            }
        )

    def reset_usage() -> None:
        session_usage["prompt"] = 0
        session_usage["completion"] = 0
        session_usage["total"] = 0
        seen_config_hashes.clear()

    # Restore persisted multi-session list and active chat history on connect
    await emit_sessions(replace_messages=True)

    try:
        while True:
            msg = await websocket.receive_json()
            msg_type = msg.get("type")

            if msg_type == "stop":
                if active_cancel:
                    active_cancel.set()
                if active_orchestrator:
                    active_orchestrator.approval_gate.cancel_all()
                if active_task and not active_task.done():
                    active_task.cancel()
                await emit({"type": "stopped", "message": "已停止当前 AI 任务"})
                continue

            if msg_type == "approve":
                plan_id = str(msg.get("plan_id", ""))
                approved = bool(msg.get("approved", False))
                edited_cmds = msg.get("commands")
                if not isinstance(edited_cmds, list):
                    edited_cmds = None
                if active_orchestrator:
                    active_orchestrator.approval_gate.resolve(plan_id, approved, edited_cmds)
                continue

            if msg_type == "switch_topo":
                # Isolate multi-session conversation lists per topology when switching projects
                new_topo = str(msg.get("topo_name") or session_pool.topology.topo_name or "default")
                current_topo_name = new_topo
                session_store = load_chat_sessions(current_topo_name)
                active_sess = get_active_chat_session(session_store)
                active_chat_id = active_sess["id"]
                chat_history[:] = list(active_sess.get("messages") or [])
                reset_usage()
                await emit_sessions(replace_messages=True)
                continue

            if msg_type == "new_session":
                if active_task and not active_task.done():
                    await emit({"type": "error", "message": "当前会话任务运行中，请先停止后再新建会话。"})
                    continue
                title = str(msg.get("title") or "").strip()
                session_store, new_s = create_chat_session(current_topo_name, title=title)
                active_chat_id = new_s["id"]
                chat_history.clear()
                reset_usage()
                await emit_sessions(replace_messages=True)
                continue

            if msg_type == "switch_session":
                if active_task and not active_task.done():
                    await emit({"type": "error", "message": "当前会话任务运行中，请先停止后再切换会话。"})
                    continue
                target_id = str(msg.get("session_id") or "").strip()
                if not target_id or target_id == active_chat_id:
                    continue
                session_store, target = switch_chat_session(current_topo_name, target_id)
                if target:
                    active_chat_id = target["id"]
                    chat_history[:] = list(target.get("messages") or [])
                    reset_usage()
                    await emit_sessions(replace_messages=True)
                continue

            if msg_type == "rename_session":
                target_id = str(msg.get("session_id") or active_chat_id).strip()
                new_title = str(msg.get("title") or "").strip()
                if new_title:
                    session_store = rename_chat_session(current_topo_name, target_id, new_title)
                    await emit_sessions(replace_messages=False)
                continue

            if msg_type == "delete_session":
                if active_task and not active_task.done():
                    await emit({"type": "error", "message": "当前会话任务运行中，请先停止后再删除会话。"})
                    continue
                target_id = str(msg.get("session_id") or active_chat_id).strip()
                session_store = delete_chat_session(current_topo_name, target_id)
                active_sess = get_active_chat_session(session_store)
                active_chat_id = active_sess["id"]
                chat_history[:] = list(active_sess.get("messages") or [])
                reset_usage()
                await emit_sessions(replace_messages=True)
                continue

            if msg_type == "invalidate_cache":
                session_pool.clear_config_cache()
                seen_config_hashes.clear()
                await emit({"type": "cache_invalidated"})
                continue

            if msg_type == "clear":
                chat_history.clear()
                session_store = update_chat_session_messages(current_topo_name, active_chat_id, [])
                reset_usage()
                await emit({"type": "cleared"})
                await emit_sessions(replace_messages=False)
                continue

            if msg_type == "compact":
                if active_task and not active_task.done():
                    await emit({"type": "error", "message": "任务运行中，请先停止后再压缩上下文。"})
                    continue
                if not chat_history:
                    await emit({"type": "compacted", "summary": "", "before_tokens": 0, "after_tokens": 0})
                    continue
                try:
                    settings = load_llm_settings()
                    orch = EnspAgentOrchestrator(session_pool, settings)
                    summary, before_tok, after_tok = await orch.compact_history(chat_history)
                    if summary:
                        chat_history[:] = [
                            {"role": "assistant", "content": f"**[已压缩历史上下文摘要]**\n\n{summary}"}
                        ]
                        seen_config_hashes.clear()
                        session_store = update_chat_session_messages(
                            current_topo_name, active_chat_id, chat_history
                        )
                    await emit(
                        {
                            "type": "compacted",
                            "summary": summary,
                            "before_tokens": before_tok,
                            "after_tokens": after_tok,
                        }
                    )
                    await emit_sessions(replace_messages=False)
                    await emit(
                        {
                            "type": "usage",
                            "turn_prompt_tokens": after_tok,
                            "turn_completion_tokens": 0,
                            "session_prompt_tokens": session_usage["prompt"],
                            "session_completion_tokens": session_usage["completion"],
                            "session_total_tokens": session_usage["total"],
                            "context_tokens": after_tok,
                            "context_limit": (
                                settings.context_limit
                                if settings.context_limit and settings.context_limit >= 4096
                                else _infer_context_limit(settings.model)
                            ),
                            "speed_tps": 0.0,
                            "ttft_ms": None,
                            "elapsed_s": 0.0,
                            "estimated": True,
                        }
                    )
                except Exception as exc:
                    await emit({"type": "error", "message": f"上下文压缩失败: {exc}"})
                continue

            if msg_type == "chat":
                if active_task and not active_task.done():
                    await emit({"type": "error", "message": "已有任务正在运行，请先停止或等待完成。"})
                    continue

                prompt = str(msg.get("prompt", "")).strip()
                if not prompt:
                    continue
                mode = str(msg.get("mode", "simple"))
                images = list(msg.get("images") or [])
                settings = load_llm_settings()
                auto_approve = (
                    bool(msg["auto_approve"])
                    if "auto_approve" in msg
                    else settings.auto_approve_config
                )

                active_cancel = asyncio.Event()
                active_orchestrator = EnspAgentOrchestrator(session_pool, settings)

                async def run_job(
                    p: str,
                    m: str,
                    imgs: list[str],
                    auto_ok: bool,
                    orch: EnspAgentOrchestrator,
                    cancel_ev: asyncio.Event,
                    target_chat_id: str,
                    target_topo: str,
                ) -> None:
                    nonlocal session_store
                    was_empty = len(chat_history) == 0
                    try:
                        reply = await orch.run(
                            prompt=p,
                            history=chat_history,
                            mode=m,
                            images=imgs,
                            auto_approve=auto_ok,
                            emit=emit,
                            cancel_event=cancel_ev,
                            session_usage=session_usage,
                            seen_config_hashes=seen_config_hashes,
                        )
                        chat_history.append({"role": "user", "content": p})
                        chat_history.append({"role": "assistant", "content": reply})
                        session_store = update_chat_session_messages(
                            target_topo,
                            target_chat_id,
                            chat_history,
                            auto_title_from=p if was_empty else None,
                        )
                        await emit({"type": "done", "content": reply})
                        await emit_sessions(replace_messages=False)
                    except asyncio.CancelledError:
                        await emit({"type": "stopped", "message": "任务已取消"})
                    except Exception as exc:
                        await emit({"type": "error", "message": str(exc)})

                active_task = asyncio.create_task(
                    run_job(
                        prompt,
                        mode,
                        images,
                        auto_approve,
                        active_orchestrator,
                        active_cancel,
                        active_chat_id,
                        current_topo_name,
                    )
                )
    except WebSocketDisconnect:
        if active_cancel:
            active_cancel.set()
        if active_orchestrator:
            active_orchestrator.approval_gate.cancel_all()
        if active_task and not active_task.done():
            active_task.cancel()
