from __future__ import annotations

import asyncio
from fastapi import APIRouter, HTTPException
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

    return {
        "device": sess.device.name,
        "target_snapshot": snapshot_id,
        "dry_run": False,
        "executed": len(results),
        "has_error": has_error,
        "post_snapshot_id": post_snap.id,
        "results": results,
    }
