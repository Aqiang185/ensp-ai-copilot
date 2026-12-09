from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from typing import Any

from app.core.persistence import load_last_topology, save_last_topology
from app.core.topo_parser import topology_to_summary_dict
from app.core.vrp_session import VrpTelnetSession
from app.schemas import DeviceCreate, DeviceInfo, DeviceUpdate, TopologyModel

CONFIG_CACHE_TTL_S = 300.0


class SessionPool:
    """Manages active topology, device registry, VRP Telnet sessions, and config cache."""

    def __init__(self) -> None:
        self.topology: TopologyModel = TopologyModel()
        self._sessions: dict[str, VrpTelnetSession] = {}
        self._config_cache: dict[str, dict[str, Any]] = {}

    def get_cached_config(self, device_id: str, max_age_s: float = CONFIG_CACHE_TTL_S) -> dict[str, Any] | None:
        entry = self._config_cache.get(device_id)
        if not entry or entry.get("dirty"):
            return None
        if (time.monotonic() - float(entry.get("ts", 0.0))) > max_age_s:
            return None
        return entry

    def set_cached_config(self, device_id: str, config: str, snapshot_id: str | None = None) -> dict[str, Any]:
        h = hashlib.sha1(config.encode("utf-8", errors="ignore")).hexdigest()[:12]
        entry = {
            "config": config,
            "hash": h,
            "ts": time.monotonic(),
            "snapshot_id": snapshot_id,
            "dirty": False,
        }
        self._config_cache[device_id] = entry
        return entry

    def mark_config_dirty(self, device_id: str | None = None) -> int:
        if device_id is None:
            count = len(self._config_cache)
            for entry in self._config_cache.values():
                entry["dirty"] = True
            return count
        entry = self._config_cache.get(device_id)
        if entry:
            entry["dirty"] = True
            return 1
        return 0

    def clear_config_cache(self) -> None:
        self._config_cache.clear()

    def list_devices(self) -> list[DeviceInfo]:
        out: list[DeviceInfo] = []
        for dev in self.topology.devices:
            sess = self._sessions.get(dev.id)
            if sess:
                dev.connected = sess.connected
                dev.busy_by_ai = sess.busy_by_ai
                dev.current_view = sess.current_view
            out.append(dev)
        return out

    def get_device(self, device_id: str) -> DeviceInfo | None:
        for d in self.topology.devices:
            if d.id == device_id:
                return d
        return None

    def get_device_by_name(self, name: str) -> DeviceInfo | None:
        target = name.strip().lower()
        for d in self.topology.devices:
            if d.name.strip().lower() == target:
                return d
        return None

    def get_session(self, device_id: str) -> VrpTelnetSession | None:
        return self._sessions.get(device_id)

    def get_session_by_name(self, name: str) -> VrpTelnetSession | None:
        dev = self.get_device_by_name(name)
        if not dev:
            return None
        return self._sessions.get(dev.id)

    async def load_topology(self, topo: TopologyModel, persist: bool = True) -> TopologyModel:
        await self.disconnect_all()
        self.clear_config_cache()
        self.topology = topo
        self._sessions = {d.id: VrpTelnetSession(d) for d in topo.devices}
        if persist:
            save_last_topology(topo)
        return self.topology

    async def restore_persisted_topology(self) -> bool:
        saved = load_last_topology()
        if saved and saved.devices:
            await self.load_topology(saved, persist=False)
            return True
        return False

    def add_device(self, payload: DeviceCreate) -> DeviceInfo:
        dev = DeviceInfo(
            id=f"dev-{uuid.uuid4().hex[:8]}",
            name=payload.name,
            model=payload.model,
            role=payload.role,
            host=payload.host,
            port=payload.port,
            cli_capable=payload.cli_capable,
            username=payload.username,
            password=payload.password,
            annotations=payload.annotations,
        )
        self.topology.devices.append(dev)
        self._sessions[dev.id] = VrpTelnetSession(dev)
        save_last_topology(self.topology)
        return dev

    async def update_device(self, device_id: str, payload: DeviceUpdate) -> DeviceInfo | None:
        dev = self.get_device(device_id)
        if not dev:
            return None
        was_connected = False
        sess = self._sessions.get(device_id)
        if sess and sess.connected and (payload.host is not None or payload.port is not None):
            was_connected = True
            await sess.disconnect()
        for field, val in payload.model_dump(exclude_none=True).items():
            setattr(dev, field, val)
        save_last_topology(self.topology)
        if was_connected and sess:
            try:
                await sess.connect()
            except Exception:
                pass
        return dev

    async def remove_device(self, device_id: str) -> bool:
        sess = self._sessions.pop(device_id, None)
        self._config_cache.pop(device_id, None)
        if sess:
            await sess.disconnect()
        before = len(self.topology.devices)
        self.topology.devices = [d for d in self.topology.devices if d.id != device_id]
        removed = len(self.topology.devices) < before
        if removed:
            save_last_topology(self.topology)
        return removed

    async def connect_device(self, device_id: str) -> DeviceInfo:
        dev = self.get_device(device_id)
        if not dev:
            raise KeyError(f"未找到设备 {device_id}")
        if not dev.cli_capable:
            raise ValueError(f"设备 {dev.name} ({dev.model}) 不支持 CLI Telnet 连接")
        sess = self._sessions.get(device_id)
        if not sess:
            sess = VrpTelnetSession(dev)
            self._sessions[device_id] = sess
        if sess.connected:
            # Already marked connected: actively probe & wake (auto-reconnects if socket froze)
            await sess.wakeup(force_reconnect=False)
        else:
            self.mark_config_dirty(device_id)
            await sess.connect()
        return dev

    async def wakeup_device(self, device_id: str, force_reconnect: bool = False) -> DeviceInfo:
        dev = self.get_device(device_id)
        if not dev:
            raise KeyError(f"未找到设备 {device_id}")
        sess = self._sessions.get(device_id)
        if not sess:
            sess = VrpTelnetSession(dev)
            self._sessions[device_id] = sess
        if force_reconnect:
            self.mark_config_dirty(device_id)
        await sess.wakeup(force_reconnect=force_reconnect)
        return dev

    async def disconnect_device(self, device_id: str) -> DeviceInfo | None:
        dev = self.get_device(device_id)
        sess = self._sessions.get(device_id)
        if sess:
            await sess.disconnect()
        return dev

    async def connect_all(self) -> dict[str, Any]:
        """Connect/wake CLI devices with bounded staggered concurrency (4 at a time) so large labs don't freeze eNSP."""
        cli_devs = [d for d in self.topology.devices if d.cli_capable]
        sem = asyncio.Semaphore(4)

        async def _connect_one(idx: int, dev: DeviceInfo) -> dict[str, Any]:
            # Gentle stagger avoids bursting all eNSP serial bridges at the exact same millisecond
            if idx > 0:
                await asyncio.sleep(min(0.12 * idx, 0.8))
            async with sem:
                try:
                    await self.connect_device(dev.id)
                    return {"id": dev.id, "name": dev.name, "connected": True, "error": None}
                except Exception as exc:
                    return {"id": dev.id, "name": dev.name, "connected": False, "error": str(exc)}

        results = list(await asyncio.gather(*[_connect_one(i, d) for i, d in enumerate(cli_devs)]))
        return {"results": results}

    async def disconnect_all(self) -> None:
        for sess in list(self._sessions.values()):
            await sess.disconnect()

    def get_topology_summary(self) -> dict[str, Any]:
        self.list_devices()  # refresh connection flags
        return topology_to_summary_dict(self.topology)


session_pool = SessionPool()
