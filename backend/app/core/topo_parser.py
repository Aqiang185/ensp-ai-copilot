from __future__ import annotations

import math
import re
import uuid
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any

from app.schemas import CanvasNote, DeviceInfo, DeviceRole, LinkInfo, TopologyModel

NON_CLI_KEYWORDS = ("pc", "client", "server", "cloud", "hub", "fr", "sta", "cellphone", "mcs")
SWITCH_KEYWORDS = ("s3700", "s5700", "ce6800", "ce12800", "lsw", "sw", "switch")
FIREWALL_KEYWORDS = ("usg", "fw", "firewall")
AC_KEYWORDS = ("ac6", "ac", "ap")

XML_ENCODING_RE = re.compile(r'<\?xml[^>]*encoding=["\']([^"\']+)["\'][^>]*\?>', re.IGNORECASE)


def decode_topo_bytes(raw: bytes) -> str:
    """Decode real eNSP .topo files (which may be UTF-16LE, UTF-8, or GBK with encoding='UNICODE')."""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    # Check for null bytes indicating UTF-16LE without BOM
    if b"\x00<\x00" in raw[:128] or b"<\x00?" in raw[:128]:
        return raw.decode("utf-16-le", errors="replace")
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def sanitize_xml_header(xml_content: str) -> str:
    cleaned = xml_content.lstrip("\ufeff").strip()
    # Replace Huawei eNSP's non-standard encoding="UNICODE" with UTF-8
    cleaned = re.sub(
        r'(<\?xml[^>]*encoding=["\'])UNICODE(["\'][^>]*\?>)',
        r"\1UTF-8\2",
        cleaned,
        count=1,
        flags=re.IGNORECASE,
    )
    return cleaned


def classify_device(name: str, model: str, com_port: int | None = None) -> tuple[DeviceRole, bool]:
    combined = f"{model} {name}".lower()
    model_l = model.lower()
    name_l = name.lower()

    if any(k == model_l or k in model_l for k in NON_CLI_KEYWORDS) or name_l.startswith("pc"):
        if "cloud" in combined:
            return "cloud", False
        return "pc", False
    if any(k in combined for k in FIREWALL_KEYWORDS):
        return "firewall", True
    if any(k in combined for k in SWITCH_KEYWORDS):
        return "switch", True
    if any(k in model_l for k in ("ar", "ne", "router")) or name_l.startswith(("ar", "r")):
        return "router", True
    if any(k in model_l for k in AC_KEYWORDS):
        return "ac", True
    if com_port == 0:
        return "other", False
    return "other", True


def _get_attr(elem: ET.Element, *names: str, default: str = "") -> str:
    for n in names:
        val = elem.attrib.get(n)
        if val is not None and val != "":
            return val
    lower_map = {k.lower(): v for k, v in elem.attrib.items()}
    for n in names:
        val = lower_map.get(n.lower())
        if val is not None and val != "":
            return val
    return default


def _parse_float(val: str, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _parse_int(val: str, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _normalize_iface_prefix(raw_name: str) -> str:
    low = raw_name.strip().lower()
    if low in ("ge", "gigabitethernet"):
        return "GigabitEthernet"
    if low in ("eth", "ethernet", "fe"):
        return "Ethernet"
    if low in ("xge", "10ge", "xgigabitethernet"):
        return "XGigabitEthernet"
    if low in ("serial", "s"):
        return "Serial"
    return raw_name.strip() or "Ethernet"


def _extract_device_interfaces(dev_elem: ET.Element, role: DeviceRole) -> dict[str, str]:
    """
    Build global port index -> Huawei interface name map.
    Supports both:
      1) Real eNSP 1.3 format: <slot><interface interfacename="Ethernet" count="22"/><interface interfacename="GE" count="2"/></slot>
      2) Explicit per-interface format: <interface index="0" szName="Ethernet0/0/1"/>
    """
    iface_map: dict[str, str] = {}
    global_idx = 0
    # Routers & Firewalls start port numbering at 0/0/0; Switches & PCs start at 0/0/1
    base_num = 0 if role in ("router", "firewall") else 1
    per_prefix_counter: dict[str, int] = {}

    for elem in dev_elem.iter():
        tag = elem.tag.lower().split("}")[-1]
        if tag not in ("interface", "port", "if"):
            continue

        count_str = _get_attr(elem, "count")
        explicit_name = _get_attr(elem, "szName", "name", "ifName")

        if count_str and count_str.isdigit():
            count = int(count_str)
            raw_prefix = _get_attr(elem, "interfacename", "sztype", "type", default="Ethernet")
            prefix = _normalize_iface_prefix(raw_prefix)
            start_n = per_prefix_counter.get(prefix, base_num)
            for offset in range(count):
                port_num = start_n + offset
                iface_map[str(global_idx)] = f"{prefix}0/0/{port_num}"
                global_idx += 1
            per_prefix_counter[prefix] = start_n + count
        else:
            if_index = _get_attr(elem, "index", "id", "ifIndex")
            key = if_index if if_index != "" else str(global_idx)
            if not explicit_name:
                raw_prefix = _get_attr(elem, "interfacename", "type", "ifType", default="Ethernet")
                prefix = _normalize_iface_prefix(raw_prefix)
                n = per_prefix_counter.get(prefix, base_num)
                explicit_name = f"{prefix}0/0/{n}"
                per_prefix_counter[prefix] = n + 1
            iface_map[key] = explicit_name
            global_idx += 1

    return iface_map


def _parse_pc_settings(settings_str: str) -> list[str]:
    """Extract IP/Mask/Gateway or DHCP mode from eNSP PC 'settings' attribute."""
    if not settings_str:
        return []
    m_dhcp = re.search(r"-simpc_dhcp_state\s+(\d+)", settings_str)
    if m_dhcp and m_dhcp.group(1) == "1":
        return ["DHCP 自动获取"]
    m_ip = re.search(r"-simpc_ip\s+([0-9.]+)", settings_str)
    m_mask = re.search(r"-simpc_mask\s+([0-9.]+)", settings_str)
    m_gw = re.search(r"-simpc_gateway\s+([0-9.]+)", settings_str)
    ip = m_ip.group(1) if m_ip else "0.0.0.0"
    mask = m_mask.group(1) if m_mask else ""
    gw = m_gw.group(1) if m_gw else "0.0.0.0"
    if ip and ip != "0.0.0.0":
        parts = [f"IP: {ip}"]
        if mask and mask != "0.0.0.0":
            parts.append(f"Mask: {mask}")
        if gw and gw != "0.0.0.0":
            parts.append(f"GW: {gw}")
        return [" ".join(parts)]
    return []


def parse_ensp_topo(xml_content: str, filename: str = "topology.topo") -> TopologyModel:
    """Parse Huawei eNSP .topo XML file into a normalized TopologyModel."""
    cleaned = sanitize_xml_header(xml_content)
    root = ET.fromstring(cleaned)

    topo_name = _get_attr(root, "name", "topoName") or filename.rsplit(".", 1)[0]

    devices_by_id: dict[str, DeviceInfo] = {}
    device_coords: dict[str, tuple[float, float]] = {}
    device_ifaces: dict[str, dict[str, str]] = {}

    # 1. Extract devices
    raw_names: list[str] = []
    dev_elems: list[tuple[str, ET.Element, str, str, str, int, DeviceRole, bool, float, float]] = []

    for elem in root.iter():
        tag = elem.tag.lower().split("}")[-1]
        if tag in ("dev", "device", "node"):
            dev_id = _get_attr(elem, "id", "devId", "guid") or str(uuid.uuid4())[:8]
            name = _get_attr(elem, "name", "devName", "hostname", default=f"DEV_{dev_id[:4]}")
            model = _get_attr(elem, "model", "type", "dev_type", "deviceType", default="S3700")
            host = _get_attr(elem, "host", "ip", default="127.0.0.1")
            com_port = _parse_int(_get_attr(elem, "com_port", "comPort", "console_port", "port"), 0)

            role, cli_capable = classify_device(name, model, com_port)
            if cli_capable and com_port <= 0:
                com_port = 2000

            x = _parse_float(_get_attr(elem, "cx", "x", "posX", default="0"))
            y = _parse_float(_get_attr(elem, "cy", "y", "posY", default="0"))

            raw_names.append(name)
            dev_elems.append((dev_id, elem, name, model, host, com_port, role, cli_capable, x, y))

    # Disambiguate duplicate device names (common in real eNSP .topo files, e.g. two 'LSW6')
    name_counts = Counter(raw_names)
    for dev_id, elem, name, model, host, com_port, role, cli_capable, x, y in dev_elems:
        display_name = name
        if name_counts[name] > 1:
            suffix = f"-{com_port}" if cli_capable else f"-{dev_id[:4]}"
            display_name = f"{name}-{model}{suffix}"

        annotations = _parse_pc_settings(_get_attr(elem, "settings"))
        dev = DeviceInfo(
            id=dev_id,
            name=display_name,
            model=model,
            role=role,
            host=host,
            port=com_port,
            cli_capable=cli_capable,
            x=x,
            y=y,
            annotations=annotations,
        )
        devices_by_id[dev_id] = dev
        device_coords[dev_id] = (x, y)
        device_ifaces[dev_id] = _extract_device_interfaces(elem, role)

    devices_by_name = {d.name: d for d in devices_by_id.values()}

    # 2. Extract links
    links: list[LinkInfo] = []
    for elem in root.iter():
        tag = elem.tag.lower().split("}")[-1]
        if tag in ("line", "link", "connection"):
            src_id = _get_attr(elem, "srcDeviceID", "src_id", "src", "from")
            dst_id = _get_attr(elem, "destDeviceID", "dstDeviceID", "dst_id", "dst", "to")

            src_dev = devices_by_id.get(src_id) or devices_by_name.get(src_id)
            dst_dev = devices_by_id.get(dst_id) or devices_by_name.get(dst_id)
            if not src_dev or not dst_dev:
                continue

            pairs = [
                c
                for c in elem
                if c.tag.lower().split("}")[-1] in ("interfacepair", "pair", "endpoint")
            ]
            if pairs:
                for p in pairs:
                    src_if = _get_attr(p, "srcName", "srcInterface", "src_port")
                    dst_if = _get_attr(p, "destName", "dstName", "tarName", "destInterface", "dst_port")
                    if not src_if:
                        src_idx = _get_attr(p, "srcIndex", "src_index")
                        src_if = device_ifaces.get(src_dev.id, {}).get(
                            src_idx,
                            f"Ethernet0/0/{int(src_idx) + 1}" if src_idx.isdigit() else "Ethernet0/0/1",
                        )
                    if not dst_if:
                        dst_idx = _get_attr(p, "tarIndex", "destIndex", "dstIndex", "dst_index")
                        dst_if = device_ifaces.get(dst_dev.id, {}).get(
                            dst_idx,
                            f"Ethernet0/0/{int(dst_idx) + 1}" if dst_idx.isdigit() else "Ethernet0/0/1",
                        )
                    links.append(
                        LinkInfo(
                            src_device=src_dev.name,
                            src_interface=src_if,
                            dst_device=dst_dev.name,
                            dst_interface=dst_if,
                        )
                    )
            else:
                src_if = _get_attr(elem, "srcInterface", "src_port", "srcPort", default="Ethernet0/0/1")
                dst_if = _get_attr(elem, "destInterface", "dstInterface", "dst_port", "dstPort", default="Ethernet0/0/1")
                links.append(
                    LinkInfo(
                        src_device=src_dev.name,
                        src_interface=src_if,
                        dst_device=dst_dev.name,
                        dst_interface=dst_if,
                    )
                )

    # 3. Extract canvas text notes / <txttip> annotations
    raw_notes: list[str] = []
    canvas_notes: list[CanvasNote] = []
    for elem in root.iter():
        tag = elem.tag.lower().split("}")[-1]
        if tag in ("txttip", "note", "text", "label", "comment", "shape"):
            if tag == "shape" and _get_attr(elem, "type").lower() not in ("text", "note", ""):
                continue
            text = (_get_attr(elem, "content", "text", "value") or (elem.text or "")).strip()
            if not text:
                continue
            norm_text = " / ".join(ln.strip() for ln in text.splitlines() if ln.strip())
            raw_notes.append(text)

            # Calculate position & center point from either (cx, cy) or (left, top, right, bottom)
            if _get_attr(elem, "left") and _get_attr(elem, "right"):
                left = _parse_float(_get_attr(elem, "left"))
                top = _parse_float(_get_attr(elem, "top"))
                right = _parse_float(_get_attr(elem, "right"))
                bottom = _parse_float(_get_attr(elem, "bottom"))
                nx = (left + right) / 2.0
                ny = (top + bottom) / 2.0
                canvas_notes.append(
                    CanvasNote(
                        text=text,
                        x=left,
                        y=top,
                        width=max(0.0, right - left),
                        height=max(0.0, bottom - top),
                    )
                )
            else:
                nx = _parse_float(_get_attr(elem, "cx", "x", "posX", default="nan"), float("nan"))
                ny = _parse_float(_get_attr(elem, "cy", "y", "posY", default="nan"), float("nan"))
                if not math.isnan(nx) and not math.isnan(ny):
                    canvas_notes.append(CanvasNote(text=text, x=nx, y=ny))

            # Do not attach long global requirement paragraphs to a single device card
            if len(norm_text) > 60:
                continue

            target_dev_name = _get_attr(elem, "device", "target")
            if target_dev_name and target_dev_name in devices_by_name:
                devices_by_name[target_dev_name].annotations.append(norm_text)
            elif not math.isnan(nx) and not math.isnan(ny) and device_coords:
                nearest_id = min(
                    device_coords.keys(),
                    key=lambda did: math.hypot(
                        device_coords[did][0] - nx, device_coords[did][1] - ny
                    ),
                )
                dist = math.hypot(
                    device_coords[nearest_id][0] - nx, device_coords[nearest_id][1] - ny
                )
                if dist <= 180.0:
                    devices_by_id[nearest_id].annotations.append(norm_text)

    ordered_devices = sorted(
        devices_by_id.values(),
        key=lambda d: (not d.cli_capable, d.port, d.name),
    )

    return TopologyModel(
        topo_name=topo_name,
        devices=ordered_devices,
        links=links,
        raw_notes=raw_notes,
        canvas_notes=canvas_notes,
    )


def topology_to_summary_dict(topo: TopologyModel) -> dict[str, Any]:
    return {
        "topo_name": topo.topo_name,
        "devices": [
            {
                "id": d.id,
                "name": d.name,
                "model": d.model,
                "role": d.role,
                "host": d.host,
                "port": d.port,
                "cli_capable": d.cli_capable,
                "connected": d.connected,
                "busy_by_ai": d.busy_by_ai,
                "x": d.x,
                "y": d.y,
                "annotations": d.annotations,
            }
            for d in topo.devices
        ],
        "links": [l.model_dump() for l in topo.links],
        "canvas_notes": topo.raw_notes,
        "positioned_notes": [n.model_dump() for n in topo.canvas_notes],
    }
