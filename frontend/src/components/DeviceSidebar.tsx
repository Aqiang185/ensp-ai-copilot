import React, { useRef } from "react";
import {
  Upload,
  Plus,
  Plug,
  PlugZap,
  Trash2,
  Monitor,
  Network,
  Router,
  Shield,
  Wifi,
  Radar,
  FolderGit2,
  ArrowUpCircle,
  ExternalLink,
  Save,
  Download,
} from "lucide-react";
import type { AppInfo, DeviceInfo, SavedProject, UpdateCheckResult } from "../types";

interface Props {
  width: number;
  topoName: string;
  projects: SavedProject[];
  devices: DeviceInfo[];
  selectedId: string | null;
  loadingAction: string | null;
  appInfo: AppInfo | null;
  updateInfo: UpdateCheckResult | null;
  checkingUpdate: boolean;
  onSelect: (id: string) => void;
  onSwitchProject: (slug: string) => void;
  onDeleteProject: (slug: string) => void;
  onUploadTopo: (file: File) => void;
  onOpenAddModal: () => void;
  onOpenPortScan: () => void;
  onOpenAboutUpdate: () => void;
  onConnectAll: () => void;
  onSaveAll: () => void;
  onExportConfigs: () => void;
  onToggleConnect: (dev: DeviceInfo) => void;
  onDelete: (dev: DeviceInfo) => void;
}

function RoleIcon({ role }: { role: DeviceInfo["role"] }) {
  switch (role) {
    case "router":
      return <Router className="w-3.5 h-3.5 text-sky-400" />;
    case "firewall":
      return <Shield className="w-3.5 h-3.5 text-amber-400" />;
    case "ac":
      return <Wifi className="w-3.5 h-3.5 text-purple-400" />;
    case "pc":
    case "cloud":
      return <Monitor className="w-3.5 h-3.5 text-slate-400" />;
    default:
      return <Network className="w-3.5 h-3.5 text-emerald-400" />;
  }
}

export const DeviceSidebar: React.FC<Props> = ({
  width,
  topoName,
  projects,
  devices,
  selectedId,
  loadingAction,
  appInfo,
  updateInfo,
  checkingUpdate,
  onSelect,
  onSwitchProject,
  onDeleteProject,
  onUploadTopo,
  onOpenAddModal,
  onOpenPortScan,
  onOpenAboutUpdate,
  onConnectAll,
  onSaveAll,
  onExportConfigs,
  onToggleConnect,
  onDelete,
}) => {
  const fileRef = useRef<HTMLInputElement>(null);

  const cliDevices = devices.filter((d) => d.cli_capable);
  const nonCliDevices = devices.filter((d) => !d.cli_capable);

  return (
    <aside
      style={{ width }}
      className="shrink-0 bg-[#141c2f] flex flex-col h-full select-none overflow-hidden"
    >
      {/* Header */}
      <div className="h-12 px-3 border-b border-slate-800 flex items-center justify-between gap-2">
        <span className="text-sm font-semibold text-slate-100 tracking-wide">设备管理</span>
        <div className="flex items-center gap-1.5">
          <input
            ref={fileRef}
            type="file"
            accept=".topo,.xml"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) onUploadTopo(f);
              e.target.value = "";
            }}
          />
          <button
            onClick={() => fileRef.current?.click()}
            disabled={!!loadingAction}
            className="px-2 py-1 text-xs rounded bg-slate-700/80 hover:bg-slate-600 text-slate-100 flex items-center gap-1 transition cursor-pointer disabled:opacity-50"
            title="上传 eNSP .topo 拓扑文件"
          >
            <Upload className="w-3 h-3" />
            上传拓扑
          </button>
          <button
            onClick={onOpenAddModal}
            className="px-2 py-1 text-xs rounded bg-blue-600 hover:bg-blue-500 text-white flex items-center gap-1 transition cursor-pointer"
            title="手动添加设备"
          >
            <Plus className="w-3 h-3" />
            添加
          </button>
        </div>
      </div>

      {/* Multi-session Topology Project Switcher */}
      {projects.length > 0 && (
        <div className="px-3 py-1.5 border-b border-slate-800/80 bg-[#101726] flex items-center gap-1.5 text-xs">
          <FolderGit2 className="w-3.5 h-3.5 text-sky-400 shrink-0" />
          <select
            value={projects.find((p) => p.topo_name === topoName)?.slug || projects[0]?.slug || ""}
            onChange={(e) => onSwitchProject(e.target.value)}
            className="flex-1 min-w-0 bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-[11px] text-slate-200 focus:outline-none focus:border-blue-500 cursor-pointer"
            title="切换已保存拓扑项目（按拓扑隔离对话历史与配置快照）"
          >
            {projects.map((p) => (
              <option key={p.slug} value={p.slug}>
                {p.topo_name} ({p.cli_device_count}台)
              </option>
            ))}
          </select>
          <button
            onClick={() => {
              const cur = projects.find((p) => p.topo_name === topoName) || projects[0];
              if (cur) onDeleteProject(cur.slug);
            }}
            className="p-1 rounded text-slate-500 hover:text-rose-400 hover:bg-slate-800 cursor-pointer"
            title="删除当前项目记录（不影响本地 .topo 原文件）"
          >
            <Trash2 className="w-3 h-3" />
          </button>
        </div>
      )}

      {/* Quick toolbar */}
      <div className="px-3 py-2 border-b border-slate-800/80 flex items-center gap-1.5 bg-[#111829]">
        {cliDevices.length > 0 && (
          <button
            onClick={onConnectAll}
            disabled={loadingAction === "connect-all"}
            className="flex-1 py-1.5 px-2 text-xs rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 flex items-center justify-center gap-1 transition cursor-pointer disabled:opacity-50"
            title="一键连接全部 CLI 设备"
          >
            <PlugZap className="w-3.5 h-3.5 text-sky-400" />
            {loadingAction === "connect-all" ? "连接中..." : "全连设备"}
          </button>
        )}
        <button
          onClick={onOpenPortScan}
          className={`${cliDevices.length > 0 ? "px-2.5" : "flex-1"} py-1.5 text-xs rounded bg-slate-800 hover:bg-slate-700 text-amber-300 border border-slate-700 flex items-center justify-center gap-1 transition cursor-pointer`}
          title="扫描本机 127.0.0.1:2000-2050 开放的 eNSP 串口端口并校准偏移"
        >
          <Radar className="w-3.5 h-3.5" />
          端口扫描
        </button>
      </div>

      {/* Zero-Token Batch Ops Strip (Save All + Export .cfg ZIP) */}
      {cliDevices.some((d) => d.connected) && (
        <div className="px-3 py-1.5 border-b border-slate-800/80 bg-[#101726]/70 flex items-center gap-1.5">
          <button
            onClick={onSaveAll}
            disabled={!!loadingAction}
            className="flex-1 py-1 px-2 text-[11px] rounded bg-slate-800/90 hover:bg-slate-700 text-emerald-300 border border-slate-700/90 flex items-center justify-center gap-1 transition cursor-pointer disabled:opacity-50"
            title="并发安全保存所有在线设备的当前配置（0 Token 消耗）"
          >
            <Save className="w-3 h-3" />
            {loadingAction === "save-all" ? "保存中..." : "全网保存"}
          </button>
          <button
            onClick={onExportConfigs}
            disabled={!!loadingAction}
            className="flex-1 py-1 px-2 text-[11px] rounded bg-slate-800/90 hover:bg-slate-700 text-sky-300 border border-slate-700/90 flex items-center justify-center gap-1 transition cursor-pointer disabled:opacity-50"
            title="并发采集所有在线设备纯净配置并打包为 .cfg ZIP 下载"
          >
            <Download className="w-3 h-3" />
            导出 .cfg 包
          </button>
        </div>
      )}

      {/* Device list */}
      <div className="flex-1 overflow-y-auto p-2.5 space-y-2">
        {devices.length === 0 ? (
          <div className="text-center py-10 px-3 text-slate-500 text-xs leading-relaxed">
            <Network className="w-8 h-8 mx-auto mb-2.5 text-slate-600" />
            <p className="text-slate-400 font-medium mb-1">尚未加载拓扑</p>
            <p>请点击上方「上传拓扑」导入 eNSP `.topo` 文件，或点击「添加」手动录入设备连接。</p>
          </div>
        ) : (
          <>
            {cliDevices.map((dev) => {
              const selected = dev.id === selectedId;
              const statusBar = dev.busy_by_ai
                ? "border-l-sky-400"
                : dev.connected
                ? "border-l-emerald-400"
                : dev.last_error
                ? "border-l-rose-500"
                : "border-l-slate-600";

              return (
                <div
                  key={dev.id}
                  onClick={() => onSelect(dev.id)}
                  className={`group rounded-md border border-l-[3px] px-2.5 py-2 transition cursor-pointer ${statusBar} ${
                    selected
                      ? "bg-[#24324f] border-slate-600 shadow-sm"
                      : "bg-[#1a243b] border-slate-800 hover:bg-[#1f2b45]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <RoleIcon role={dev.role} />
                      <span className="text-sm font-semibold text-slate-100 truncate">{dev.name}</span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">
                        {dev.model}
                      </span>
                    </div>
                    <div className="flex items-center gap-1 opacity-85 group-hover:opacity-100">
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          onToggleConnect(dev);
                        }}
                        className={`p-1 rounded hover:bg-slate-700 transition cursor-pointer ${
                          dev.connected ? "text-emerald-400" : "text-slate-400 hover:text-sky-400"
                        }`}
                        title={dev.connected ? "断开连接" : "连接设备"}
                      >
                        <Plug className="w-3.5 h-3.5" />
                      </button>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          onDelete(dev);
                        }}
                        className="p-1 rounded text-slate-500 hover:text-rose-400 hover:bg-slate-700 transition cursor-pointer"
                        title="移除设备"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                  <div className="mt-1 flex items-center justify-between text-[11px] font-mono text-slate-400">
                    <span>
                      {dev.host}:{dev.port}
                    </span>
                    <span
                      className={`text-[10px] font-sans ${
                        dev.busy_by_ai
                          ? "text-sky-400 animate-pulse"
                          : dev.connected
                          ? "text-emerald-400"
                          : "text-slate-500"
                      }`}
                    >
                      {dev.busy_by_ai ? "AI 配置中" : dev.connected ? "已连接" : "未连接"}
                    </span>
                  </div>
                  {dev.annotations.length > 0 && (
                    <div className="mt-1 flex flex-wrap gap-1">
                      {dev.annotations.slice(0, 2).map((note, idx) => (
                        <span
                          key={idx}
                          className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-950/60 text-emerald-300 border border-emerald-800/40 truncate max-w-full"
                        >
                          {note}
                        </span>
                      ))}
                    </div>
                  )}
                  {dev.last_error && !dev.connected && (
                    <p className="mt-1 text-[10px] text-rose-400 truncate" title={dev.last_error}>
                      {dev.last_error}
                    </p>
                  )}
                </div>
              );
            })}

            {nonCliDevices.length > 0 && (
              <div className="pt-2">
                <div className="px-1 mb-1.5 text-[11px] font-medium text-slate-500 flex items-center justify-between">
                  <span>拓扑终端节点（非 CLI）</span>
                  <span>{nonCliDevices.length}</span>
                </div>
                <div className="space-y-1.5">
                  {nonCliDevices.map((dev) => (
                    <div
                      key={dev.id}
                      className="rounded-md border border-slate-800/80 bg-[#151d30] px-2.5 py-1.5 opacity-75"
                    >
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-1.5">
                          <RoleIcon role={dev.role} />
                          <span className="text-xs font-medium text-slate-300">{dev.name}</span>
                        </div>
                        <span className="text-[10px] text-slate-500">{dev.model}</span>
                      </div>
                      {dev.annotations.length > 0 && (
                        <p className="mt-0.5 text-[10px] text-slate-400 truncate">
                          {dev.annotations.join(" · ")}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {/* Footer: Author, GitHub Link & Update Check */}
      <div className="px-2.5 py-2 border-t border-slate-800 bg-[#101727] shrink-0 space-y-1.5 text-[11px]">
        <div className="flex items-center justify-between gap-1.5">
          <div className="flex items-center gap-1.5 min-w-0 text-slate-400">
            <span className="font-mono text-slate-300">v{appInfo?.version || "0.5.0"}</span>
            <span className="text-slate-600">·</span>
            <span className="truncate">作者：{appInfo?.author || "阿强"}</span>
          </div>
          <a
            href={appInfo?.github_url || "https://github.com/Aqiang185/ensp-ai-copilot"}
            target="_blank"
            rel="noopener noreferrer"
            className="shrink-0 flex items-center gap-1 text-slate-400 hover:text-sky-300 transition"
            title={appInfo?.github_url || "https://github.com/Aqiang185/ensp-ai-copilot"}
          >
            <svg className="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 0.5C5.37 0.5 0 5.87 0 12.5c0 5.3 3.438 9.8 8.205 11.387.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61-.546-1.387-1.333-1.756-1.333-1.756-1.089-.745.083-.729.083-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.295 24 17.795 24 12.5 24 5.87 18.627.5 12 .5z" />
            </svg>
            <span>GitHub</span>
            <ExternalLink className="w-2.5 h-2.5" />
          </a>
        </div>

        <button
          type="button"
          onClick={onOpenAboutUpdate}
          className={`w-full py-1 px-2 rounded border text-[11px] flex items-center justify-center gap-1.5 transition cursor-pointer ${
            updateInfo?.has_update
              ? "bg-emerald-600/25 hover:bg-emerald-600/35 border-emerald-500/50 text-emerald-300 font-medium"
              : "bg-slate-800/80 hover:bg-slate-700/80 border-slate-700/80 text-slate-300"
          }`}
          title="查看项目信息并检查 GitHub 最新版本"
        >
          <ArrowUpCircle className={`w-3.5 h-3.5 ${updateInfo?.has_update ? "text-emerald-400" : "text-sky-400"}`} />
          {checkingUpdate
            ? "正在检查更新..."
            : updateInfo?.has_update
            ? `发现新版本 v${updateInfo.latest_version}`
            : "检查更新 / 关于"}
        </button>
      </div>
    </aside>
  );
};
