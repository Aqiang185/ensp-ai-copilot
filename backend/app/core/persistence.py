from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import DATA_DIR, LAST_TOPO_FILE
from app.schemas import TopologyModel

PROJECTS_DIR = DATA_DIR / "projects"
HISTORIES_DIR = DATA_DIR / "histories"
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
HISTORIES_DIR.mkdir(parents=True, exist_ok=True)


def topo_slug(topo_name: str | None) -> str:
    raw = (topo_name or "default").strip()
    slug = re.sub(r'[^A-Za-z0-9\u4e00-\u9fff_-]+', "_", raw).strip("_")
    return slug or "default"


def save_last_topology(topo: TopologyModel) -> None:
    try:
        dump = topo.model_dump()
        for dev in dump.get("devices", []):
            dev["connected"] = False
            dev["busy_by_ai"] = False
            dev["current_view"] = ""
            dev["last_error"] = None
        payload = json.dumps(dump, ensure_ascii=False, indent=2)
        LAST_TOPO_FILE.write_text(payload, encoding="utf-8")

        # Also save into per-topology projects directory for 1-click project switching
        if topo.devices:
            slug = topo_slug(topo.topo_name)
            proj_record = {
                "slug": slug,
                "topo_name": topo.topo_name or "untitled",
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "device_count": len(topo.devices),
                "cli_device_count": sum(1 for d in topo.devices if d.cli_capable),
                "link_count": len(topo.links),
                "topology": dump,
            }
            (PROJECTS_DIR / f"{slug}.json").write_text(
                json.dumps(proj_record, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    except Exception:
        pass


def load_last_topology() -> TopologyModel | None:
    if not LAST_TOPO_FILE.exists():
        return None
    try:
        data = json.loads(LAST_TOPO_FILE.read_text(encoding="utf-8"))
        topo = TopologyModel(**data)
        # Auto-backfill legacy last_topology.json into projects/ directory
        if topo.devices:
            slug = topo_slug(topo.topo_name)
            if not (PROJECTS_DIR / f"{slug}.json").exists():
                save_last_topology(topo)
        return topo
    except Exception:
        return None


def list_saved_projects() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for p in sorted(PROJECTS_DIR.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            items.append(
                {
                    "slug": data.get("slug", p.stem),
                    "topo_name": data.get("topo_name", p.stem),
                    "updated_at": data.get("updated_at", ""),
                    "device_count": data.get("device_count", 0),
                    "cli_device_count": data.get("cli_device_count", 0),
                    "link_count": data.get("link_count", 0),
                }
            )
        except Exception:
            continue
    return items


def load_project_topology(slug: str) -> TopologyModel | None:
    path = PROJECTS_DIR / f"{topo_slug(slug)}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        topo_data = data.get("topology")
        if topo_data:
            return TopologyModel(**topo_data)
    except Exception:
        pass
    return None


def delete_saved_project(slug: str) -> bool:
    safe = topo_slug(slug)
    removed = False
    p = PROJECTS_DIR / f"{safe}.json"
    if p.exists():
        p.unlink()
        removed = True
    h = HISTORIES_DIR / f"{safe}.json"
    if h.exists():
        h.unlink()
    hs = HISTORIES_DIR / f"{safe}_sessions.json"
    if hs.exists():
        hs.unlink()
    return removed


def clear_last_topology() -> None:
    try:
        if LAST_TOPO_FILE.exists():
            LAST_TOPO_FILE.unlink()
    except Exception:
        pass


def _history_path(topo_name: str | None) -> Path:
    return HISTORIES_DIR / f"{topo_slug(topo_name)}.json"


def save_chat_history(history: list[dict[str, Any]], topo_name: str | None = None) -> None:
    try:
        trimmed = history[-40:]
        _history_path(topo_name).write_text(
            json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def load_chat_history(topo_name: str | None = None) -> list[dict[str, Any]]:
    path = _history_path(topo_name)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [m for m in data if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
    except Exception:
        pass
    return []


def clear_persisted_chat_history(topo_name: str | None = None) -> None:
    try:
        path = _history_path(topo_name)
        if path.exists():
            path.unlink()
    except Exception:
        pass


def _sessions_path(topo_name: str | None) -> Path:
    return HISTORIES_DIR / f"{topo_slug(topo_name)}_sessions.json"


def _make_chat_session(title: str = "新会话", messages: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    now = datetime.now().isoformat(timespec="seconds")
    return {
        "id": f"chat-{uuid.uuid4().hex[:8]}",
        "title": title.strip() or "新会话",
        "created_at": now,
        "updated_at": now,
        "messages": list(messages or []),
    }


def _clean_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages[-40:]:
        if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
            out.append({"role": m["role"], "content": str(m.get("content") or "")})
    return out


def save_chat_sessions(store: dict[str, Any], topo_name: str | None = None) -> dict[str, Any]:
    sessions = store.get("sessions") or []
    if not sessions:
        s0 = _make_chat_session("默认会话", [])
        sessions = [s0]
        store["sessions"] = sessions
        store["active_session_id"] = s0["id"]
    active_id = store.get("active_session_id")
    active = next((s for s in sessions if s.get("id") == active_id), None)
    if not active:
        active = sessions[0]
        store["active_session_id"] = active["id"]
    try:
        _sessions_path(topo_name).write_text(
            json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        # Keep legacy single-file history synced with active session for report export compatibility
        save_chat_history(active.get("messages") or [], topo_name)
    except Exception:
        pass
    return store


def load_chat_sessions(topo_name: str | None = None) -> dict[str, Any]:
    path = _sessions_path(topo_name)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            raw_sessions = data.get("sessions")
            if isinstance(raw_sessions, list) and raw_sessions:
                cleaned: list[dict[str, Any]] = []
                for s in raw_sessions:
                    if not isinstance(s, dict):
                        continue
                    cleaned.append(
                        {
                            "id": str(s.get("id") or f"chat-{uuid.uuid4().hex[:8]}"),
                            "title": str(s.get("title") or "会话").strip() or "会话",
                            "created_at": str(s.get("created_at") or datetime.now().isoformat(timespec="seconds")),
                            "updated_at": str(s.get("updated_at") or datetime.now().isoformat(timespec="seconds")),
                            "messages": _clean_messages(s.get("messages") or []),
                        }
                    )
                if cleaned:
                    active_id = str(data.get("active_session_id") or cleaned[0]["id"])
                    if not any(s["id"] == active_id for s in cleaned):
                        active_id = cleaned[0]["id"]
                    return {"active_session_id": active_id, "sessions": cleaned}
        except Exception:
            pass

    # Migrate legacy single-session history if present
    legacy = load_chat_history(topo_name)
    first_title = "默认会话"
    if legacy:
        first_user = next((m.get("content", "") for m in legacy if m.get("role") == "user"), "")
        if first_user.strip():
            first_title = first_user.strip().replace("\n", " ")[:14]
    s0 = _make_chat_session(first_title, legacy)
    store = {"active_session_id": s0["id"], "sessions": [s0]}
    return save_chat_sessions(store, topo_name)


def get_active_chat_session(store: dict[str, Any]) -> dict[str, Any]:
    sessions = store.get("sessions") or []
    active_id = store.get("active_session_id")
    for s in sessions:
        if s.get("id") == active_id:
            return s
    return sessions[0]


def summarize_chat_sessions(store: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": s["id"],
            "title": s["title"],
            "message_count": len(s.get("messages") or []),
            "updated_at": s.get("updated_at", ""),
        }
        for s in (store.get("sessions") or [])
    ]


def create_chat_session(topo_name: str | None, title: str = "") -> tuple[dict[str, Any], dict[str, Any]]:
    store = load_chat_sessions(topo_name)
    idx = len(store["sessions"]) + 1
    new_sess = _make_chat_session(title.strip() or f"会话 {idx}", [])
    store["sessions"].append(new_sess)
    store["active_session_id"] = new_sess["id"]
    save_chat_sessions(store, topo_name)
    return store, new_sess


def switch_chat_session(topo_name: str | None, chat_session_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    store = load_chat_sessions(topo_name)
    target = next((s for s in store["sessions"] if s["id"] == chat_session_id), None)
    if not target:
        return store, None
    store["active_session_id"] = target["id"]
    save_chat_sessions(store, topo_name)
    return store, target


def rename_chat_session(topo_name: str | None, chat_session_id: str, title: str) -> dict[str, Any]:
    store = load_chat_sessions(topo_name)
    clean_title = title.strip()[:30]
    if clean_title:
        for s in store["sessions"]:
            if s["id"] == chat_session_id:
                s["title"] = clean_title
                s["updated_at"] = datetime.now().isoformat(timespec="seconds")
                break
        save_chat_sessions(store, topo_name)
    return store


def delete_chat_session(topo_name: str | None, chat_session_id: str) -> dict[str, Any]:
    store = load_chat_sessions(topo_name)
    remaining = [s for s in store["sessions"] if s["id"] != chat_session_id]
    if not remaining:
        fresh = _make_chat_session("新会话", [])
        remaining = [fresh]
        store["active_session_id"] = fresh["id"]
    elif store.get("active_session_id") == chat_session_id:
        store["active_session_id"] = remaining[-1]["id"]
    store["sessions"] = remaining
    return save_chat_sessions(store, topo_name)


def update_chat_session_messages(
    topo_name: str | None,
    chat_session_id: str,
    messages: list[dict[str, Any]],
    auto_title_from: str | None = None,
) -> dict[str, Any]:
    store = load_chat_sessions(topo_name)
    for s in store["sessions"]:
        if s["id"] == chat_session_id:
            s["messages"] = _clean_messages(messages)
            s["updated_at"] = datetime.now().isoformat(timespec="seconds")
            if auto_title_from and (
                s["title"] in ("新会话", "默认会话") or re.match(r"^会话\s*\d+$", s["title"])
            ):
                compact = re.sub(r"\s+", " ", auto_title_from).strip()
                if compact:
                    s["title"] = compact[:14] + ("…" if len(compact) > 14 else "")
            break
    return save_chat_sessions(store, topo_name)
