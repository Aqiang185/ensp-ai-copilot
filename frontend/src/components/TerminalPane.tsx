import React, { useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import {
  RefreshCw,
  FileCode2,
  History,
  Eraser,
  TerminalSquare,
  Plug,
  Network,
  Rows2,
} from "lucide-react";
import type { CanvasNote, DeviceInfo, LinkInfo, LiveTopologyState } from "../types";
import { wsUrl } from "../api";
import { TopologyView } from "./TopologyView";

export type CenterViewMode = "split" | "topology" | "terminal";

interface Props {
  viewMode: CenterViewMode;
  onViewModeChange: (m: CenterViewMode) => void;
  topoName: string;
  devices: DeviceInfo[];
  links: LinkInfo[];
  notes: CanvasNote[];
  liveState: LiveTopologyState | null;
  refreshingState: boolean;
  onRefreshLiveState: () => void;
  onOpenAudit: () => void;
  device: DeviceInfo | null;
  onSelectDevice: (id: string) => void;
  onConnect: (dev: DeviceInfo) => void;
  onWakeup: (dev: DeviceInfo) => void;
  onQuickDisplay: (dev: DeviceInfo, command: string) => void;
  onCollectConfig: (dev: DeviceInfo) => void;
  onOpenSnapshots: (dev: DeviceInfo) => void;
}

export const TerminalPane: React.FC<Props> = ({
  viewMode,
  onViewModeChange,
  topoName,
  devices,
  links,
  notes,
  liveState,
  refreshingState,
  onRefreshLiveState,
  onOpenAudit,
  device,
  onSelectDevice,
  onConnect,
  onWakeup,
  onQuickDisplay,
  onCollectConfig,
  onOpenSnapshots,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const splitBodyRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const [topoRatio, setTopoRatio] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem("ensp_topo_ratio"));
      if (saved >= 20 && saved <= 80) return saved;
    } catch {
      // ignore
    }
    return 52;
  });
  const [resizingSplit, setResizingSplit] = useState(false);

  const startSplitResize = (e: React.MouseEvent) => {
    e.preventDefault();
    setResizingSplit(true);
    document.body.style.userSelect = "none";
    document.body.style.cursor = "row-resize";

    const onMove = (ev: MouseEvent) => {
      const body = splitBodyRef.current;
      if (!body) return;
      const rect = body.getBoundingClientRect();
      if (rect.height <= 0) return;
      const pct = ((ev.clientY - rect.top) / rect.height) * 100;
      const clamped = Math.min(80, Math.max(20, Math.round(pct * 10) / 10));
      setTopoRatio(clamped);
    };

    const onUp = () => {
      setResizingSplit(false);
      document.body.style.userSelect = "";
      document.body.style.cursor = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      setTopoRatio((cur) => {
        try {
          localStorage.setItem("ensp_topo_ratio", String(cur));
        } catch {
          // ignore
        }
        return cur;
      });
    };

    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  useEffect(() => {
    if (!containerRef.current) return;
    const term = new Terminal({
      cursorBlink: true,
      fontSize: 13.5,
      lineHeight: 1.32,
      fontFamily: '"Cascadia Code", Consolas, "Courier New", monospace',
      theme: {
        background: "#070b12",
        foreground: "#e5e7eb",
        cursor: "#facc15",
        selectionBackground: "#334155",
        green: "#4ade80",
        yellow: "#facc15",
        cyan: "#38bdf8",
        red: "#f87171",
      },
      scrollback: 3000,
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(containerRef.current);
    fit.fit();

    termRef.current = term;
    fitRef.current = fit;

    const ro = new ResizeObserver(() => {
      try {
        if (containerRef.current && containerRef.current.clientHeight > 0) {
          fit.fit();
        }
      } catch {
        // ignore resize race
      }
    });
    ro.observe(containerRef.current);

    return () => {
      ro.disconnect();
      term.dispose();
      termRef.current = null;
      fitRef.current = null;
    };
  }, []);

  // Re-fit xterm whenever viewMode reveals or resizes the terminal pane
  useEffect(() => {
    if (viewMode !== "topology") {
      const t = setTimeout(() => {
        try {
          fitRef.current?.fit();
        } catch {
          // ignore
        }
      }, 40);
      return () => clearTimeout(t);
    }
  }, [viewMode]);

  useEffect(() => {
    const term = termRef.current;
    if (!term) return;

    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }

    term.reset();

    if (!device) {
      term.writeln("\x1b[90m# 请在左侧或上方拓扑图中选择一台 CLI 设备并连接。\x1b[0m");
      return;
    }

    if (!device.connected) {
      term.writeln(`\x1b[33m[提示] 设备 ${device.name} (${device.host}:${device.port}) 尚未连接。\x1b[0m`);
      term.writeln("\x1b[90m点击右上角「连接设备」或在左侧点击插头图标建立 Telnet Console 连接。\x1b[0m");
      return;
    }

    const ws = new WebSocket(wsUrl(`/ws/terminal/${device.id}`));
    wsRef.current = ws;

    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "output" && typeof msg.data === "string") {
          term.write(msg.data);
        } else if (msg.type === "error") {
          term.writeln(`\r\n\x1b[31m[错误] ${msg.data}\x1b[0m`);
        }
      } catch {
        // ignore
      }
    };

    const dataDisp = term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "input", data }));
      }
    });

    return () => {
      dataDisp.dispose();
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
        ws.close();
      }
    };
  }, [device?.id, device?.connected]);

  const handleClear = () => {
    termRef.current?.clear();
  };

  return (
    <section className="flex-1 min-w-0 bg-[#070b12] flex flex-col h-full">
      {/* Center Top Bar */}
      <div className="h-12 px-3.5 bg-[#141c2f] border-b border-slate-800 flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2.5 min-w-0">
          {/* View mode switcher */}
          <div className="flex rounded-md bg-slate-900 p-0.5 border border-slate-700 text-xs shrink-0">
            <button
              onClick={() => onViewModeChange("split")}
              className={`px-2 py-1 rounded flex items-center gap-1 cursor-pointer transition ${
                viewMode === "split" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
              title="上方拓扑预览 + 下方实时终端"
            >
              <Rows2 className="w-3.5 h-3.5" />
              分屏
            </button>
            <button
              onClick={() => onViewModeChange("topology")}
              className={`px-2 py-1 rounded flex items-center gap-1 cursor-pointer transition ${
                viewMode === "topology" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
              title="全屏交互式拓扑预览"
            >
              <Network className="w-3.5 h-3.5" />
              拓扑预览
            </button>
            <button
              onClick={() => onViewModeChange("terminal")}
              className={`px-2 py-1 rounded flex items-center gap-1 cursor-pointer transition ${
                viewMode === "terminal" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
              title="全屏命令终端"
            >
              <TerminalSquare className="w-3.5 h-3.5" />
              命令终端
            </button>
          </div>

          {device && (
            <div className="flex items-center gap-2 min-w-0">
              <span className="text-sm font-mono font-semibold text-emerald-400 truncate">
                {device.name}
              </span>
              {device.current_view && device.connected && (
                <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-slate-800 text-amber-300 border border-slate-700 hidden xl:inline-block">
                  {device.current_view}
                </span>
              )}
              {device.busy_by_ai && (
                <span className="text-[11px] px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 border border-sky-500/40 animate-pulse shrink-0">
                  AI 写入中
                </span>
              )}
            </div>
          )}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {device && !device.connected && (
            <button
              onClick={() => onConnect(device)}
              className="px-2.5 py-1 text-xs rounded bg-emerald-600 hover:bg-emerald-500 text-white flex items-center gap-1 cursor-pointer transition"
            >
              <Plug className="w-3.5 h-3.5" />
              连接设备
            </button>
          )}
          {device && device.connected && (
            <>
              <button
                onClick={() => onCollectConfig(device)}
                className="px-2.5 py-1 text-xs rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 flex items-center gap-1 cursor-pointer transition"
                title="抓取当前配置并保存快照"
              >
                <FileCode2 className="w-3.5 h-3.5 text-sky-400" />
                采集配置
              </button>
              <button
                onClick={() => onOpenSnapshots(device)}
                className="px-2.5 py-1 text-xs rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 flex items-center gap-1 cursor-pointer transition"
                title="查看历史配置快照与变更 Diff"
              >
                <History className="w-3.5 h-3.5 text-amber-400" />
                快照 Diff
              </button>
              <button
                onClick={() => onWakeup(device)}
                className="p-1.5 text-xs rounded bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-emerald-300 border border-slate-700 cursor-pointer transition"
                title="唤醒 / 强制重连此设备 Console（解决 eNSP 长时间闲置假死）"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
            </>
          )}
          {viewMode !== "topology" && (
            <button
              onClick={handleClear}
              className="p-1.5 text-xs rounded bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 cursor-pointer transition"
              title="清屏"
            >
              <Eraser className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Main Split / Topology / Terminal Body */}
      <div ref={splitBodyRef} className="flex-1 min-h-0 flex flex-col overflow-hidden">
        {/* Topology Preview Pane */}
        {viewMode !== "terminal" && (
          <div
            style={viewMode === "split" ? { height: `${topoRatio}%` } : undefined}
            className={
              viewMode === "topology"
                ? "flex-1 min-h-0"
                : "min-h-[120px] shrink-0 overflow-hidden"
            }
          >
            <TopologyView
              topoName={topoName}
              devices={devices}
              links={links}
              notes={notes}
              liveState={liveState}
              refreshingState={refreshingState}
              onRefreshLiveState={onRefreshLiveState}
              onOpenAudit={onOpenAudit}
              selectedId={device?.id ?? null}
              onSelectDevice={onSelectDevice}
              onDoubleClickDevice={(id) => {
                onSelectDevice(id);
                if (viewMode === "topology") onViewModeChange("split");
              }}
              onQuickDisplay={(dev, cmd) => {
                onSelectDevice(dev.id);
                if (viewMode === "topology") onViewModeChange("split");
                onQuickDisplay(dev, cmd);
              }}
              onConnectDevice={onConnect}
              onCollectConfig={onCollectConfig}
              onWakeupDevice={onWakeup}
            />
          </div>
        )}

        {/* Horizontal Resize Divider (in Split mode) */}
        {viewMode === "split" && (
          <div
            onMouseDown={startSplitResize}
            onDoubleClick={() => {
              setTopoRatio(52);
              try {
                localStorage.setItem("ensp_topo_ratio", "52");
              } catch {
                // ignore
              }
            }}
            title="上下拖拽调整拓扑与终端高度（双击恢复默认）"
            className={`h-1.5 shrink-0 cursor-row-resize flex items-center justify-center transition-colors ${
              resizingSplit ? "bg-blue-500/80" : "bg-slate-800 hover:bg-blue-500/60"
            }`}
          >
            <div className="w-10 h-0.5 rounded-full bg-slate-500/70" />
          </div>
        )}

        {/* Persistent xterm.js Pane (kept mounted so scrollback & WS survive mode switches) */}
        <div
          className={
            viewMode === "topology"
              ? "hidden"
              : "flex-1 min-h-[100px] p-2 overflow-hidden bg-[#070b12]"
          }
        >
          <div ref={containerRef} className="w-full h-full" />
        </div>
      </div>
    </section>
  );
};
