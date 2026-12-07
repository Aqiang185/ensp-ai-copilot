from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.config import load_llm_settings
from app.core.agent import EnspAgentOrchestrator, _infer_context_limit
from app.core.persistence import clear_persisted_chat_history, load_chat_history, save_chat_history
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
    try:
        while True:
            msg = await websocket.receive_json()
            msg_type = msg.get("type")
            if msg_type == "input":
                data = str(msg.get("data", ""))
                if sess.connected:
                    await sess.send_user_input(data)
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
    chat_history: list[dict[str, Any]] = load_chat_history(current_topo_name)
    session_usage: dict[str, int] = {"prompt": 0, "completion": 0, "total": 0}
    active_task: asyncio.Task[None] | None = None
    active_cancel: asyncio.Event | None = None
    active_orchestrator: EnspAgentOrchestrator | None = None
    send_lock = asyncio.Lock()

    async def emit(event: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(event)

    # Restore persisted chat history for the active topology on connect
    await emit({"type": "history", "topo_name": current_topo_name, "messages": chat_history, "replace": True})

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
                # Isolate conversation history per topology when switching projects
                new_topo = str(msg.get("topo_name") or session_pool.topology.topo_name or "default")
                current_topo_name = new_topo
                chat_history[:] = load_chat_history(current_topo_name)
                session_usage["prompt"] = 0
                session_usage["completion"] = 0
                session_usage["total"] = 0
                await emit(
                    {
                        "type": "history",
                        "topo_name": current_topo_name,
                        "messages": chat_history,
                        "replace": True,
                    }
                )
                continue

            if msg_type == "clear":
                chat_history.clear()
                clear_persisted_chat_history(current_topo_name)
                session_usage["prompt"] = 0
                session_usage["completion"] = 0
                session_usage["total"] = 0
                await emit({"type": "cleared"})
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
                        save_chat_history(chat_history, current_topo_name)
                    await emit(
                        {
                            "type": "compacted",
                            "summary": summary,
                            "before_tokens": before_tok,
                            "after_tokens": after_tok,
                        }
                    )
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
                ) -> None:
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
                        )
                        chat_history.append({"role": "user", "content": p})
                        chat_history.append({"role": "assistant", "content": reply})
                        save_chat_history(chat_history, current_topo_name)
                        await emit({"type": "done", "content": reply})
                    except asyncio.CancelledError:
                        await emit({"type": "stopped", "message": "任务已取消"})
                    except Exception as exc:
                        await emit({"type": "error", "message": str(exc)})

                active_task = asyncio.create_task(
                    run_job(prompt, mode, images, auto_approve, active_orchestrator, active_cancel)
                )
    except WebSocketDisconnect:
        if active_cancel:
            active_cancel.set()
        if active_orchestrator:
            active_orchestrator.approval_gate.cancel_all()
        if active_task and not active_task.done():
            active_task.cancel()
