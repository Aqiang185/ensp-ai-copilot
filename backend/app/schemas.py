from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field

DeviceRole = Literal["switch", "router", "firewall", "ac", "pc", "cloud", "other"]


class DeviceInfo(BaseModel):
    id: str
    name: str
    model: str = "S3700"
    role: DeviceRole = "switch"
    host: str = "127.0.0.1"
    port: int = 2000
    cli_capable: bool = True
    username: str = ""
    password: str = ""
    x: float = 0.0
    y: float = 0.0
    annotations: list[str] = Field(default_factory=list)
    connected: bool = False
    busy_by_ai: bool = False
    current_view: str = ""
    last_error: str | None = None


class CanvasNote(BaseModel):
    text: str
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0


class DeviceCreate(BaseModel):
    name: str
    model: str = "S3700"
    role: DeviceRole = "switch"
    host: str = "127.0.0.1"
    port: int = 2001
    cli_capable: bool = True
    username: str = ""
    password: str = ""
    annotations: list[str] = Field(default_factory=list)


class DeviceUpdate(BaseModel):
    name: str | None = None
    model: str | None = None
    role: DeviceRole | None = None
    host: str | None = None
    port: int | None = None
    cli_capable: bool | None = None
    username: str | None = None
    password: str | None = None


class LinkInfo(BaseModel):
    src_device: str
    src_interface: str
    dst_device: str
    dst_interface: str


class TopologyModel(BaseModel):
    topo_name: str = "untitled"
    devices: list[DeviceInfo] = Field(default_factory=list)
    links: list[LinkInfo] = Field(default_factory=list)
    raw_notes: list[str] = Field(default_factory=list)
    canvas_notes: list[CanvasNote] = Field(default_factory=list)


class CommandResult(BaseModel):
    device: str
    command: str
    raw_output: str
    view_after: str = ""
    has_error: bool = False
    error_message: str | None = None
    duration_ms: int = 0


class SnapshotMeta(BaseModel):
    id: str
    device_id: str
    device_name: str
    timestamp: str
    label: str
    line_count: int


class SnapshotDetail(SnapshotMeta):
    content: str


class ConfigDiffResponse(BaseModel):
    device_name: str
    from_snapshot: str
    to_snapshot: str
    diff: str
