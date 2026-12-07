from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.routes_devices import router as devices_router
from app.api.routes_settings import router as settings_router
from app.api.routes_topo import router as topo_router
from app.api.ws_handlers import router as ws_router
from app.config import FRONTEND_DIST
from app.core.mock_vrp import mock_lab_manager
from app.core.session_pool import session_pool


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await session_pool.restore_persisted_topology()
    yield
    await session_pool.disconnect_all()
    await mock_lab_manager.stop()


app = FastAPI(
    title="eNSP AI Copilot",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(topo_router)
app.include_router(devices_router)
app.include_router(settings_router)
app.include_router(ws_router)


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "devices": len(session_pool.topology.devices),
        "connected": sum(1 for d in session_pool.list_devices() if d.connected),
        "mock_running": mock_lab_manager.running,
    }


# Serve built frontend automatically if dist exists (supports both dev & PyInstaller bundle)
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")
