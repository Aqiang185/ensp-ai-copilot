from __future__ import annotations

import difflib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Literal

from app.config import SNAPSHOTS_DIR
from app.core.persistence import topo_slug
from app.schemas import ConfigDiffResponse, SnapshotDetail, SnapshotMeta

CommandRisk = Literal["readonly", "config", "dangerous"]

READONLY_PREFIXES = ("display ", "dis ", "ping ", "tracert ", "screen-length")

DANGEROUS_PATTERNS = [
    re.compile(r"^\s*reboot\b", re.IGNORECASE),
    re.compile(r"^\s*reset\s+saved-configuration\b", re.IGNORECASE),
    re.compile(r"^\s*format\b", re.IGNORECASE),
    re.compile(r"^\s*delete\b", re.IGNORECASE),
    re.compile(r"^\s*startup\s+saved-configuration\b", re.IGNORECASE),
    re.compile(r"^\s*undo\s+interface\s+vlanif\b", re.IGNORECASE),
]


def classify_command_risk(command: str) -> CommandRisk:
    cmd = command.strip()
    cmd_l = cmd.lower()
    if any(p.search(cmd) for p in DANGEROUS_PATTERNS):
        return "dangerous"
    if cmd_l in ("display", "dis") or any(cmd_l.startswith(p) for p in READONLY_PREFIXES):
        return "readonly"
    return "config"


def find_dangerous_commands(commands: list[str]) -> list[str]:
    return [c for c in commands if classify_command_risk(c) == "dangerous"]


def _safe_filename_slug(name: str) -> str:
    # Avoid Windows NTFS illegal chars (especially ':' which creates Alternate Data Streams)
    slug = re.sub(r'[^A-Za-z0-9\u4e00-\u9fff_-]+', "_", name).strip("_")
    return slug or "device"


def _snapshot_dir_for(topo_name: str | None = None) -> Path:
    if topo_name:
        d = SNAPSHOTS_DIR / topo_slug(topo_name)
        d.mkdir(parents=True, exist_ok=True)
        return d
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    return SNAPSHOTS_DIR


def save_config_snapshot(
    device_id: str,
    device_name: str,
    content: str,
    label: str = "auto",
    topo_name: str | None = None,
) -> SnapshotMeta:
    now = datetime.now()
    ts_slug = now.strftime("%Y%m%d_%H%M%S_%f")[:19]
    snap_id = f"{_safe_filename_slug(device_name)}_{ts_slug}"
    meta = SnapshotMeta(
        id=snap_id,
        device_id=device_id,
        device_name=device_name,
        timestamp=now.isoformat(timespec="seconds"),
        label=label,
        line_count=len(content.splitlines()),
    )
    record = SnapshotDetail(**meta.model_dump(), content=content)
    target_dir = _snapshot_dir_for(topo_name)
    path = target_dir / f"{snap_id}.json"
    path.write_text(json.dumps(record.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def list_snapshots(device_name: str | None = None, topo_name: str | None = None) -> list[SnapshotMeta]:
    items: list[SnapshotMeta] = []
    search_dir = _snapshot_dir_for(topo_name)
    candidates = sorted(search_dir.glob("*.json"), reverse=True)
    # Fallback to root snapshots dir if isolated dir is empty and topo_name was given
    if not candidates and topo_name:
        candidates = sorted(SNAPSHOTS_DIR.glob("*.json"), reverse=True)
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if device_name and data.get("device_name", "").lower() != device_name.lower():
                continue
            items.append(SnapshotMeta(**{k: data[k] for k in SnapshotMeta.model_fields}))
        except Exception:
            continue
    return items


def get_snapshot(snap_id: str, topo_name: str | None = None) -> SnapshotDetail | None:
    if topo_name:
        p = _snapshot_dir_for(topo_name) / f"{snap_id}.json"
        if p.exists():
            return SnapshotDetail(**json.loads(p.read_text(encoding="utf-8")))
    direct = SNAPSHOTS_DIR / f"{snap_id}.json"
    if direct.exists():
        return SnapshotDetail(**json.loads(direct.read_text(encoding="utf-8")))
    # Search across topology subdirs
    for sub in SNAPSHOTS_DIR.iterdir():
        if sub.is_dir():
            p = sub / f"{snap_id}.json"
            if p.exists():
                return SnapshotDetail(**json.loads(p.read_text(encoding="utf-8")))
    return None


def diff_snapshots(from_id: str, to_id: str, topo_name: str | None = None) -> ConfigDiffResponse:
    s1 = get_snapshot(from_id, topo_name=topo_name)
    s2 = get_snapshot(to_id, topo_name=topo_name)
    if not s1 or not s2:
        raise KeyError("快照不存在")
    diff_lines = list(
        difflib.unified_diff(
            s1.content.splitlines(),
            s2.content.splitlines(),
            fromfile=f"{s1.device_name} ({s1.label} @ {s1.timestamp})",
            tofile=f"{s2.device_name} ({s2.label} @ {s2.timestamp})",
            lineterm="",
        )
    )
    return ConfigDiffResponse(
        device_name=s2.device_name,
        from_snapshot=from_id,
        to_snapshot=to_id,
        diff="\n".join(diff_lines) if diff_lines else "(无配置变更)",
    )


def _parse_vrp_sections(cfg: str) -> tuple[list[str], dict[str, list[str]]]:
    """Split Huawei VRP configuration into global lines and indented section blocks."""
    global_lines: list[str] = []
    sections: dict[str, list[str]] = {}
    cur_section: str | None = None

    skip_prefixes = ("#", "return", "[V", "!")
    for raw in cfg.splitlines():
        if not raw.strip() or raw.strip().startswith(skip_prefixes):
            cur_section = None
            continue
        if raw.startswith(" "):
            if cur_section is not None:
                sections.setdefault(cur_section, []).append(raw.strip())
        else:
            stripped = raw.strip()
            if stripped.startswith(("interface ", "rip", "ospf", "acl ", "ip pool ", "aaa", "user-interface ")):
                cur_section = stripped
                sections.setdefault(cur_section, [])
            else:
                cur_section = None
                global_lines.append(stripped)
    return global_lines, sections


def _make_undo_line(line: str) -> str | None:
    s = line.strip()
    if not s or s.startswith("undo "):
        return None
    if s.startswith("sysname "):
        return None  # restored explicitly if target has sysname
    if s.startswith("description "):
        return "undo description"
    if s.startswith("ip address "):
        return "undo ip address"
    if s.startswith("port default vlan "):
        return "undo port default vlan"
    if s.startswith("port trunk allow-pass vlan "):
        return f"undo {s}"
    if s.startswith("port link-type "):
        return "undo port link-type"
    if s.startswith("shutdown"):
        return "undo shutdown"
    if s.startswith("vlan batch "):
        return f"undo {s}"
    if s.startswith(("ip route-static ", "stp ", "dhcp ", "network ", "area ", "rule ", "nat ")):
        return f"undo {s}"
    return f"undo {s}"


def generate_rollback_commands(current_cfg: str, target_cfg: str) -> list[str]:
    """
    Generate minimal Huawei VRP CLI rollback commands to restore a device from
    current_cfg back to target_cfg.
    """
    cur_global, cur_secs = _parse_vrp_sections(current_cfg)
    tgt_global, tgt_secs = _parse_vrp_sections(target_cfg)

    cmds: list[str] = []

    # 1. Section-level rollback (interfaces, routing processes, pools, etc.)
    all_sections = list(dict.fromkeys(list(cur_secs.keys()) + list(tgt_secs.keys())))
    for sec in all_sections:
        if sec.startswith(("aaa", "user-interface ")):
            continue
        cur_body = cur_secs.get(sec, [])
        tgt_body = tgt_secs.get(sec, [])
        if cur_body == tgt_body:
            continue

        sec_cmds: list[str] = []
        # Undo commands added since target snapshot (reverse order to respect dependencies)
        removed = [ln for ln in reversed(cur_body) if ln not in tgt_body]
        for ln in removed:
            u = _make_undo_line(ln)
            if u:
                sec_cmds.append(u)

        # Re-apply commands present in target snapshot that were deleted/changed
        added = [ln for ln in tgt_body if ln not in cur_body]
        for ln in added:
            sec_cmds.append(ln)

        if sec_cmds:
            cmds.append(sec)
            cmds.extend(sec_cmds)
            cmds.append("quit")
        elif sec not in tgt_secs and sec.startswith(("interface Vlanif", "rip", "ospf", "ip pool ")):
            cmds.append(f"undo {sec}")

    # 2. Global-level rollback (routes, vlans, stp, sysname)
    for ln in reversed(cur_global):
        if ln not in tgt_global:
            u = _make_undo_line(ln)
            if u:
                cmds.append(u)
    for ln in tgt_global:
        if ln not in cur_global:
            cmds.append(ln)

    if not cmds:
        return []
    return ["system-view", *cmds, "return"]


def compact_vrp_config(cfg: str) -> str:
    """
    Strip noisy Huawei VRP boilerplate (empty unconfigured interfaces, '#' dividers,
    default user-interface/aaa lines, version banners) while preserving 100% of
    meaningful network config (sysname, VLANs, configured interfaces, IP, routing,
    STP, DHCP, ACL, NAT, VRRP, firewall zones/policies) to cut LLM tokens by 60-75%.
    """
    if not cfg or not cfg.strip():
        return "(空配置)"

    lines = cfg.splitlines()
    blocks: list[list[str]] = []
    cur_block: list[str] = []

    for raw in lines:
        s = raw.strip()
        if not s or s == "#" or s == "return" or s.startswith(("!", "[V", "Info:")):
            if cur_block:
                blocks.append(cur_block)
                cur_block = []
            continue
        if raw.startswith(" ") and cur_block:
            cur_block.append(raw.rstrip())
        else:
            if cur_block:
                blocks.append(cur_block)
            cur_block = [raw.rstrip()]
    if cur_block:
        blocks.append(cur_block)

    kept: list[str] = []
    noisy_ui_defaults = (
        "authentication-mode none",
        "screen-length 0",
        "idle-timeout",
        "undo smart-upgrade",
    )

    for blk in blocks:
        head = blk[0].strip()
        head_l = head.lower()
        body = [b.strip() for b in blk[1:] if b.strip()]

        # Drop completely empty interface blocks (e.g. unconfigured Ethernet0/0/1..24, MEth, NULL0)
        if head_l.startswith("interface "):
            if not body:
                continue
            if head_l.startswith(("interface meth", "interface null")):
                continue

        # Drop default boilerplate user-interface blocks that carry no custom auth/protocol config
        if head_l.startswith("user-interface "):
            meaningful = [b for b in body if not any(b.lower().startswith(p) for p in noisy_ui_defaults)]
            if not meaningful:
                continue

        # Drop factory default aaa block if it only has default local-user admin/huawei boilerplate
        if head_l == "aaa":
            meaningful = [
                b
                for b in body
                if not any(
                    k in b.lower()
                    for k in (
                        "authentication-scheme default",
                        "authorization-scheme default",
                        "accounting-scheme default",
                        "domain default",
                        "local-user admin password",
                        "local-user admin service-type http",
                        "local-user admin privilege",
                    )
                )
            ]
            if not meaningful:
                continue

        # Drop standalone factory noise lines
        if head_l in (
            "undo info-center enable",
            "info-center enable",
            "undo http server enable",
            "undo http secure-server enable",
            "drop illegal-mac alarm",
            "set memory-usage threshold 0",
        ):
            continue

        kept.extend(blk)

    result = "\n".join(kept).strip()
    return result or "(默认出厂配置，暂无自定义业务配置)"
