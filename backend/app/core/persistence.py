from __future__ import annotations

import json
import re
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
