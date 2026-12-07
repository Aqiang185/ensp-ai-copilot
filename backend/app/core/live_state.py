from __future__ import annotations

import asyncio
import re
from typing import Any

from app.core.session_pool import SessionPool


def normalize_if_name(name: str) -> str:
    """Normalize Huawei abbreviated interface names (GE0/0/1, Eth0/0/1) to full canonical form."""
    s = name.strip()
    s = re.sub(r"^XGigabitEthernet", "XGigabitEthernet", s, flags=re.IGNORECASE)
    s = re.sub(r"^XGE(?=\d)", "XGigabitEthernet", s, flags=re.IGNORECASE)
    s = re.sub(r"^GE(?=\d)", "GigabitEthernet", s, flags=re.IGNORECASE)
    s = re.sub(r"^Eth(?=\d)", "Ethernet", s, flags=re.IGNORECASE)
    s = re.sub(r"^E(?=\d)", "Ethernet", s, flags=re.IGNORECASE)
    s = re.sub(r"^G(?=\d)", "GigabitEthernet", s, flags=re.IGNORECASE)
    return s


def parse_ip_interface_brief(output: str) -> dict[str, dict[str, Any]]:
    """Parse Huawei 'display ip interface brief' output."""
    result: dict[str, dict[str, Any]] = {}
    for line in output.splitlines():
        m = re.match(
            r"^\s*((?:GigabitEthernet|Ethernet|XGigabitEthernet|Vlanif|LoopBack|MEth|Serial|Tunnel)\S+)\s+"
            r"(\S+)\s+(\*?up|\*?down|\^down)\s+(\*?up|\*?down|\^down)",
            line,
            re.IGNORECASE,
        )
        if not m:
            continue
        if_name = normalize_if_name(m.group(1))
        ip_str = m.group(2)
        phy = "up" if "up" in m.group(3).lower() else "down"
        proto = "up" if "up" in m.group(4).lower() else "down"
        result[if_name] = {
            "ip": "" if ip_str.lower() == "unassigned" else ip_str,
            "phy": phy,
            "proto": proto,
        }
    return result


def parse_interface_brief(output: str) -> dict[str, dict[str, Any]]:
    """Parse Huawei 'display interface brief' output (covers L2 switch ports)."""
    result: dict[str, dict[str, Any]] = {}
    for line in output.splitlines():
        m = re.match(
            r"^\s*((?:GigabitEthernet|Ethernet|XGigabitEthernet|GE|Eth|Vlanif|MEth|Serial)\d+/\d+/\d+|\S*Vlanif\d+)\s+"
            r"(\*?up|\*?down|\^down)\s+(\*?up|\*?down|\^down)",
            line,
            re.IGNORECASE,
        )
        if not m:
            continue
        if_name = normalize_if_name(m.group(1))
        phy = "up" if "up" in m.group(2).lower() else "down"
        proto = "up" if "up" in m.group(3).lower() else "down"
        result[if_name] = {"phy": phy, "proto": proto}
    return result


def parse_stp_brief(output: str) -> tuple[bool, dict[str, dict[str, str]]]:
    """
    Parse Huawei 'display stp brief' output.
    Returns (is_root_bridge, {if_name: {role, state}}).
    """
    ports: dict[str, dict[str, str]] = {}
    for line in output.splitlines():
        m = re.match(
            r"^\s*\d+\s+((?:GigabitEthernet|Ethernet|XGigabitEthernet|GE|Eth)\S+)\s+"
            r"(ROOT|DESI|ALTE|BACK|MAST|DISABLED)\s+"
            r"(FORWARDING|DISCARDING|LEARNING|LISTENING)",
            line,
            re.IGNORECASE,
        )
        if not m:
            continue
        if_name = normalize_if_name(m.group(1))
        ports[if_name] = {
            "stp_role": m.group(2).upper(),
            "stp_state": m.group(3).upper(),
        }

    if not ports:
        return False, ports
    roles = {p["stp_role"] for p in ports.values()}
    # On a root bridge, all active STP ports are DESI (no ROOT or ALTE port)
    is_root = ("DESI" in roles) and ("ROOT" not in roles) and ("ALTE" not in roles)
    return is_root, ports


def parse_display_vlan_ports(output: str) -> dict[str, list[int]]:
    """Parse 'display vlan' to extract VLAN IDs per interface."""
    if_vlans: dict[str, list[int]] = {}
    current_vid: int | None = None
    for line in output.splitlines():
        m_vid = re.match(r"^\s*(\d+)\s+common\b", line)
        if m_vid:
            current_vid = int(m_vid.group(1))
        if current_vid is None or current_vid == 1:
            continue
        for pm in re.finditer(r"(GE|Eth|XGE)(\d+/\d+/\d+)", line):
            if_name = normalize_if_name(pm.group(1) + pm.group(2))
            if_vlans.setdefault(if_name, [])
            if current_vid not in if_vlans[if_name]:
                if_vlans[if_name].append(current_vid)
    return if_vlans


async def _collect_one_device_state(pool: SessionPool, device_id: str) -> tuple[str, dict[str, Any]]:
    dev = pool.get_device(device_id)
    sess = pool.get_session(device_id)
    if not dev or not sess or not sess.connected:
        return (dev.name if dev else device_id), {"connected": False, "interfaces": {}}

    await sess.ensure_user_view(by_ai=False)
    interfaces: dict[str, dict[str, Any]] = {}
    vlanifs: list[dict[str, str]] = []
    stp_is_root = False

    # 1. Layer-2/Physical brief
    res_if = await sess.execute_command("display interface brief", timeout=10.0, by_ai=False, expect_user_view=True)
    if not res_if.has_error:
        for k, v in parse_interface_brief(res_if.raw_output).items():
            interfaces.setdefault(k, {}).update(v)

    # 2. Layer-3 IP brief
    res_ip = await sess.execute_command("display ip interface brief", timeout=10.0, by_ai=False, expect_user_view=True)
    if not res_ip.has_error:
        for k, v in parse_ip_interface_brief(res_ip.raw_output).items():
            if k.lower().startswith("vlanif") and v.get("ip"):
                vlanifs.append({"name": k, "ip": v["ip"], "status": v["proto"]})
            interfaces.setdefault(k, {}).update(v)

    # 3. Switch-only: STP & VLAN membership
    if dev.role == "switch":
        res_stp = await sess.execute_command("display stp brief", timeout=10.0, by_ai=False, expect_user_view=True)
        if not res_stp.has_error:
            stp_is_root, stp_ports = parse_stp_brief(res_stp.raw_output)
            for k, v in stp_ports.items():
                interfaces.setdefault(k, {}).update(v)

        res_vlan = await sess.execute_command("display vlan", timeout=10.0, by_ai=False, expect_user_view=True)
        if not res_vlan.has_error:
            for k, vids in parse_display_vlan_ports(res_vlan.raw_output).items():
                interfaces.setdefault(k, {})["vlans"] = vids

    return dev.name, {
        "connected": True,
        "sysname": sess.current_view.strip("<>[]") or dev.name,
        "stp_is_root": stp_is_root,
        "vlanifs": vlanifs,
        "interfaces": interfaces,
    }


async def collect_live_topology_state(pool: SessionPool) -> dict[str, Any]:
    """Concurrently collect live interface, IP, VLAN, and STP state across all connected devices."""
    connected = [d for d in pool.list_devices() if d.connected and d.cli_capable]
    if not connected:
        return {"devices": {}, "collected_count": 0}

    results = await asyncio.gather(
        *[_collect_one_device_state(pool, d.id) for d in connected],
        return_exceptions=True,
    )
    device_states: dict[str, Any] = {}
    for item in results:
        if isinstance(item, tuple):
            name, state = item
            device_states[name] = state
    return {"devices": device_states, "collected_count": len(device_states)}
