from __future__ import annotations

import asyncio
import ipaddress
import re
from typing import Any

from app.core.live_state import collect_live_topology_state
from app.core.session_pool import SessionPool


def parse_vrp_ping(output: str) -> dict[str, Any]:
    """Parse Huawei VRP ping statistics (loss %, avg RTT ms)."""
    m_loss = re.search(r"(\d+(?:\.\d+)?)%\s*packet loss", output, re.IGNORECASE)
    loss = float(m_loss.group(1)) if m_loss else 100.0

    m_rtt = re.search(r"min/avg/max\s*=\s*[\d.]+/([\d.]+)/[\d.]+\s*ms", output, re.IGNORECASE)
    avg_ms = float(m_rtt.group(1)) if m_rtt else None

    reachable = loss < 100.0
    return {
        "reachable": reachable,
        "loss_pct": loss,
        "avg_ms": avg_ms,
    }


def parse_bgp_peers(output: str) -> int:
    """Parse Huawei 'display bgp peer' output and count Established neighbors."""
    return len(re.findall(r"\bEstablished\b", output, re.IGNORECASE))


def parse_vrrp_brief(output: str) -> list[dict[str, str]]:
    """Parse Huawei 'display vrrp brief' output to extract interface, VRID, and state (Master/Backup/Initialize)."""
    groups: list[dict[str, str]] = []
    for line in output.splitlines():
        m = re.match(
            r"^\s*((?:Vlanif|GigabitEthernet|Ethernet|GE|Eth|LoopBack)\S+)\s+(\d+)\s+"
            r"(Master|Backup|Initialize)\b",
            line,
            re.IGNORECASE,
        )
        if m:
            groups.append(
                {
                    "interface": m.group(1),
                    "vrid": m.group(2),
                    "state": m.group(3).capitalize(),
                }
            )
    return groups


def _strip_mask(ip_cidr: str) -> str:
    return ip_cidr.split("/")[0].strip()


def _network_key(ip_cidr: str) -> str:
    try:
        net = ipaddress.ip_interface(ip_cidr).network
        return str(net)
    except Exception:
        return ip_cidr


async def _collect_routing_summary(pool: SessionPool, device_id: str) -> tuple[str, dict[str, Any]]:
    dev = pool.get_device(device_id)
    sess = pool.get_session(device_id)
    if not dev or not sess or not sess.connected:
        return (dev.name if dev else device_id), {}

    await sess.ensure_user_view(by_ai=False)
    info: dict[str, Any] = {
        "ospf_full_peers": 0,
        "bgp_established_peers": 0,
        "vrrp_groups": [],
        "routes_summary": {},
    }

    # Routing table protocol statistics
    r_stat = await sess.execute_command(
        "display ip routing-table statistics", timeout=8.0, by_ai=False, expect_user_view=True
    )
    if not r_stat.has_error:
        for proto in ("Direct", "Static", "RIP", "OSPF", "BGP", "Summary"):
            m = re.search(rf"^\s*{proto}\s+(\d+)\s+(\d+)", r_stat.raw_output, re.MULTILINE | re.IGNORECASE)
            if m:
                info["routes_summary"][proto.lower()] = {
                    "total": int(m.group(1)),
                    "active": int(m.group(2)),
                }

    # OSPF neighbor check
    r_ospf = await sess.execute_command(
        "display ospf peer brief", timeout=8.0, by_ai=False, expect_user_view=True
    )
    if not r_ospf.has_error:
        full_count = len(re.findall(r"\bFull\b", r_ospf.raw_output, re.IGNORECASE))
        info["ospf_full_peers"] = full_count

    # BGP neighbor check
    r_bgp = await sess.execute_command(
        "display bgp peer", timeout=6.0, by_ai=False, expect_user_view=True
    )
    if not r_bgp.has_error:
        info["bgp_established_peers"] = parse_bgp_peers(r_bgp.raw_output)

    # VRRP brief check
    r_vrrp = await sess.execute_command(
        "display vrrp brief", timeout=6.0, by_ai=False, expect_user_view=True
    )
    if not r_vrrp.has_error:
        info["vrrp_groups"] = parse_vrrp_brief(r_vrrp.raw_output)

    return dev.name, info


async def run_full_network_audit(
    pool: SessionPool,
    include_loopback: bool = False,
    custom_targets: list[str] | None = None,
) -> dict[str, Any]:
    """
    Execute a comprehensive automated network acceptance check:
      1) Live link & interface health (cross-checking topology links vs UP/DOWN status)
      2) Routing table, OSPF/BGP neighbor & VRRP summary
      3) Pairwise L3 gateway/interface (+ optional LoopBack & custom IP) ping reachability matrix
    """
    live = await collect_live_topology_state(pool)
    live_devs: dict[str, Any] = live.get("devices", {})
    connected = [d for d in pool.list_devices() if d.connected and d.cli_capable]

    # 1. Link health check against .topo links
    link_checks: list[dict[str, Any]] = []
    for lk in pool.topology.links:
        s_if = live_devs.get(lk.src_device, {}).get("interfaces", {}).get(lk.src_interface)
        t_if = live_devs.get(lk.dst_device, {}).get("interfaces", {}).get(lk.dst_interface)
        if not s_if and not t_if:
            continue
        s_ok = (s_if.get("phy") == "up" and s_if.get("proto") == "up") if s_if else True
        t_ok = (t_if.get("phy") == "up" and t_if.get("proto") == "up") if t_if else True
        status = "up" if (s_ok and t_ok) else "down"
        link_checks.append(
            {
                "src_device": lk.src_device,
                "src_interface": lk.src_interface,
                "src_status": f"{s_if.get('phy', '-')}/{s_if.get('proto', '-')}" if s_if else "n/a",
                "dst_device": lk.dst_device,
                "dst_interface": lk.dst_interface,
                "dst_status": f"{t_if.get('phy', '-')}/{t_if.get('proto', '-')}" if t_if else "n/a",
                "ok": status == "up",
            }
        )

    # 2. Routing summary concurrently
    rt_results = await asyncio.gather(
        *[_collect_routing_summary(pool, d.id) for d in connected],
        return_exceptions=True,
    )
    routing_by_dev: dict[str, Any] = {}
    for item in rt_results:
        if isinstance(item, tuple):
            routing_by_dev[item[0]] = item[1]

    # 3. Build representative L3 endpoints (one per device+subnet, optionally including LoopBack)
    skip_prefixes = ("meth", "null") if include_loopback else ("meth", "null", "loopback")
    l3_endpoints: list[dict[str, str]] = []
    seen_device_net: set[tuple[str, str]] = set()
    for dev in connected:
        st = live_devs.get(dev.name, {})
        for if_name, if_st in st.get("interfaces", {}).items():
            ip_cidr = (if_st.get("ip") or "").strip()
            if not ip_cidr or if_name.lower().startswith(skip_prefixes):
                continue
            if if_st.get("phy") == "down":
                continue
            ip_plain = _strip_mask(ip_cidr)
            net_k = _network_key(ip_cidr)
            if (dev.name, net_k) in seen_device_net:
                continue
            seen_device_net.add((dev.name, net_k))
            l3_endpoints.append(
                {
                    "device_id": dev.id,
                    "device": dev.name,
                    "interface": if_name,
                    "ip": ip_plain,
                    "cidr": ip_cidr,
                    "subnet": net_k,
                }
            )

    # Select cross-device pairs across distinct endpoints (capped at 24 pairs for fast execution)
    max_auto_pairs = 24 if include_loopback else 18
    pairs: list[tuple[dict[str, str], dict[str, str]]] = []
    seen_pair_keys: set[tuple[str, str]] = set()
    for i, src in enumerate(l3_endpoints):
        for j, dst in enumerate(l3_endpoints):
            if i >= j or src["device"] == dst["device"]:
                continue
            pk = (src["ip"], dst["ip"])
            if pk in seen_pair_keys:
                continue
            seen_pair_keys.add(pk)
            pairs.append((src, dst))
            if len(pairs) >= max_auto_pairs:
                break
        if len(pairs) >= max_auto_pairs:
            break

    # Append custom target IP tests (from up to 2 representative source devices per target)
    valid_custom_ips: list[str] = []
    for raw_ip in custom_targets or []:
        tok = str(raw_ip or "").strip()
        if not tok:
            continue
        try:
            ipaddress.ip_address(tok)
            if tok not in valid_custom_ips:
                valid_custom_ips.append(tok)
        except ValueError:
            continue

    if valid_custom_ips and l3_endpoints:
        # Pick one representative endpoint per unique device (prefer non-LoopBack / router first)
        rep_sources: list[dict[str, str]] = []
        seen_src_devs: set[str] = set()
        for ep in l3_endpoints:
            if ep["device"] not in seen_src_devs:
                seen_src_devs.add(ep["device"])
                rep_sources.append(ep)
                if len(rep_sources) >= 2:
                    break
        for target_ip in valid_custom_ips[:8]:
            dst_ep = {
                "device_id": "",
                "device": "自定义目标",
                "interface": "custom",
                "ip": target_ip,
                "cidr": target_ip,
                "subnet": target_ip,
            }
            for src_ep in rep_sources:
                if src_ep["ip"] == target_ip:
                    continue
                pk = (src_ep["ip"], target_ip)
                if pk not in seen_pair_keys:
                    seen_pair_keys.add(pk)
                    pairs.append((src_ep, dst_ep))

    # Execute pings grouped per source device concurrently (sequential within each device lock)
    ping_matrix: list[dict[str, Any]] = []

    async def _run_ping_pair(src: dict[str, str], dst: dict[str, str]) -> dict[str, Any]:
        sess = pool.get_session(src["device_id"])
        if not sess or not sess.connected:
            return {
                "src_device": src["device"],
                "src_ip": src["ip"],
                "src_interface": src["interface"],
                "dst_device": dst["device"],
                "dst_ip": dst["ip"],
                "dst_interface": dst["interface"],
                "reachable": False,
                "loss_pct": 100.0,
                "avg_ms": None,
            }
        cmd = f"ping -a {src['ip']} -c 2 -t 800 {dst['ip']}"
        res = await sess.execute_command(cmd, timeout=12.0, by_ai=False, expect_user_view=True)
        parsed = parse_vrp_ping(res.raw_output)
        return {
            "src_device": src["device"],
            "src_ip": src["ip"],
            "src_interface": src["interface"],
            "dst_device": dst["device"],
            "dst_ip": dst["ip"],
            "dst_interface": dst["interface"],
            **parsed,
        }

    if pairs:
        ping_res = await asyncio.gather(*[_run_ping_pair(s, d) for s, d in pairs], return_exceptions=True)
        for item in ping_res:
            if isinstance(item, dict):
                ping_matrix.append(item)

    # 4. Aggregate acceptance score & issues
    issues: list[str] = []
    down_links = [lk for lk in link_checks if not lk["ok"]]
    for lk in down_links:
        issues.append(
            f"链路异常: {lk['src_device']}({lk['src_interface']} {lk['src_status']}) ↔ "
            f"{lk['dst_device']}({lk['dst_interface']} {lk['dst_status']})"
        )

    failed_pings = [pm for pm in ping_matrix if not pm["reachable"]]
    for pm in failed_pings:
        issues.append(
            f"连通失败: {pm['src_device']}({pm['src_ip']}) 无法 ping 通 {pm['dst_device']}({pm['dst_ip']})"
        )

    if not l3_endpoints and connected:
        issues.append("尚未检测到任何已配置 IP 地址的三层接口（请先配置路由器接口或交换机 Vlanif IP）")

    total_checks = len(link_checks) + len(ping_matrix)
    passed_checks = (len(link_checks) - len(down_links)) + (len(ping_matrix) - len(failed_pings))
    score = round((passed_checks / total_checks) * 100) if total_checks > 0 else 0

    return {
        "topo_name": pool.topology.topo_name,
        "connected_devices": len(connected),
        "l3_endpoint_count": len(l3_endpoints),
        "include_loopback": include_loopback,
        "custom_targets": valid_custom_ips,
        "score": score,
        "total_checks": total_checks,
        "passed_checks": passed_checks,
        "link_checks": link_checks,
        "ping_matrix": ping_matrix,
        "routing": routing_by_dev,
        "issues": issues,
        "live_state": live,
    }
