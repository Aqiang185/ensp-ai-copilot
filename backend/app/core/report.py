from __future__ import annotations

from datetime import datetime

from app.core.persistence import load_chat_history
from app.core.safety import diff_snapshots, get_snapshot, list_snapshots
from app.core.session_pool import SessionPool


async def generate_lab_report_markdown(pool: SessionPool) -> tuple[str, str]:
    """Generate a comprehensive Markdown lab report covering topology, configs, diffs, and AI log."""
    topo = pool.topology
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    topo_title = topo.topo_name or "eNSP网络实验"

    lines: list[str] = [
        f"# {topo_title} — 网络自动化配置实验报告",
        "",
        f"> 生成时间：{now_str} · 由 **eNSP AI Copilot** 自动导出",
        "",
        "---",
        "",
        "## 一、实验拓扑与设备清单",
        "",
        "| 设备名称 | 型号 | 角色 | Console 地址 | 状态 | 备注/IP信息 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for dev in pool.list_devices():
        addr = f"`{dev.host}:{dev.port}`" if dev.cli_capable else "-"
        status = "已连接" if dev.connected else ("非CLI节点" if not dev.cli_capable else "未连接")
        notes = " ; ".join(dev.annotations) if dev.annotations else "-"
        lines.append(f"| {dev.name} | {dev.model} | {dev.role} | {addr} | {status} | {notes} |")

    if topo.links:
        lines.extend([
            "",
            "### 链路互联表",
            "",
            "| 源设备 | 源接口 | 目标设备 | 目标接口 |",
            "| :--- | :--- | :--- | :--- |",
        ])
        for lk in topo.links:
            lines.append(
                f"| {lk.src_device} | `{lk.src_interface}` | {lk.dst_device} | `{lk.dst_interface}` |"
            )

    if topo.raw_notes:
        lines.extend(["", "### 画布原始标注与实验要求", ""])
        for note in topo.raw_notes:
            cleaned = note.replace("\r\n", "\n").strip()
            if len(cleaned) > 5:
                lines.append(f"- {cleaned.replace(chr(10), ' / ')}")

    # Section 2: Current configs & diffs
    lines.extend(["", "---", "", "## 二、设备最终配置与变更对比", ""])
    cli_devs = [d for d in pool.list_devices() if d.cli_capable]
    for dev in cli_devs:
        lines.append(f"### {dev.name}（{dev.model}）")
        lines.append("")
        snaps = list_snapshots(dev.name, topo_name=topo.topo_name)

        # Diff oldest vs newest snapshot if >=2 snapshots exist
        if len(snaps) >= 2:
            try:
                diff_res = diff_snapshots(snaps[-1].id, snaps[0].id, topo_name=topo.topo_name)
                lines.extend([
                    "#### 配置变更 Diff（初始快照 → 最新快照）",
                    "",
                    "```diff",
                    diff_res.diff,
                    "```",
                    "",
                ])
            except Exception:
                pass

        # Include live config or latest snapshot content
        cfg_text = ""
        sess = pool.get_session(dev.id)
        if sess and sess.connected:
            try:
                cfg_text = await sess.get_current_configuration(by_ai=False)
            except Exception:
                cfg_text = ""
        if not cfg_text and snaps:
            detail = get_snapshot(snaps[0].id, topo_name=topo.topo_name)
            if detail:
                cfg_text = detail.content

        if cfg_text:
            lines.extend([
                "<details>",
                f"<summary>展开 {dev.name} 完整运行配置（{len(cfg_text.splitlines())} 行）</summary>",
                "",
                "```text",
                cfg_text,
                "```",
                "</details>",
                "",
            ])
        else:
            lines.extend(["*（暂无已采集配置或快照）*", ""])

    # Section 3: AI conversation log
    history = load_chat_history(topo.topo_name)
    if history:
        lines.extend(["---", "", "## 三、AI 自动化配置与验证记录", ""])
        for idx, msg in enumerate(history[-16:], start=1):
            role_label = "用户需求" if msg.get("role") == "user" else "AI 执行与验收报告"
            content = str(msg.get("content", "")).strip()
            if content:
                lines.extend([f"### {idx}. {role_label}", "", content, ""])

    filename = f"{topo_title}_实验报告.md"
    return filename, "\n".join(lines)
