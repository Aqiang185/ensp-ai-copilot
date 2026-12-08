import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ZoomIn, ZoomOut, Maximize2, Tag, StickyNote, Network, Activity, Loader2, ClipboardCheck, TerminalSquare, FileCode2, RefreshCw, Plug } from "lucide-react";
import type { CanvasNote, DeviceInfo, LinkInfo, LiveTopologyState } from "../types";

interface Props {
  topoName: string;
  devices: DeviceInfo[];
  links: LinkInfo[];
  notes: CanvasNote[];
  liveState: LiveTopologyState | null;
  refreshingState: boolean;
  onRefreshLiveState: () => void;
  onOpenAudit: () => void;
  selectedId: string | null;
  onSelectDevice: (id: string) => void;
  onDoubleClickDevice?: (id: string) => void;
  onQuickDisplay?: (dev: DeviceInfo, command: string) => void;
  onConnectDevice?: (dev: DeviceInfo) => void;
  onCollectConfig?: (dev: DeviceInfo) => void;
  onWakeupDevice?: (dev: DeviceInfo) => void;
}

const QUICK_DIAG_COMMANDS: Array<{ label: string; cmd: string; switchOnly?: boolean }> = [
  { label: "接口 IP 摘要", cmd: "display ip interface brief" },
  { label: "物理/协议状态", cmd: "display interface brief" },
  { label: "VLAN 划分详情", cmd: "display vlan", switchOnly: true },
  { label: "STP 生成树状态", cmd: "display stp brief", switchOnly: true },
  { label: "IP 路由表", cmd: "display ip routing-table" },
  { label: "OSPF 邻居摘要", cmd: "display ospf peer brief" },
  { label: "BGP 邻居状态", cmd: "display bgp peer" },
  { label: "VRRP 主备摘要", cmd: "display vrrp brief" },
];

function shortIf(name: string): string {
  return name
    .replace(/^GigabitEthernet/i, "GE")
    .replace(/^XGigabitEthernet/i, "XGE")
    .replace(/^Ethernet/i, "E")
    .replace(/^Serial/i, "S");
}

function DeviceGlyph({ role }: { role: DeviceInfo["role"] }) {
  if (role === "router") {
    return (
      <g>
        <circle r="22" fill="#0c2d48" stroke="#38bdf8" strokeWidth="2" />
        {/* Crossing router arrows */}
        <path
          d="M-11 -6 L-4 -6 M-7 -9 L-4 -6 L-7 -3 M11 6 L4 6 M7 3 L4 6 L7 9 M-11 6 L-4 6 M-7 3 L-4 6 L-7 9 M11 -6 L4 -6 M7 -9 L4 -6 L7 -3"
          stroke="#7dd3fc"
          strokeWidth="1.7"
          strokeLinecap="round"
          strokeLinejoin="round"
          fill="none"
        />
      </g>
    );
  }
  if (role === "switch") {
    return (
      <g>
        <rect x="-24" y="-17" width="48" height="34" rx="6" fill="#0d2b2a" stroke="#34d399" strokeWidth="2" />
        <path
          d="M-14 -6 L14 -6 M9 -10 L14 -6 L9 -2 M14 6 L-14 6 M-9 2 L-14 6 L-9 10"
          stroke="#6ee7b7"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
          fill="none"
        />
      </g>
    );
  }
  if (role === "firewall") {
    return (
      <g>
        <rect x="-22" y="-18" width="44" height="36" rx="6" fill="#3b1d0a" stroke="#f59e0b" strokeWidth="2" />
        <path
          d="M-14 -6 H14 M-14 4 H14 M-4 -14 V-6 M6 -6 V4 M-4 4 V14"
          stroke="#fbbf24"
          strokeWidth="1.6"
          fill="none"
        />
      </g>
    );
  }
  if (role === "pc") {
    return (
      <g>
        <rect x="-20" y="-16" width="40" height="25" rx="3" fill="#1e293b" stroke="#94a3b8" strokeWidth="1.8" />
        <rect x="-15" y="-12" width="30" height="17" rx="1.5" fill="#0f172a" />
        <path d="M-7 9 L-10 15 H10 L7 9 Z" fill="#64748b" />
      </g>
    );
  }
  return (
    <g>
      <rect x="-22" y="-16" width="44" height="32" rx="6" fill="#1e293b" stroke="#64748b" strokeWidth="1.8" />
      <circle r="4" fill="#94a3b8" />
    </g>
  );
}

export const TopologyView: React.FC<Props> = ({
  topoName,
  devices,
  links,
  notes,
  liveState,
  refreshingState,
  onRefreshLiveState,
  onOpenAudit,
  selectedId,
  onSelectDevice,
  onDoubleClickDevice,
  onQuickDisplay,
  onConnectDevice,
  onCollectConfig,
  onWakeupDevice,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);
  const dragStartRef = useRef({ x: 0, y: 0, panX: 0, panY: 0 });
  const [showIfaces, setShowIfaces] = useState(true);
  const [showNotes, setShowNotes] = useState(true);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [ctxMenu, setCtxMenu] = useState<{ dev: DeviceInfo; x: number; y: number } | null>(null);
  const userTransformedRef = useRef(false);
  const fitViewRef = useRef<() => void>(() => {});

  // Stable key that ONLY changes when a different topology or device set is loaded,
  // NOT on periodic status refreshes (connected / busy_by_ai polling).
  const topoIdentityKey = useMemo(
    () => `${topoName}|${devices.map((d) => `${d.id}:${d.x ?? 0},${d.y ?? 0}`).join(";")}`,
    [topoName, devices]
  );

  // Compute deterministic positions (fallback grid when devices have no coordinates)
  const positionedDevices = useMemo(() => {
    const hasCoords = devices.some((d) => (d.x ?? 0) !== 0 || (d.y ?? 0) !== 0);
    return devices.map((d, idx) => {
      if (hasCoords && ((d.x ?? 0) !== 0 || (d.y ?? 0) !== 0)) {
        return { ...d, px: d.x ?? 0, py: d.y ?? 0 };
      }
      const cols = Math.max(2, Math.ceil(Math.sqrt(devices.length)));
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      return { ...d, px: 160 + col * 210, py: 140 + row * 170 };
    });
  }, [devices]);

  const deviceByName = useMemo(() => {
    const map = new Map<string, (typeof positionedDevices)[number]>();
    for (const d of positionedDevices) map.set(d.name, d);
    return map;
  }, [positionedDevices]);

  const fitView = useCallback(() => {
    const el = containerRef.current;
    if (!el || positionedDevices.length === 0) return;
    const w = el.clientWidth;
    const h = el.clientHeight;
    if (w <= 0 || h <= 0) return;

    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;

    for (const d of positionedDevices) {
      minX = Math.min(minX, d.px - 70);
      maxX = Math.max(maxX, d.px + 70);
      minY = Math.min(minY, d.py - 55);
      maxY = Math.max(maxY, d.py + 65);
    }
    if (showNotes) {
      for (const n of notes) {
        if (n.x === 0 && n.y === 0) continue;
        minX = Math.min(minX, n.x - 10);
        minY = Math.min(minY, n.y - 10);
        maxX = Math.max(maxX, n.x + Math.max(n.width, 120));
        maxY = Math.max(maxY, n.y + Math.max(n.height, 36));
      }
    }

    const contentW = Math.max(200, maxX - minX);
    const contentH = Math.max(160, maxY - minY);
    const pad = 44;
    const scale = Math.min(1.4, Math.max(0.35, Math.min((w - pad * 2) / contentW, (h - pad * 2) / contentH)));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;

    setZoom(scale);
    setPan({ x: w / 2 - cx * scale, y: h / 2 - cy * scale });
  }, [positionedDevices, notes, showNotes]);

  fitViewRef.current = fitView;

  // Auto-fit ONLY when a genuinely new topology/device layout is loaded
  useEffect(() => {
    userTransformedRef.current = false;
    const t = setTimeout(() => fitViewRef.current(), 40);
    return () => clearTimeout(t);
  }, [topoIdentityKey]);

  // On pane resize, only re-fit if user has NOT manually zoomed/panned
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    let first = true;
    const ro = new ResizeObserver(() => {
      if (first) {
        first = false;
        return;
      }
      if (!userTransformedRef.current) {
        fitViewRef.current();
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const handleManualFit = () => {
    userTransformedRef.current = false;
    fitView();
  };

  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    const el = containerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.12 : 0.89;
    const nextZoom = Math.min(2.6, Math.max(0.28, zoom * factor));
    const ratio = nextZoom / zoom;
    userTransformedRef.current = true;
    setPan({
      x: mx - (mx - pan.x) * ratio,
      y: my - (my - pan.y) * ratio,
    });
    setZoom(nextZoom);
  };

  const handleMouseDown = (e: React.MouseEvent) => {
    if ((e.target as HTMLElement).closest("[data-topo-node]")) return;
    setDragging(true);
    dragStartRef.current = { x: e.clientX, y: e.clientY, panX: pan.x, panY: pan.y };
  };

  const handleMouseMove = (e: React.MouseEvent) => {
    if (!dragging) return;
    userTransformedRef.current = true;
    setPan({
      x: dragStartRef.current.panX + (e.clientX - dragStartRef.current.x),
      y: dragStartRef.current.panY + (e.clientY - dragStartRef.current.y),
    });
  };

  const handleMouseUp = () => setDragging(false);

  const hoveredDev = positionedDevices.find((d) => d.id === hoveredId) || null;
  const hoveredLinks = useMemo(() => {
    if (!hoveredDev) return [];
    return links.filter((l) => l.src_device === hoveredDev.name || l.dst_device === hoveredDev.name);
  }, [hoveredDev, links]);

  if (devices.length === 0) {
    return (
      <div className="w-full h-full bg-[#090e1a] flex flex-col items-center justify-center text-slate-400 text-xs p-6">
        <Network className="w-10 h-10 text-slate-600 mb-3" />
        <p className="text-sm font-medium text-slate-300 mb-1">暂无拓扑图数据</p>
        <p>请点击左侧「上传拓扑」导入 eNSP `.topo` 文件。</p>
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      onWheel={handleWheel}
      onMouseDown={handleMouseDown}
      onMouseMove={handleMouseMove}
      onMouseUp={handleMouseUp}
      onMouseLeave={handleMouseUp}
      className={`relative w-full h-full bg-[#090e1a] overflow-hidden select-none ${
        dragging ? "cursor-grabbing" : "cursor-grab"
      }`}
    >
      {/* Subtle blueprint grid background */}
      <svg className="w-full h-full block">
        <defs>
          <pattern id="topo-grid-sm" width="24" height="24" patternUnits="userSpaceOnUse">
            <path d="M 24 0 L 0 0 0 24" fill="none" stroke="#131d33" strokeWidth="1" />
          </pattern>
          <pattern id="topo-grid-lg" width="120" height="120" patternUnits="userSpaceOnUse">
            <rect width="120" height="120" fill="url(#topo-grid-sm)" />
            <path d="M 120 0 L 0 0 0 120" fill="none" stroke="#1b2944" strokeWidth="1" />
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill="url(#topo-grid-lg)" />

        <g transform={`translate(${pan.x}, ${pan.y}) scale(${zoom})`}>
          {/* 1. Canvas Notes (<txttip>) */}
          {showNotes &&
            notes.map((note, idx) => {
              const lines = note.text.split(/\r?\n/).filter((l) => l.trim() !== "");
              if (!lines.length) return null;
              const isMulti = lines.length > 1 || note.text.length > 26;
              const isTiny = note.text.length <= 5;
              const boxW = Math.max(
                note.width || 0,
                Math.min(390, Math.max(...lines.map((l) => l.length)) * 10 + 18)
              );
              const boxH = Math.max(note.height || 0, lines.length * 16 + 10);

              if (isTiny) {
                return (
                  <g key={`note-${idx}`} transform={`translate(${note.x}, ${note.y})`}>
                    <rect
                      x="-2"
                      y="-2"
                      width={Math.max(24, note.text.length * 8 + 8)}
                      height="18"
                      rx="4"
                      fill="#1e293b"
                      fillOpacity="0.88"
                      stroke="#334155"
                      strokeWidth="1"
                    />
                    <text x="3" y="11" fill="#fde68a" fontSize="11" fontFamily="Consolas, monospace">
                      {note.text}
                    </text>
                  </g>
                );
              }

              return (
                <g key={`note-${idx}`} transform={`translate(${note.x}, ${note.y})`}>
                  <rect
                    x="0"
                    y="0"
                    width={boxW}
                    height={boxH}
                    rx="6"
                    fill={isMulti ? "#112238" : "#122b23"}
                    fillOpacity="0.85"
                    stroke={isMulti ? "#2563eb" : "#10b981"}
                    strokeOpacity="0.45"
                    strokeWidth="1"
                  />
                  {lines.map((ln, li) => (
                    <text
                      key={li}
                      x="8"
                      y={15 + li * 16}
                      fill={isMulti ? "#cbd5e1" : "#a7f3d0"}
                      fontSize="11.5"
                      fontFamily='"Microsoft YaHei", Consolas, sans-serif'
                    >
                      {ln}
                    </text>
                  ))}
                </g>
              );
            })}

          {/* 2. Links */}
          {links.map((lk, idx) => {
            const s = deviceByName.get(lk.src_device);
            const t = deviceByName.get(lk.dst_device);
            if (!s || !t) return null;

            const isHighlighted =
              hoveredId === s.id || hoveredId === t.id || selectedId === s.id || selectedId === t.id;
            const bothConnected = (s.connected || !s.cli_capable) && (t.connected || !t.cli_capable);

            const sLive = liveState?.devices?.[s.name]?.interfaces?.[lk.src_interface];
            const tLive = liveState?.devices?.[t.name]?.interfaces?.[lk.dst_interface];
            const hasLive = Boolean(sLive || tLive);

            let strokeColor = isHighlighted ? "#38bdf8" : bothConnected ? "#22c55e" : "#475569";
            let strokeDash: string | undefined = undefined;
            if (hasLive && !isHighlighted) {
              const sDown = sLive?.phy === "down" || sLive?.proto === "down";
              const tDown = tLive?.phy === "down" || tLive?.proto === "down";
              const anyPhyDown = sLive?.phy === "down" || tLive?.phy === "down";
              if (anyPhyDown) {
                strokeColor = "#ef4444";
                strokeDash = "5 4";
              } else if (sDown || tDown) {
                strokeColor = "#f59e0b";
                strokeDash = "5 3";
              } else {
                strokeColor = "#22c55e";
              }
            }

            const dx = t.px - s.px;
            const dy = t.py - s.py;
            const sxLbl = s.px + dx * 0.25;
            const syLbl = s.py + dy * 0.25;
            const txLbl = s.px + dx * 0.75;
            const tyLbl = s.py + dy * 0.75;
            const fmtEndpoint = (ifName: string, st?: typeof sLive) => {
              const base = shortIf(ifName);
              const extras: string[] = [];
              if (st?.ip) extras.push(st.ip);
              else if (st?.vlans && st.vlans.length > 0) extras.push(`V${st.vlans.slice(0, 2).join(",")}`);
              if (st?.stp_state === "DISCARDING") extras.push("BLK");
              return extras.length ? `${base} ${extras.join(" ")}` : base;
            };
            const sShort = fmtEndpoint(lk.src_interface, sLive);
            const tShort = fmtEndpoint(lk.dst_interface, tLive);
            const sBlocked = sLive?.stp_state === "DISCARDING";
            const tBlocked = tLive?.stp_state === "DISCARDING";

            return (
              <g key={`link-${idx}`}>
                <line
                  x1={s.px}
                  y1={s.py}
                  x2={t.px}
                  y2={t.py}
                  stroke={strokeColor}
                  strokeDasharray={strokeDash}
                  strokeWidth={isHighlighted ? 2.6 : 2}
                  strokeOpacity={isHighlighted ? 0.95 : 0.8}
                />
                {/* Endpoint link dots (orange/red if STP blocked or down) */}
                <circle
                  cx={s.px + dx * 0.14}
                  cy={s.py + dy * 0.14}
                  r={sBlocked ? 4.5 : 3}
                  fill={sBlocked ? "#f97316" : sLive?.phy === "down" ? "#ef4444" : bothConnected ? "#4ade80" : "#64748b"}
                />
                <circle
                  cx={s.px + dx * 0.86}
                  cy={s.py + dy * 0.86}
                  r={tBlocked ? 4.5 : 3}
                  fill={tBlocked ? "#f97316" : tLive?.phy === "down" ? "#ef4444" : bothConnected ? "#4ade80" : "#64748b"}
                />

                {showIfaces && (
                  <>
                    <g transform={`translate(${sxLbl}, ${syLbl})`}>
                      <rect
                        x={-(sShort.length * 3.1 + 5)}
                        y="-8"
                        width={sShort.length * 6.2 + 10}
                        height="15"
                        rx="3"
                        fill={sBlocked ? "#431407" : "#090e1a"}
                        fillOpacity="0.92"
                        stroke={sBlocked ? "#f97316" : sLive?.ip ? "#0284c7" : "#334155"}
                        strokeWidth="0.9"
                      />
                      <text
                        textAnchor="middle"
                        y="3"
                        fill={sBlocked ? "#fdba74" : sLive?.ip ? "#7dd3fc" : "#94a3b8"}
                        fontSize="9.2"
                        fontFamily="Consolas, monospace"
                      >
                        {sShort}
                      </text>
                    </g>
                    <g transform={`translate(${txLbl}, ${tyLbl})`}>
                      <rect
                        x={-(tShort.length * 3.1 + 5)}
                        y="-8"
                        width={tShort.length * 6.2 + 10}
                        height="15"
                        rx="3"
                        fill={tBlocked ? "#431407" : "#090e1a"}
                        fillOpacity="0.92"
                        stroke={tBlocked ? "#f97316" : tLive?.ip ? "#0284c7" : "#334155"}
                        strokeWidth="0.9"
                      />
                      <text
                        textAnchor="middle"
                        y="3"
                        fill={tBlocked ? "#fdba74" : tLive?.ip ? "#7dd3fc" : "#94a3b8"}
                        fontSize="9.2"
                        fontFamily="Consolas, monospace"
                      >
                        {tShort}
                      </text>
                    </g>
                  </>
                )}
              </g>
            );
          })}

          {/* 3. Device Nodes */}
          {positionedDevices.map((dev) => {
            const isSelected = dev.id === selectedId;
            const isHovered = dev.id === hoveredId;

            return (
              <g
                key={dev.id}
                data-topo-node="true"
                transform={`translate(${dev.px}, ${dev.py})`}
                onClick={(e) => {
                  e.stopPropagation();
                  setCtxMenu(null);
                  if (dev.cli_capable) onSelectDevice(dev.id);
                }}
                onContextMenu={(e) => {
                  if (!dev.cli_capable) return;
                  e.preventDefault();
                  e.stopPropagation();
                  onSelectDevice(dev.id);
                  const rect = containerRef.current?.getBoundingClientRect();
                  const rawX = rect ? e.clientX - rect.left : e.clientX;
                  const rawY = rect ? e.clientY - rect.top : e.clientY;
                  const maxX = rect ? Math.max(12, rect.width - 215) : rawX;
                  const maxY = rect ? Math.max(12, rect.height - 290) : rawY;
                  setCtxMenu({ dev, x: Math.min(rawX, maxX), y: Math.min(rawY, maxY) });
                }}
                onDoubleClick={(e) => {
                  e.stopPropagation();
                  if (dev.cli_capable && onDoubleClickDevice) onDoubleClickDevice(dev.id);
                }}
                onMouseEnter={() => setHoveredId(dev.id)}
                onMouseLeave={() => setHoveredId((cur) => (cur === dev.id ? null : cur))}
                className={dev.cli_capable ? "cursor-pointer" : "cursor-default"}
              >
                {/* AI Busy Pulsing Halo */}
                {dev.busy_by_ai && (
                  <circle r="34" fill="none" stroke="#38bdf8" strokeWidth="2.5" strokeDasharray="6 4">
                    <animateTransform
                      attributeName="transform"
                      type="rotate"
                      from="0 0 0"
                      to="360 0 0"
                      dur="3s"
                      repeatCount="indefinite"
                    />
                  </circle>
                )}

                {/* Selection / Hover Ring */}
                {(isSelected || isHovered) && (
                  <rect
                    x="-31"
                    y="-25"
                    width="62"
                    height="50"
                    rx="11"
                    fill={isSelected ? "#3b82f6" : "#64748b"}
                    fillOpacity="0.16"
                    stroke={isSelected ? "#60a5fa" : "#94a3b8"}
                    strokeWidth={isSelected ? "2" : "1.2"}
                  />
                )}

                <DeviceGlyph role={dev.role} />

                {/* Connection status LED */}
                {dev.cli_capable && (
                  <circle
                    cx="20"
                    cy="-15"
                    r="4.5"
                    fill={dev.busy_by_ai ? "#38bdf8" : dev.connected ? "#22c55e" : "#475569"}
                    stroke="#090e1a"
                    strokeWidth="1.5"
                  />
                )}

                {/* STP Root Bridge Badge */}
                {liveState?.devices?.[dev.name]?.stp_is_root && (
                  <g transform="translate(0, -32)">
                    <rect x="-24" y="-8" width="48" height="15" rx="4" fill="#78350f" stroke="#f59e0b" strokeWidth="1" />
                    <text textAnchor="middle" y="3" fill="#fde68a" fontSize="9" fontWeight="700">
                      ROOT
                    </text>
                  </g>
                )}

                {/* Device Name Label */}
                <text
                  y="33"
                  textAnchor="middle"
                  fill={isSelected ? "#93c5fd" : "#f1f5f9"}
                  fontSize="12"
                  fontWeight="600"
                  fontFamily='"Microsoft YaHei", sans-serif'
                >
                  {dev.name}
                </text>

                {/* Sub-label: model + port or PC IP */}
                <text
                  y="46"
                  textAnchor="middle"
                  fill="#94a3b8"
                  fontSize="9.8"
                  fontFamily="Consolas, monospace"
                >
                  {dev.cli_capable
                    ? `${dev.model} :${dev.port}`
                    : dev.annotations[0]?.slice(0, 22) || dev.model}
                </text>
              </g>
            );
          })}
        </g>
      </svg>

      {/* Top-left info pill */}
      <div className="absolute top-3 left-3 flex items-center gap-2 px-3 py-1.5 rounded-lg bg-[#141c2f]/90 border border-slate-700/80 backdrop-blur-xs text-xs">
        <span className="font-semibold text-slate-100">{topoName || "当前拓扑"}</span>
        <span className="text-slate-500">·</span>
        <span className="text-emerald-400">
          {devices.filter((d) => d.connected).length}/{devices.filter((d) => d.cli_capable).length} 已连
        </span>
        <span className="text-slate-500">·</span>
        <span className="text-slate-400">{links.length} 条链路</span>
      </div>

      {/* Top-right controls */}
      <div className="absolute top-3 right-3 flex items-center gap-1.5 bg-[#141c2f]/90 border border-slate-700/80 backdrop-blur-xs rounded-lg p-1 text-xs">
        <button
          onClick={onRefreshLiveState}
          disabled={refreshingState}
          className="px-2 py-1 rounded flex items-center gap-1 cursor-pointer transition bg-emerald-600/20 text-emerald-300 hover:bg-emerald-600/30 disabled:opacity-50"
          title="采集所有已连接设备的接口 UP/DOWN、IP、VLAN 与 STP 根桥/阻塞端口状态并叠加到拓扑图"
        >
          {refreshingState ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Activity className="w-3.5 h-3.5" />}
          刷新现网
        </button>
        <button
          onClick={onOpenAudit}
          className="px-2 py-1 rounded flex items-center gap-1 cursor-pointer transition bg-sky-600/20 text-sky-300 hover:bg-sky-600/30"
          title="执行全网连通性验收矩阵（自动链路检查 + 路由统计 + 三层网关 ping -a 交叉互测）"
        >
          <ClipboardCheck className="w-3.5 h-3.5" />
          全网验收
        </button>
        <div className="w-px h-4 bg-slate-700 mx-0.5" />
        <button
          onClick={() => setShowIfaces((v) => !v)}
          className={`px-2 py-1 rounded flex items-center gap-1 cursor-pointer transition ${
            showIfaces ? "bg-blue-600/30 text-sky-300" : "text-slate-400 hover:text-slate-200"
          }`}
          title="显示/隐藏链路接口名称"
        >
          <Tag className="w-3.5 h-3.5" />
          接口
        </button>
        <button
          onClick={() => setShowNotes((v) => !v)}
          className={`px-2 py-1 rounded flex items-center gap-1 cursor-pointer transition ${
            showNotes ? "bg-emerald-600/25 text-emerald-300" : "text-slate-400 hover:text-slate-200"
          }`}
          title="显示/隐藏 eNSP 画布标注与实验要求"
        >
          <StickyNote className="w-3.5 h-3.5" />
          标注
        </button>
        <div className="w-px h-4 bg-slate-700 mx-0.5" />
        <button
          onClick={() => {
            userTransformedRef.current = true;
            setZoom((z) => Math.min(2.6, z * 1.18));
          }}
          className="p-1 rounded text-slate-300 hover:bg-slate-700 cursor-pointer"
          title="放大"
        >
          <ZoomIn className="w-3.5 h-3.5" />
        </button>
        <button
          onClick={() => {
            userTransformedRef.current = true;
            setZoom((z) => Math.max(0.28, z * 0.85));
          }}
          className="p-1 rounded text-slate-300 hover:bg-slate-700 cursor-pointer"
          title="缩小"
        >
          <ZoomOut className="w-3.5 h-3.5" />
        </button>
        <button
          onClick={handleManualFit}
          className="p-1 rounded text-slate-300 hover:bg-slate-700 cursor-pointer"
          title="自适应居中"
        >
          <Maximize2 className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* Bottom-left hover inspector */}
      {hoveredDev && (
        <div className="absolute bottom-3 left-3 max-w-xs rounded-lg bg-[#141c2f]/95 border border-slate-700 p-2.5 text-xs shadow-xl pointer-events-none">
          <div className="flex items-center justify-between gap-2 mb-1">
            <span className="font-semibold text-slate-100">{hoveredDev.name}</span>
            <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">
              {hoveredDev.model}
            </span>
          </div>
          {hoveredDev.cli_capable && (
            <div className="text-[11px] font-mono text-slate-400 mb-1">
              {hoveredDev.host}:{hoveredDev.port} · {hoveredDev.connected ? "已连接" : "未连接"}
              {liveState?.devices?.[hoveredDev.name]?.stp_is_root && (
                <span className="ml-1.5 px-1 py-0.5 rounded bg-amber-900/70 text-amber-300 text-[10px]">
                  STP 根桥
                </span>
              )}
            </div>
          )}
          {liveState?.devices?.[hoveredDev.name]?.vlanifs &&
            liveState.devices[hoveredDev.name].vlanifs!.length > 0 && (
              <div className="mb-1 text-[10.5px] font-mono text-sky-300">
                {liveState.devices[hoveredDev.name].vlanifs!.map((v) => `${v.name}: ${v.ip}`).join(" | ")}
              </div>
            )}
          {hoveredLinks.length > 0 && (
            <div className="space-y-0.5 text-[11px] text-slate-300 font-mono">
              {hoveredLinks.slice(0, 5).map((lk, i) => {
                const isSrc = lk.src_device === hoveredDev.name;
                return (
                  <div key={i} className="truncate">
                    {shortIf(isSrc ? lk.src_interface : lk.dst_interface)} ↔{" "}
                    {isSrc ? lk.dst_device : lk.src_device} (
                    {shortIf(isSrc ? lk.dst_interface : lk.src_interface)})
                  </div>
                );
              })}
            </div>
          )}
          {hoveredDev.cli_capable && (
            <div className="mt-1.5 text-[10px] text-slate-500">单击选中 · 双击开终端 · 右键快捷诊断</div>
          )}
        </div>
      )}

      {/* Right-click Quick Diagnostic Context Menu */}
      {ctxMenu && (
        <>
          <div
            className="fixed inset-0 z-40"
            onClick={() => setCtxMenu(null)}
            onContextMenu={(e) => {
              e.preventDefault();
              setCtxMenu(null);
            }}
          />
          <div
            style={{ left: ctxMenu.x, top: ctxMenu.y }}
            className="absolute z-50 w-52 rounded-lg bg-[#141e33] border border-slate-700 shadow-2xl py-1 text-xs overflow-hidden"
          >
            <div className="px-2.5 py-1.5 border-b border-slate-800 flex items-center justify-between gap-1.5">
              <span className="font-semibold text-slate-100 truncate">{ctxMenu.dev.name}</span>
              <span
                className={`text-[10px] px-1.5 py-0.5 rounded ${
                  ctxMenu.dev.connected
                    ? "bg-emerald-950/70 text-emerald-300"
                    : "bg-slate-800 text-slate-400"
                }`}
              >
                {ctxMenu.dev.connected ? "已连接" : "未连接"}
              </span>
            </div>

            {!ctxMenu.dev.connected ? (
              <button
                type="button"
                onClick={() => {
                  const target = ctxMenu.dev;
                  setCtxMenu(null);
                  onConnectDevice?.(target);
                }}
                className="w-full px-2.5 py-1.5 text-left text-emerald-300 hover:bg-slate-800 flex items-center gap-1.5 cursor-pointer"
              >
                <Plug className="w-3.5 h-3.5" />
                连接此设备
              </button>
            ) : (
              <>
                <div className="px-2.5 pt-1.5 pb-0.5 text-[10px] text-slate-500">快捷只读诊断（输出至终端）</div>
                {QUICK_DIAG_COMMANDS.filter(
                  (c) => !c.switchOnly || ctxMenu.dev.role === "switch"
                ).map((item) => (
                  <button
                    key={item.cmd}
                    type="button"
                    onClick={() => {
                      const target = ctxMenu.dev;
                      setCtxMenu(null);
                      onQuickDisplay?.(target, item.cmd);
                    }}
                    className="w-full px-2.5 py-1.5 text-left hover:bg-slate-800 flex items-center justify-between gap-2 cursor-pointer transition"
                  >
                    <span className="text-slate-200 flex items-center gap-1.5 truncate">
                      <TerminalSquare className="w-3 h-3 text-sky-400 shrink-0" />
                      {item.label}
                    </span>
                  </button>
                ))}
                <div className="my-1 border-t border-slate-800" />
                <button
                  type="button"
                  onClick={() => {
                    const target = ctxMenu.dev;
                    setCtxMenu(null);
                    onCollectConfig?.(target);
                  }}
                  className="w-full px-2.5 py-1.5 text-left text-sky-300 hover:bg-slate-800 flex items-center gap-1.5 cursor-pointer"
                >
                  <FileCode2 className="w-3.5 h-3.5" />
                  采集配置快照
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const target = ctxMenu.dev;
                    setCtxMenu(null);
                    onWakeupDevice?.(target);
                  }}
                  className="w-full px-2.5 py-1.5 text-left text-amber-300 hover:bg-slate-800 flex items-center gap-1.5 cursor-pointer"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  唤醒 / 重连 Console
                </button>
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
};
