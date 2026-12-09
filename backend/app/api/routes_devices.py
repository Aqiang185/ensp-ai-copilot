from __future__ import annotations

import asyncio
import io
import re
import zipfile
from datetime import datetime
from urllib.parse import quote
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.core.safety import (
    diff_snapshots,
    generate_rollback_commands,
    get_snapshot,
    list_snapshots,
    save_config_snapshot,
)
from app.core.session_pool import session_pool
from app.schemas import DeviceCreate, DeviceUpdate

router = APIRouter(prefix="/api/devices", tags=["devices"])


class RollbackRequest(BaseModel):
    dry_run: bool = True
    commands: list[str] | None = None
    save_after: bool = True


class QuickDisplayRequest(BaseModel):
    command: str


async def _probe_port(host: str, port: int, timeout: float = 0.25) -> int | None:
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return port
    except Exception:
        return None


@router.get("")
async def list_devices():
    return {"devices": [d.model_dump() for d in session_pool.list_devices()]}


@router.get("/scan-ports")
async def scan_local_ensp_ports(start: int = 2000, end: int = 2050):
    """Concurrently scan localhost ports (2000-2050) to detect active eNSP Console ports."""
    start = max(1024, min(start, 65000))
    end = max(start, min(end, start + 100))
    probed = await asyncio.gather(*[_probe_port("127.0.0.1", p) for p in range(start, end + 1)])
    open_ports = [p for p in probed if p is not None]

    topo_cli = [d for d in session_pool.list_devices() if d.cli_capable]
    topo_port_map = {d.port: d.name for d in topo_cli}
    missing_ports = [
        {"id": d.id, "name": d.name, "expected_port": d.port, "connected": d.connected}
        for d in topo_cli
        if d.port not in open_ports and not d.connected
    ]
    unassigned_ports = [p for p in open_ports if p not in topo_port_map]

    return {
        "range": [start, end],
        "open_ports": open_ports,
        "matched": [{"port": p, "device": topo_port_map[p]} for p in open_ports if p in topo_port_map],
        "unassigned_ports": unassigned_ports,
        "missing_devices": missing_ports,
    }


@router.post("")
async def add_device(payload: DeviceCreate):
    dev = session_pool.add_device(payload)
    return dev.model_dump()


@router.patch("/{device_id}")
async def update_device(device_id: str, payload: DeviceUpdate):
    dev = await session_pool.update_device(device_id, payload)
    if not dev:
        raise HTTPException(status_code=404, detail="设备不存在")
    return dev.model_dump()


@router.delete("/{device_id}")
async def delete_device(device_id: str):
    ok = await session_pool.remove_device(device_id)
    if not ok:
        raise HTTPException(status_code=404, detail="设备不存在")
    return {"deleted": True}


@router.post("/connect-all")
async def connect_all_devices():
    return await session_pool.connect_all()


@router.post("/invalidate-cache")
async def invalidate_config_cache():
    """Force-invalidate cached device configurations so the next AI request fetches fresh configs from eNSP."""
    marked = session_pool.mark_config_dirty(None)
    session_pool.clear_config_cache()
    return {"cleared": True, "invalidated_count": marked}


@router.post("/save-all")
async def save_all_devices():
    """Concurrently save running configuration on all connected CLI devices."""
    connected = [d for d in session_pool.list_devices() if d.connected and d.cli_capable]
    if not connected:
        raise HTTPException(status_code=400, detail="当前没有已连接的 CLI 设备")

    async def _save_one(dev):
        sess = session_pool.get_session(dev.id)
        if not sess or not sess.connected:
            return {"id": dev.id, "name": dev.name, "ok": False, "error": "设备未连接", "duration_ms": 0}
        try:
            res = await sess.save_configuration(by_ai=False)
            return {
                "id": dev.id,
                "name": dev.name,
                "ok": not res.has_error,
                "error": res.error_message,
                "duration_ms": res.duration_ms,
            }
        except Exception as exc:
            return {"id": dev.id, "name": dev.name, "ok": False, "error": str(exc), "duration_ms": 0}

    results = list(await asyncio.gather(*[_save_one(d) for d in connected]))
    ok_count = sum(1 for r in results if r["ok"])
    return {"total": len(results), "ok_count": ok_count, "results": results}


@router.get("/export-configs")
async def export_all_configs_zip():
    """Concurrently collect running-configs from all connected CLI devices and export as a .cfg ZIP archive."""
    connected = [d for d in session_pool.list_devices() if d.connected and d.cli_capable]
    if not connected:
        raise HTTPException(status_code=400, detail="当前没有已连接的 CLI 设备，无法导出配置包")

    topo_name = session_pool.topology.topo_name or "ensp_lab"

    async def _collect_one(dev):
        sess = session_pool.get_session(dev.id)
        if not sess or not sess.connected:
            return dev.name, None, "未连接"
        try:
            cfg = await sess.get_current_configuration(by_ai=False)
            snap = save_config_snapshot(dev.id, dev.name, cfg, label="export", topo_name=topo_name)
            session_pool.set_cached_config(dev.id, cfg, snapshot_id=snap.id)
            return dev.name, cfg, None
        except Exception as exc:
            return dev.name, None, str(exc)

    collected = list(await asyncio.gather(*[_collect_one(d) for d in connected]))

    buf = io.BytesIO()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        readme_lines = [
            f"eNSP AI Copilot 全网配置导出包",
            f"拓扑名称: {topo_name}",
            f"导出时间: {datetime.now().isoformat(timespec='seconds')}",
            f"已连接设备数: {len(connected)}",
            "",
            "设备清单:",
        ]
        for dev_name, cfg, err in collected:
            safe_name = re.sub(r'[^A-Za-z0-9\u4e00-\u9fff._-]+', "_", dev_name).strip("_") or "device"
            if cfg is not None:
                zf.writestr(f"{safe_name}.cfg", cfg.encode("utf-8"))
                readme_lines.append(f"  - {dev_name} -> {safe_name}.cfg ({len(cfg.splitlines())} 行)")
            else:
                readme_lines.append(f"  - {dev_name} -> 采集失败: {err}")
        if session_pool.topology.links:
            readme_lines.append("")
            readme_lines.append("链路拓扑:")
            for lk in session_pool.topology.links:
                readme_lines.append(
                    f"  - {lk.src_device}:{lk.src_interface} <-> {lk.dst_device}:{lk.dst_interface}"
                )
        zf.writestr("README_TOPOLOGY.txt", "\n".join(readme_lines).encode("utf-8"))

    safe_topo = re.sub(r'[^A-Za-z0-9\u4e00-\u9fff._-]+', "_", topo_name).strip("_") or "ensp_lab"
    filename = f"{safe_topo}_configs_{ts}.zip"
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=\"configs_{ts}.zip\"; filename*=UTF-8''{quote(filename)}"
        },
    )


@router.post("/{device_id}/quick-display")
async def run_quick_display(device_id: str, payload: QuickDisplayRequest):
    """Run a whitelisted read-only diagnostic command on a device (output streams live to xterm.js)."""
    cmd = payload.command.strip()
    if not cmd:
        raise HTTPException(status_code=400, detail="命令不能为空")
    if not cmd.lower().startswith(("display ", "dis ", "ping ", "tracert ")):
        raise HTTPException(status_code=400, detail="快捷诊断仅允许执行 display / ping / tracert 只读命令")
    sess = session_pool.get_session(device_id)
    if not sess or not sess.connected:
        raise HTTPException(status_code=400, detail="设备未连接")
    await sess.ensure_user_view(by_ai=False)
    res = await sess.execute_command(cmd, timeout=15.0, by_ai=False, expect_user_view=True)
    return res.model_dump()


@router.post("/{device_id}/connect")
async def connect_device(device_id: str):
    try:
        dev = await session_pool.connect_device(device_id)
        return dev.model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, ConnectionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{device_id}/disconnect")
async def disconnect_device(device_id: str):
    dev = await session_pool.disconnect_device(device_id)
    if not dev:
        raise HTTPException(status_code=404, detail="设备不存在")
    return dev.model_dump()


@router.post("/{device_id}/wakeup")
async def wakeup_device(device_id: str, force_reconnect: bool = True):
    """Actively wake a sleepy/frozen eNSP Console session (optionally force-reconnecting TCP)."""
    try:
        dev = await session_pool.wakeup_device(device_id, force_reconnect=force_reconnect)
        return dev.model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, ConnectionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{device_id}/config")
async def collect_device_config(device_id: str):
    sess = session_pool.get_session(device_id)
    if not sess or not sess.connected:
        raise HTTPException(status_code=400, detail="设备未连接")
    cfg = await sess.get_current_configuration(by_ai=False)
    snap = save_config_snapshot(
        sess.device.id,
        sess.device.name,
        cfg,
        label="manual",
        topo_name=session_pool.topology.topo_name,
    )
    session_pool.set_cached_config(sess.device.id, cfg, snapshot_id=snap.id)
    return {
        "device": sess.device.name,
        "snapshot": snap.model_dump(),
        "config": cfg,
    }


@router.get("/{device_id}/snapshots")
async def get_device_snapshots(device_id: str):
    dev = session_pool.get_device(device_id)
    if not dev:
        raise HTTPException(status_code=404, detail="设备不存在")
    snaps = list_snapshots(device_name=dev.name, topo_name=session_pool.topology.topo_name)
    return {"device": dev.name, "snapshots": [s.model_dump() for s in snaps]}


@router.get("/snapshots/{snapshot_id}")
async def read_snapshot(snapshot_id: str):
    snap = get_snapshot(snapshot_id, topo_name=session_pool.topology.topo_name)
    if not snap:
        raise HTTPException(status_code=404, detail="快照不存在")
    return snap.model_dump()


@router.get("/snapshots/diff/{from_id}/{to_id}")
async def get_snapshot_diff(from_id: str, to_id: str):
    try:
        return diff_snapshots(from_id, to_id, topo_name=session_pool.topology.topo_name).model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{device_id}/rollback/{snapshot_id}")
async def rollback_device_to_snapshot(device_id: str, snapshot_id: str, payload: RollbackRequest):
    sess = session_pool.get_session(device_id)
    if not sess or not sess.connected:
        raise HTTPException(status_code=400, detail="设备未连接，无法回滚")
    snap = get_snapshot(snapshot_id, topo_name=session_pool.topology.topo_name)
    if not snap:
        raise HTTPException(status_code=404, detail="目标快照不存在")

    current_cfg = await sess.get_current_configuration(by_ai=False)
    cmds = (
        [c.strip() for c in payload.commands if c.strip()]
        if payload.commands is not None
        else generate_rollback_commands(current_cfg, snap.content)
    )

    if payload.dry_run:
        return {
            "device": sess.device.name,
            "target_snapshot": snapshot_id,
            "dry_run": True,
            "commands": cmds,
        }

    if not cmds:
        return {
            "device": sess.device.name,
            "target_snapshot": snapshot_id,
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
        label="pre-rollback",
        topo_name=session_pool.topology.topo_name,
    )
    await sess.ensure_user_view(by_ai=False)
    results = []
    has_error = False
    for cmd in cmds:
        res = await sess.execute_command(cmd, timeout=15.0, by_ai=False)
        results.append(res.model_dump())
        if res.has_error:
            has_error = True

    if payload.save_after:
        sres = await sess.save_configuration(by_ai=False)
        results.append(sres.model_dump())
        if sres.has_error:
            has_error = True

    post_cfg = await sess.get_current_configuration(by_ai=False)
    post_snap = save_config_snapshot(
        sess.device.id,
        sess.device.name,
        post_cfg,
        label="post-rollback",
        topo_name=session_pool.topology.topo_name,
    )
    session_pool.set_cached_config(sess.device.id, post_cfg, snapshot_id=post_snap.id)

    return {
        "device": sess.device.name,
        "target_snapshot": snapshot_id,
        "dry_run": False,
        "executed": len(results),
        "has_error": has_error,
        "post_snapshot_id": post_snap.id,
        "results": results,
    }
