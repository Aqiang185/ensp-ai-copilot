from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Body, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from app.config import SAMPLES_DIR
from app.core.audit_matrix import run_full_network_audit
from app.core.live_state import collect_live_topology_state
from app.core.mock_vrp import mock_lab_manager
from app.core.persistence import (
    clear_last_topology,
    delete_saved_project,
    list_saved_projects,
    load_project_topology,
    topo_slug,
)
from app.core.report import generate_lab_report_markdown
from app.core.session_pool import session_pool
from app.core.topo_parser import decode_topo_bytes, parse_ensp_topo

router = APIRouter(prefix="/api/topology", tags=["topology"])


@router.get("")
async def get_topology():
    return session_pool.get_topology_summary()


@router.post("/upload")
async def upload_topology(file: UploadFile = File(...)):
    raw = await file.read()
    xml_text = decode_topo_bytes(raw)

    try:
        topo = parse_ensp_topo(xml_text, filename=file.filename or "topology.topo")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"拓扑文件解析失败: {exc}") from exc

    await session_pool.load_topology(topo)
    return {
        "topo_name": topo.topo_name,
        "device_count": len(topo.devices),
        "cli_device_count": sum(1 for d in topo.devices if d.cli_capable),
        "link_count": len(topo.links),
        "devices": [d.model_dump() for d in session_pool.list_devices()],
        "links": [l.model_dump() for l in topo.links],
        "raw_notes": topo.raw_notes,
        "positioned_notes": [n.model_dump() for n in topo.canvas_notes],
    }


@router.post("/demo-lab")
async def start_demo_lab():
    """Start built-in Mock eNSP Enterprise VLAN Lab (LSW1 + LSW2 + PC1-PC5) and auto-connect."""
    sample_file = SAMPLES_DIR / "enterprise_vlan.topo"
    if not sample_file.exists():
        raise HTTPException(status_code=404, detail="未找到示例拓扑文件")

    ports = await mock_lab_manager.start_enterprise_vlan_lab()
    xml_text = sample_file.read_text(encoding="utf-8")
    topo = parse_ensp_topo(xml_text, filename=sample_file.name)

    for dev in topo.devices:
        if dev.name in ports:
            dev.port = ports[dev.name]

    await session_pool.load_topology(topo)
    conn_res = await session_pool.connect_all()
    return {
        "mock_running": True,
        "mock_ports": ports,
        "topo_name": topo.topo_name,
        "devices": [d.model_dump() for d in session_pool.list_devices()],
        "links": [l.model_dump() for l in topo.links],
        "positioned_notes": [n.model_dump() for n in topo.canvas_notes],
        "connect_results": conn_res["results"],
    }


@router.post("/demo-lab/stop")
async def stop_demo_lab():
    await session_pool.disconnect_all()
    await mock_lab_manager.stop()
    return {"mock_running": False}


@router.get("/demo-lab/status")
async def demo_lab_status():
    return {
        "mock_running": mock_lab_manager.running,
        "ports": {name: srv.port for name, srv in mock_lab_manager.servers.items()},
    }


@router.post("/refresh-state")
async def refresh_live_topology_state():
    """Concurrently collect live interface UP/DOWN, IP, VLAN, and STP Root/Blocked states."""
    return await collect_live_topology_state(session_pool)


class AuditRequest(BaseModel):
    include_loopback: bool = False
    custom_targets: list[str] = []


@router.post("/audit")
async def audit_full_network(payload: AuditRequest | None = Body(default=None)):
    """Run automated full-network acceptance check (links, routing, BGP/VRRP, pairwise & custom ping -a matrix)."""
    inc_lo = payload.include_loopback if payload else False
    customs = payload.custom_targets if payload else []
    return await run_full_network_audit(session_pool, include_loopback=inc_lo, custom_targets=customs)


@router.get("/projects")
async def get_saved_projects():
    """List saved topology projects for multi-session switching."""
    return {
        "active_topo": session_pool.topology.topo_name,
        "projects": list_saved_projects(),
    }


@router.post("/projects/{slug}/activate")
async def activate_saved_project(slug: str):
    topo = load_project_topology(slug)
    if not topo:
        raise HTTPException(status_code=404, detail="项目不存在")
    await session_pool.load_topology(topo)
    return {
        "topo_name": topo.topo_name,
        "device_count": len(topo.devices),
        "cli_device_count": sum(1 for d in topo.devices if d.cli_capable),
        "link_count": len(topo.links),
        "devices": [d.model_dump() for d in session_pool.list_devices()],
        "links": [l.model_dump() for l in topo.links],
        "positioned_notes": [n.model_dump() for n in topo.canvas_notes],
    }


@router.delete("/projects/{slug}")
async def remove_saved_project(slug: str):
    is_active = topo_slug(session_pool.topology.topo_name) == topo_slug(slug)
    ok = delete_saved_project(slug)
    if not ok:
        raise HTTPException(status_code=404, detail="项目不存在")
    remaining = list_saved_projects()
    cleared_active = False
    if is_active or not remaining:
        from app.schemas import TopologyModel

        await session_pool.load_topology(TopologyModel(topo_name=""), persist=False)
        clear_last_topology()
        cleared_active = True
    return {"deleted": True, "remaining": len(remaining), "cleared_active": cleared_active}


@router.get("/export-report")
async def export_lab_report():
    """Export a full Markdown lab report containing topology, configs, diffs, and AI summary."""
    filename, md = await generate_lab_report_markdown(session_pool)
    encoded_name = quote(filename)
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=\"ensp_report.md\"; filename*=UTF-8''{encoded_name}"
        },
    )
