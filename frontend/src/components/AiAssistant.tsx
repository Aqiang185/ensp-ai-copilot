import React, { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Bot,
  Send,
  Square,
  Settings,
  Trash2,
  ImagePlus,
  CheckCircle2,
  Loader2,
  XCircle,
  FileSearch,
  ShieldAlert,
  X,
  Gauge,
  Coins,
  Layers,
  Clock,
  FileDown,
  Minimize2,
  BookOpen,
  ChevronDown,
  ArrowDown,
  Plus,
  MessageSquare,
  Copy,
  Check,
  RefreshCw,
} from "lucide-react";
import type { ApprovalRequest, ChatMessage, ChatSessionSummary, CommandProgressItem, LLMSettings, PromptTemplateItem, TokenTelemetry } from "../types";

function fmtTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 10_000) return `${(n / 1_000).toFixed(1)}K`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(2)}K`;
  return String(n);
}

interface Props {
  width: number;
  sessions: ChatSessionSummary[];
  activeSessionId: string;
  messages: ChatMessage[];
  mode: "simple" | "deep";
  running: boolean;
  compacting: boolean;
  autoApprove: boolean;
  llmSettings: LLMSettings | null;
  telemetry: TokenTelemetry | null;
  pendingApproval: ApprovalRequest | null;
  promptTemplates: PromptTemplateItem[];
  onOpenTemplateManager: () => void;
  onModeChange: (m: "simple" | "deep") => void;
  onAutoApproveChange: (val: boolean) => void;
  onSwitchProfile: (profileId: string) => void;
  onNewSession: () => void;
  onSwitchSession: (sessionId: string) => void;
  onRenameSession: (sessionId: string, title: string) => void;
  onDeleteSession: (sessionId: string) => void;
  onSend: (prompt: string, images: string[]) => void;
  onStop: () => void;
  onClear: () => void;
  onCompact: () => void;
  onInvalidateCache: () => void;
  onExportReport: () => void;
  onApprove: (planId: string, approved: boolean, editedCommands?: string[]) => void;
  onOpenSettings: () => void;
  prefillPrompt?: { id: number; text: string } | null;
}

const COLLECT_AND_ANALYZE_PROMPT =
  "请先调用工具获取当前拓扑结构和所有已连接设备的配置信息，分析现有网络架构、存在的配置缺陷与安全隐患，并给出优化建议（先仅分析，不修改配置）。";

const PROMPT_TEMPLATES: Array<{ label: string; desc: string; prompt: string }> = [
  {
    label: "按画布要求全网自动配置",
    desc: "读取 .topo 实验要求并全网落地",
    prompt:
      "请先读取当前拓扑结构与画布上的实验要求标注，规划各设备的 VLAN、接口 IP、路由与生成树方案，然后依次下发配置、保存，并用 display 和 ping -a 验证全网连通性。",
  },
  {
    label: "VLAN + 三层交换 + DHCP",
    desc: "Access/Trunk、Vlanif 网关与地址池",
    prompt:
      "请根据当前拓扑划分业务 VLAN：接入交换机配置 Access/Trunk 放行对应 VLAN；核心三层交换机创建 Vlanif 网关并配置 DHCP 地址池自动分配 IP；保存并验证 display vlan 与接口状态。",
  },
  {
    label: "静态路由 / RIP 全网互通",
    desc: "子网规划与端到端路由可达",
    prompt:
      "请为当前拓扑规划合理的互联网段，配置各路由器与三层交换机接口 IP，并使用静态路由（或 RIP v2 关闭自动汇总）实现全网互通，保存后使用 ping -a 跨网段验证。",
  },
  {
    label: "OSPF 多区域 + NAT 出公网",
    desc: "OSPF 邻居建立、默认路由与 Easy-IP",
    prompt:
      "请在内网设备配置 OSPF（骨干区域 Area 0 及规划区域，手工指定 Router-ID），在出口路由器配置默认路由及基于 ACL 的 Easy-IP NAT 转换，保存后用 display ospf peer brief 和 ping 验证。",
  },
  {
    label: "MSTP + VRRP 双核心冗余",
    desc: "多实例根桥负载均衡与网关主备",
    prompt:
      "请在汇聚/核心交换机配置 MSTP 多实例（区分根桥与备份根桥，实现不同 VLAN 路径分流），并在三层网关配置 VRRP 主备与上行链路 Track 联动，保存后验证 display stp brief 与 display vrrp brief。",
  },
  {
    label: "USG 防火墙安全策略 + NAT",
    desc: "Trust/Untrust/DMZ 区域与策略放行",
    prompt:
      "请配置华为 USG 防火墙接口 IP 并加入 Trust/Untrust/DMZ 安全区域，配置内网访问外网的安全策略与源 NAT 策略，保存并核查安全策略命中计数。",
  },
  {
    label: "全网故障深度排查（只读）",
    desc: "不改配置，定位断网/环路根因",
    prompt:
      "当前网络存在连通性故障，请仅执行只读查询（display interface brief、display vlan、display ip routing-table、display stp brief 等），不要修改配置，定位故障根因并列出具体修复命令方案。",
  },
];

function CommandProgressCard({
  commands,
  devicesDone,
}: {
  commands: CommandProgressItem[];
  devicesDone?: Record<string, boolean>;
}) {
  const [copiedDev, setCopiedDev] = useState<string | null>(null);
  if (!commands.length) return null;

  const grouped: Record<string, CommandProgressItem[]> = {};
  for (const c of commands) {
    if (!grouped[c.device]) grouped[c.device] = [];
    grouped[c.device].push(c);
  }

  const handleCopyScript = async (devName: string, items: CommandProgressItem[]) => {
    const cleanCmds = items
      .filter((i) => i.status !== "error")
      .map((i) => i.command.trim())
      .filter(Boolean);
    const script = cleanCmds.join("\n");
    if (!script) return;
    try {
      await navigator.clipboard.writeText(script);
      setCopiedDev(devName);
      setTimeout(() => setCopiedDev((cur) => (cur === devName ? null : cur)), 2000);
    } catch {
      // ignore clipboard error
    }
  };

  return (
    <div className="mt-2.5 rounded-lg bg-[#0c1322] border border-slate-700/80 p-2.5 text-xs">
      <div className="text-[11px] font-semibold text-slate-400 mb-2 flex items-center justify-between">
        <span>执行进度</span>
        <span>{commands.length} 条命令</span>
      </div>
      <div className="space-y-2.5">
        {Object.entries(grouped).map(([devName, items]) => {
          const isDone = devicesDone?.[devName];
          const hasErr = items.some((i) => i.status === "error");
          const isRunning = items.some((i) => i.status === "running");
          const okCount = items.filter((i) => i.status !== "error").length;

          return (
            <div key={devName} className="space-y-1">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 font-semibold text-slate-200 min-w-0">
                  {isRunning ? (
                    <Loader2 className="w-3.5 h-3.5 text-sky-400 animate-spin shrink-0" />
                  ) : hasErr ? (
                    <XCircle className="w-3.5 h-3.5 text-rose-400 shrink-0" />
                  ) : (
                    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                  )}
                  <span className="truncate">
                    {devName} {isRunning ? "配置中..." : isDone ? "配置完成" : ""}
                  </span>
                </div>
                {okCount > 0 && !isRunning && (
                  <button
                    type="button"
                    onClick={() => handleCopyScript(devName, items)}
                    title="一键复制该设备执行成功的纯净华为 VRP 命令脚本"
                    className="shrink-0 px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-[10px] text-slate-300 hover:text-emerald-300 flex items-center gap-1 cursor-pointer transition"
                  >
                    {copiedDev === devName ? (
                      <>
                        <Check className="w-2.5 h-2.5 text-emerald-400" />
                        <span className="text-emerald-300">已复制</span>
                      </>
                    ) : (
                      <>
                        <Copy className="w-2.5 h-2.5" />
                        <span>复制脚本</span>
                      </>
                    )}
                  </button>
                )}
              </div>
              <div className="pl-2 space-y-1 font-mono text-[11px]">
                {items.map((item, idx) => (
                  <div
                    key={idx}
                    className={`flex items-start justify-between gap-2 px-2 py-1 rounded ${
                      item.status === "error"
                        ? "bg-rose-950/50 text-rose-300 border border-rose-800/50"
                        : item.status === "running"
                        ? "bg-sky-950/50 text-sky-300"
                        : "bg-slate-900/80 text-emerald-300/90"
                    }`}
                  >
                    <span className="break-all">&gt; {item.command}</span>
                    <span className="shrink-0 text-[10px] text-slate-500">
                      {item.status === "running"
                        ? "..."
                        : item.status === "error"
                        ? "失败"
                        : item.duration_ms !== undefined
                        ? `${item.duration_ms}ms`
                        : "OK"}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export const AiAssistant: React.FC<Props> = ({
  width,
  sessions,
  activeSessionId,
  messages,
  mode,
  running,
  compacting,
  autoApprove,
  llmSettings,
  telemetry,
  pendingApproval,
  promptTemplates,
  onOpenTemplateManager,
  onModeChange,
  onAutoApproveChange,
  onSwitchProfile,
  onNewSession,
  onSwitchSession,
  onRenameSession,
  onDeleteSession,
  onSend,
  onStop,
  onClear,
  onCompact,
  onInvalidateCache,
  onExportReport,
  onApprove,
  onOpenSettings,
  prefillPrompt,
}) => {
  const [input, setInput] = useState("");
  const [images, setImages] = useState<string[]>([]);
  const [approvalDraft, setApprovalDraft] = useState("");
  const [tplMenuOpen, setTplMenuOpen] = useState(false);
  const [isAtBottom, setIsAtBottom] = useState(true);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const shouldAutoScrollRef = useRef(true);
  const imgInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (prefillPrompt?.text) {
      setInput(prefillPrompt.text);
      textareaRef.current?.focus();
    }
  }, [prefillPrompt?.id]);

  useEffect(() => {
    if (pendingApproval) {
      setApprovalDraft(pendingApproval.commands.join("\n"));
    } else {
      setApprovalDraft("");
    }
  }, [pendingApproval?.plan_id]);

  // Sticky auto-scroll: ONLY scroll to bottom if user has NOT scrolled up to read history!
  useEffect(() => {
    if (scrollRef.current && shouldAutoScrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, pendingApproval]);

  const handleChatScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distFromBottom < 48;
    shouldAutoScrollRef.current = nearBottom;
    setIsAtBottom(nearBottom);
  };

  const scrollToBottom = () => {
    const el = scrollRef.current;
    if (!el) return;
    shouldAutoScrollRef.current = true;
    setIsAtBottom(true);
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  };

  const handleSubmit = () => {
    const trimmed = input.trim();
    if (!trimmed || running) return;
    shouldAutoScrollRef.current = true;
    setIsAtBottom(true);
    onSend(trimmed, images);
    setInput("");
    setImages([]);
  };

  const handleImagePick = (files: FileList | null) => {
    if (!files) return;
    Array.from(files).forEach((file) => {
      const reader = new FileReader();
      reader.onload = () => {
        if (typeof reader.result === "string") {
          setImages((prev) => [...prev, reader.result as string]);
        }
      };
      reader.readAsDataURL(file);
    });
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    const imgFiles: File[] = [];
    for (let i = 0; i < items.length; i++) {
      if (items[i].type.startsWith("image/")) {
        const file = items[i].getAsFile();
        if (file) imgFiles.push(file);
      }
    }
    if (imgFiles.length > 0) {
      e.preventDefault();
      imgFiles.forEach((file) => {
        const reader = new FileReader();
        reader.onload = () => {
          if (typeof reader.result === "string") {
            setImages((prev) => [...prev, reader.result as string]);
          }
        };
        reader.readAsDataURL(file);
      });
    }
  };

  return (
    <aside
      style={{ width }}
      className="shrink-0 bg-[#141c2f] flex flex-col h-full overflow-hidden"
    >
      {/* Header */}
      <div className="h-12 px-3.5 border-b border-slate-800 flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2">
          <Bot className="w-4 h-4 text-emerald-400" />
          <span className="text-sm font-semibold text-slate-100">eNSP AI 助手</span>
        </div>

        <div className="flex items-center gap-1.5">
          <div className="flex rounded-md bg-slate-900 p-0.5 border border-slate-700 text-xs">
            <button
              onClick={() => onModeChange("simple")}
              className={`px-2 py-0.5 rounded transition cursor-pointer ${
                mode === "simple" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              简单模式
            </button>
            <button
              onClick={() => onModeChange("deep")}
              className={`px-2 py-0.5 rounded transition cursor-pointer ${
                mode === "deep" ? "bg-indigo-600 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              深度模式
            </button>
          </div>
          <button
            onClick={onExportReport}
            className="p-1.5 rounded border bg-slate-800 border-slate-700 text-slate-300 hover:bg-slate-700 hover:text-emerald-300 transition cursor-pointer"
            title="导出 Markdown 实验报告（含拓扑、配置、Diff 与 AI 记录）"
          >
            <FileDown className="w-3.5 h-3.5" />
          </button>
          <button
            onClick={onOpenSettings}
            className={`p-1.5 rounded border transition cursor-pointer ${
              llmSettings?.has_api_key
                ? "bg-slate-800 border-slate-700 text-slate-300 hover:bg-slate-700"
                : "bg-amber-500/20 border-amber-500/50 text-amber-300 animate-pulse"
            }`}
            title="配置大模型 API"
          >
            <Settings className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Multi-Session Chat Tab Bar */}
      <div className="px-2 py-1.5 border-b border-slate-800/90 bg-[#0f1626] flex items-center gap-1 shrink-0">
        <div className="flex-1 min-w-0 flex items-center gap-1 overflow-x-auto no-scrollbar">
          {(sessions.length > 0
            ? sessions
            : [{ id: activeSessionId || "default", title: "默认会话", message_count: messages.length, updated_at: "" }]
          ).map((s) => {
            const isActive = s.id === activeSessionId || (!activeSessionId && sessions.length <= 1);
            const isRenaming = renamingId === s.id;
            return (
              <div
                key={s.id}
                onClick={() => {
                  if (!running && !isActive && !isRenaming) onSwitchSession(s.id);
                }}
                onDoubleClick={() => {
                  if (running) return;
                  setRenamingId(s.id);
                  setRenameDraft(s.title);
                }}
                title={
                  running
                    ? "AI 回复中，请等待或停止后再切换会话"
                    : `${s.title}（双击可重命名 · ${s.message_count} 条消息）`
                }
                className={`group shrink-0 max-w-[155px] flex items-center gap-1 px-2 py-1 rounded-md border text-[11px] transition ${
                  isActive
                    ? "bg-[#1b2a47] border-blue-500/60 text-slate-100 shadow-xs"
                    : "bg-slate-900/70 border-slate-800 text-slate-400 hover:text-slate-200 hover:bg-slate-800/80"
                } ${running && !isActive ? "opacity-50 cursor-not-allowed" : "cursor-pointer"}`}
              >
                <MessageSquare
                  className={`w-3 h-3 shrink-0 ${isActive ? "text-sky-400" : "text-slate-500"}`}
                />
                {isRenaming ? (
                  <input
                    autoFocus
                    value={renameDraft}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => setRenameDraft(e.target.value)}
                    onBlur={() => {
                      const clean = renameDraft.trim();
                      if (clean && clean !== s.title) onRenameSession(s.id, clean);
                      setRenamingId(null);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        const clean = renameDraft.trim();
                        if (clean && clean !== s.title) onRenameSession(s.id, clean);
                        setRenamingId(null);
                      } else if (e.key === "Escape") {
                        setRenamingId(null);
                      }
                    }}
                    className="w-24 bg-slate-950 border border-blue-500 rounded px-1 py-0 text-[11px] text-slate-100 focus:outline-none"
                  />
                ) : (
                  <span className="truncate">{s.title}</span>
                )}
                {!isRenaming && s.message_count > 0 && (
                  <span className="text-[9.5px] font-mono px-1 rounded bg-slate-800/90 text-slate-400 shrink-0">
                    {s.message_count}
                  </span>
                )}
                {!isRenaming && (
                  <button
                    type="button"
                    disabled={running}
                    onClick={(e) => {
                      e.stopPropagation();
                      if (!running) onDeleteSession(s.id);
                    }}
                    title={sessions.length <= 1 ? "清空并重置当前会话" : "关闭并删除此会话"}
                    className={`p-0.5 rounded hover:bg-slate-700/80 hover:text-rose-400 transition shrink-0 disabled:opacity-30 ${
                      isActive ? "text-slate-400" : "text-slate-600 opacity-0 group-hover:opacity-100"
                    }`}
                  >
                    <X className="w-2.5 h-2.5" />
                  </button>
                )}
              </div>
            );
          })}
        </div>

        <button
          type="button"
          disabled={running}
          onClick={onNewSession}
          title={running ? "AI 回复中，请等待或停止后再新建会话" : "新建独立 AI 会话窗口"}
          className="shrink-0 px-2 py-1 rounded-md bg-slate-800 hover:bg-slate-700 border border-slate-700 text-sky-300 text-[11px] flex items-center gap-0.5 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed transition"
        >
          <Plus className="w-3 h-3" />
          <span>新建</span>
        </button>
      </div>

      {/* Quick Prompt Chips & Live Token Telemetry HUD */}
      <div className="px-3 py-2 border-b border-slate-800/80 bg-[#111829] space-y-2 shrink-0">
        <div className="flex items-center justify-between gap-1.5 flex-wrap">
          <div className="flex items-center gap-1.5">
            <button
              disabled={running}
              onClick={() => {
                setInput(COLLECT_AND_ANALYZE_PROMPT);
                textareaRef.current?.focus();
              }}
              className="px-2 py-1 text-[11px] rounded bg-slate-800 hover:bg-slate-700 text-sky-300 border border-slate-700 flex items-center gap-1 cursor-pointer disabled:opacity-50 transition shrink-0"
              title="将采集并分析配置的提示词填入下方输入框（不会自动发送）"
            >
              <FileSearch className="w-3 h-3" />
              采集分析
            </button>

            {/* Prompt Template Dropdown */}
            <div className="relative">
              <button
                disabled={running}
                onClick={() => setTplMenuOpen((v) => !v)}
                className="px-2 py-1 text-[11px] rounded bg-slate-800 hover:bg-slate-700 text-emerald-300 border border-slate-700 flex items-center gap-1 cursor-pointer disabled:opacity-50 transition shrink-0"
                title="选择常用华为 eNSP 实验提示词模板（仅填入输入框不自动发送）"
              >
                <BookOpen className="w-3 h-3" />
                实验模板
                <ChevronDown className="w-3 h-3" />
              </button>
              {tplMenuOpen && (
                <>
                  <div className="fixed inset-0 z-30" onClick={() => setTplMenuOpen(false)} />
                  <div className="absolute left-0 top-full mt-1 z-40 w-72 rounded-lg bg-[#162036] border border-slate-700 shadow-2xl overflow-hidden">
                    <div className="max-h-72 overflow-y-auto py-1">
                      {(promptTemplates.length > 0
                        ? promptTemplates
                        : PROMPT_TEMPLATES.map((t, i) => ({ ...t, id: `fb-${i}`, builtin: true }))
                      ).map((tpl) => (
                        <button
                          key={tpl.id}
                          onClick={() => {
                            setInput(tpl.prompt);
                            setTplMenuOpen(false);
                            textareaRef.current?.focus();
                          }}
                          className="w-full text-left px-3 py-1.5 hover:bg-slate-800 transition cursor-pointer"
                        >
                          <div className="flex items-center justify-between gap-1.5">
                            <span className="text-[11.5px] font-medium text-slate-100 truncate">{tpl.label}</span>
                            {!tpl.builtin && (
                              <span className="shrink-0 text-[9.5px] px-1.5 py-0.5 rounded bg-purple-600/25 border border-purple-500/40 text-purple-300">
                                自定义
                              </span>
                            )}
                          </div>
                          {tpl.desc && <div className="text-[10px] text-slate-400 truncate">{tpl.desc}</div>}
                        </button>
                      ))}
                    </div>
                    <div className="border-t border-slate-800 p-1.5 bg-[#101727]">
                      <button
                        type="button"
                        onClick={() => {
                          setTplMenuOpen(false);
                          onOpenTemplateManager();
                        }}
                        className="w-full py-1 px-2 rounded bg-slate-800 hover:bg-slate-700 text-sky-300 text-[11px] flex items-center justify-center gap-1 cursor-pointer transition"
                      >
                        <Plus className="w-3 h-3" />
                        管理 / 新增自定义模板
                      </button>
                    </div>
                  </div>
                </>
              )}
            </div>

            <button
              type="button"
              disabled={running}
              onClick={onInvalidateCache}
              className="px-2 py-1 text-[11px] rounded bg-slate-800 hover:bg-slate-700 text-amber-300 border border-slate-700 flex items-center gap-1 cursor-pointer disabled:opacity-50 transition shrink-0"
              title="清空设备配置缓存，下次对话将重新从 eNSP 抓取最新配置"
            >
              <RefreshCw className="w-3 h-3" />
              刷新缓存
            </button>
          </div>
          {llmSettings?.profiles && llmSettings.profiles.length > 1 ? (
            <select
              value={llmSettings.active_profile_id}
              disabled={running}
              onChange={(e) => onSwitchProfile(e.target.value)}
              className="max-w-[165px] text-[10.5px] font-mono text-slate-200 bg-slate-900 border border-slate-700 rounded px-1.5 py-0.5 focus:outline-none focus:border-blue-500 cursor-pointer"
              title="快速切换已保存的模型配置方案"
            >
              {llmSettings.profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          ) : (
            llmSettings?.model && (
              <span
                className="text-[10px] font-mono text-slate-400 truncate px-1.5 py-0.5 rounded bg-slate-900/90 border border-slate-800"
                title={`当前模型: ${llmSettings.model}`}
              >
                {llmSettings.model}
              </span>
            )
          )}
        </div>

        {/* Token Telemetry Strip */}
        {(() => {
          const ctxTokens = telemetry?.context_tokens ?? 0;
          const ctxLimit = llmSettings?.context_limit ?? telemetry?.context_limit ?? 128000;
          const ctxPct = Math.min(100, (ctxTokens / Math.max(1, ctxLimit)) * 100);
          const barColor =
            ctxPct >= 85 ? "bg-rose-500" : ctxPct >= 60 ? "bg-amber-400" : "bg-emerald-400";

          return (
            <div className="rounded-lg bg-[#0c1322] border border-slate-800 px-2.5 py-1.5 text-[11px] space-y-1.5">
              <div className="grid grid-cols-3 gap-1.5 font-mono">
                <div
                  className="flex flex-col"
                  title={
                    telemetry
                      ? `累计已用: ${telemetry.session_total_tokens} tokens（输入 ${telemetry.session_prompt_tokens} / 输出 ${telemetry.session_completion_tokens}）${telemetry.estimated ? " · 估算值" : " · 接口实测"}`
                      : "当前会话累计消耗 Token"
                  }
                >
                  <span className="text-[10px] font-sans text-slate-500 flex items-center gap-1">
                    <Coins className="w-2.5 h-2.5 text-amber-400" />
                    已用 Token
                  </span>
                  <span className="text-slate-100 font-semibold">
                    {fmtTokens(telemetry?.session_total_tokens ?? 0)}
                    {telemetry && (
                      <span className="text-[9.5px] font-normal text-slate-500 ml-1">
                        {telemetry.estimated ? "≈" : ""}
                      </span>
                    )}
                  </span>
                </div>

                <div
                  className="flex flex-col"
                  title="当前/最近一轮大模型输出速度（tokens / 秒）"
                >
                  <span className="text-[10px] font-sans text-slate-500 flex items-center gap-1">
                    <Gauge className="w-2.5 h-2.5 text-sky-400" />
                    生成速度
                  </span>
                  <span className={`font-semibold ${running ? "text-sky-300" : "text-emerald-300"}`}>
                    {telemetry ? `${telemetry.speed_tps.toFixed(1)} t/s` : "--"}
                  </span>
                </div>

                <div
                  className="flex flex-col"
                  title={
                    telemetry
                      ? `首字延迟 TTFT: ${telemetry.ttft_ms != null ? `${(telemetry.ttft_ms / 1000).toFixed(2)}s` : "--"} · 本次总耗时: ${telemetry.elapsed_s.toFixed(1)}s`
                      : "首字延迟与总耗时"
                  }
                >
                  <span className="text-[10px] font-sans text-slate-500 flex items-center gap-1">
                    <Clock className="w-2.5 h-2.5 text-purple-400" />
                    首字 / 耗时
                  </span>
                  <span className="text-slate-200 font-semibold truncate">
                    {telemetry
                      ? `${telemetry.ttft_ms != null ? `${(telemetry.ttft_ms / 1000).toFixed(1)}s` : "--"} / ${telemetry.elapsed_s.toFixed(1)}s`
                      : "--"}
                  </span>
                </div>
              </div>

              {/* Context Window Bar + In/Out Breakdown */}
              <div className="space-y-1">
                <div className="flex items-center justify-between text-[10px] text-slate-400 font-mono">
                  <span className="font-sans flex items-center gap-1">
                    <Layers className="w-2.5 h-2.5 text-emerald-400" />
                    上下文
                    <span className="font-mono text-slate-200 ml-0.5">
                      {fmtTokens(ctxTokens)} / {fmtTokens(ctxLimit)}
                    </span>
                    <span className="text-slate-500">({ctxPct.toFixed(1)}%)</span>
                  </span>
                  <div className="flex items-center gap-1.5">
                    <span className="text-slate-500">
                      ↑{fmtTokens(telemetry?.session_prompt_tokens ?? 0)} ↓
                      {fmtTokens(telemetry?.session_completion_tokens ?? 0)}
                    </span>
                    <button
                      onClick={onCompact}
                      disabled={running || compacting || messages.length === 0}
                      className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-sky-300 border border-slate-700 font-sans text-[10px] flex items-center gap-0.5 cursor-pointer disabled:opacity-40 transition"
                      title="压缩历史对话上下文为精简状态摘要，释放 Token 窗口"
                    >
                      <Minimize2 className="w-2.5 h-2.5" />
                      {compacting ? "压缩中" : "压缩"}
                    </button>
                  </div>
                </div>
                <div className="h-1 w-full rounded-full bg-slate-800 overflow-hidden">
                  <div
                    style={{ width: `${Math.max(ctxTokens > 0 ? 2 : 0, ctxPct)}%` }}
                    className={`h-full rounded-full transition-all duration-300 ${barColor}`}
                  />
                </div>
              </div>
            </div>
          );
        })()}
      </div>

      {/* Chat Stream (sticky auto-scroll so user can freely scroll history while AI thinks) */}
      <div className="relative flex-1 min-h-0 flex flex-col">
        <div
          ref={scrollRef}
          onScroll={handleChatScroll}
          className="flex-1 overflow-y-auto p-3.5 space-y-3"
        >
        {messages.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-center px-6 text-slate-400">
            <div className="w-12 h-12 rounded-2xl bg-emerald-500/10 border border-emerald-500/30 flex items-center justify-center mb-3">
              <Bot className="w-6 h-6 text-emerald-400" />
            </div>
            <h3 className="text-base font-semibold text-slate-200 mb-1">eNSP AI 助手</h3>
            <p className="text-xs text-slate-400 leading-relaxed mb-3">
              华为 eNSP 网络自动化配置智能助手。支持解析 `.topo` 拓扑、采集设备现网配置、自动下发与闭环验证。
            </p>
            {!llmSettings?.has_api_key && (
              <button
                onClick={onOpenSettings}
                className="px-3 py-1.5 text-xs rounded-md bg-amber-500/20 text-amber-300 border border-amber-500/40 hover:bg-amber-500/30 cursor-pointer transition"
              >
                先配置大模型 API Key →
              </button>
            )}
          </div>
        ) : (
          messages.map((m) => (
            <div
              key={m.id}
              className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}
            >
              <div
                className={`max-w-[94%] rounded-xl px-3.5 py-2.5 text-[13px] ${
                  m.role === "user"
                    ? "bg-blue-600 text-white"
                    : m.role === "system"
                    ? "bg-rose-950/60 border border-rose-800/60 text-rose-200 text-xs"
                    : "bg-[#1b2640] border border-slate-700/70 text-slate-200 w-full"
                }`}
              >
                {m.images && m.images.length > 0 && (
                  <div className="flex gap-1.5 mb-2 flex-wrap">
                    {m.images.map((src, idx) => (
                      <img
                        key={idx}
                        src={src}
                        alt="topology"
                        className="h-20 rounded border border-white/20 object-cover"
                      />
                    ))}
                  </div>
                )}

                {m.statusText && !m.content && (
                  <div className="flex items-center gap-2 text-xs text-sky-300">
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    <span>{m.statusText}</span>
                  </div>
                )}

                {m.content && (
                  <div className="ai-markdown break-words">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
                  </div>
                )}

                {m.commands && m.commands.length > 0 && (
                  <CommandProgressCard commands={m.commands} devicesDone={m.devicesDone} />
                )}

                {m.statusText && m.content && running && (
                  <div className="mt-2 pt-2 border-t border-slate-700/60 flex items-center gap-1.5 text-[11px] text-sky-300">
                    <Loader2 className="w-3 h-3 animate-spin" />
                    <span>{m.statusText}</span>
                  </div>
                )}
              </div>
            </div>
          ))
        )}

        {/* Editable Approval Prompt Card */}
        {pendingApproval && (
          <div className="rounded-xl border border-amber-500/50 bg-amber-950/30 p-3 text-xs space-y-2">
            <div className="flex items-center justify-between gap-1.5 font-semibold text-amber-300">
              <div className="flex items-center gap-1.5">
                <ShieldAlert className="w-4 h-4" />
                <span>
                  {pendingApproval.dangerous ? "高危命令审批" : "配置下发确认"} — {pendingApproval.device}
                </span>
              </div>
              <span className="text-[10px] font-normal text-amber-200/70">可直接编辑命令</span>
            </div>
            <p className="text-slate-300">{pendingApproval.reason}</p>
            <textarea
              value={approvalDraft}
              onChange={(e) => setApprovalDraft(e.target.value)}
              rows={Math.min(12, Math.max(3, approvalDraft.split("\n").length + 1))}
              spellCheck={false}
              className="w-full bg-[#090d16] p-2 rounded border border-slate-700 focus:border-amber-400 focus:outline-none text-[11px] font-mono text-amber-200 leading-relaxed resize-y"
            />
            <div className="flex items-center gap-2 pt-1">
              <button
                onClick={() => {
                  const edited = approvalDraft
                    .split(/\r?\n/)
                    .map((l) => l.trim())
                    .filter(Boolean);
                  onApprove(pendingApproval.plan_id, true, edited);
                }}
                className="flex-1 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-medium cursor-pointer transition"
              >
                批准并下发
              </button>
              <button
                onClick={() => onApprove(pendingApproval.plan_id, false)}
                className="flex-1 py-1.5 rounded bg-slate-700 hover:bg-slate-600 text-slate-200 font-medium cursor-pointer transition"
              >
                拒绝
              </button>
            </div>
          </div>
        )}
        </div>

        {/* Floating Scroll-to-Bottom Button when user scrolled up */}
        {!isAtBottom && messages.length > 0 && (
          <button
            onClick={scrollToBottom}
            className="absolute bottom-3 right-4 z-20 px-2.5 py-1 rounded-full bg-slate-800/95 hover:bg-blue-600 text-slate-200 hover:text-white border border-slate-600 shadow-lg text-[11px] flex items-center gap-1 cursor-pointer transition"
          >
            <ArrowDown className="w-3 h-3" />
            回到底部
          </button>
        )}
      </div>

      {/* Input Composer */}
      <div className="p-3 border-t border-slate-800 bg-[#111829] shrink-0">
        {images.length > 0 && (
          <div className="flex gap-2 mb-2 flex-wrap">
            {images.map((src, i) => (
              <div key={i} className="relative">
                <img src={src} alt="upload" className="h-12 w-16 object-cover rounded border border-slate-600" />
                <button
                  onClick={() => setImages((prev) => prev.filter((_, idx) => idx !== i))}
                  className="absolute -top-1.5 -right-1.5 w-4 h-4 rounded-full bg-rose-600 text-white flex items-center justify-center cursor-pointer"
                >
                  <X className="w-2.5 h-2.5" />
                </button>
              </div>
            ))}
          </div>
        )}

        <textarea
          ref={textareaRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onPaste={handlePaste}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              handleSubmit();
            }
          }}
          placeholder="描述网络配置或排障需求（支持 Ctrl+V 直接粘贴截图，Enter 发送）..."
          rows={3}
          className="w-full resize-none rounded-lg bg-[#1a243b] border border-slate-700 focus:border-blue-500 focus:outline-none px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500"
        />

        <div className="mt-2 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <input
              ref={imgInputRef}
              type="file"
              accept="image/*"
              multiple
              className="hidden"
              onChange={(e) => {
                handleImagePick(e.target.files);
                e.target.value = "";
              }}
            />
            <button
              onClick={() => imgInputRef.current?.click()}
              className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-slate-200 transition cursor-pointer"
              title="上传拓扑截图（多模态模型）"
            >
              <ImagePlus className="w-4 h-4" />
            </button>
            <button
              onClick={onClear}
              disabled={running}
              className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-rose-400 transition cursor-pointer disabled:opacity-40"
              title="清空对话"
            >
              <Trash2 className="w-4 h-4" />
            </button>
            <label className="flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={!autoApprove}
                onChange={(e) => onAutoApproveChange(!e.target.checked)}
                className="accent-blue-500 rounded"
              />
              下发前需确认
            </label>
          </div>

          {running ? (
            <button
              onClick={onStop}
              className="px-3.5 py-1.5 rounded-md bg-rose-600 hover:bg-rose-500 text-white text-xs font-medium flex items-center gap-1.5 cursor-pointer transition"
            >
              <Square className="w-3.5 h-3.5 fill-current" />
              停止
            </button>
          ) : (
            <button
              onClick={handleSubmit}
              disabled={!input.trim()}
              className="px-3.5 py-1.5 rounded-md bg-blue-600 hover:bg-blue-500 disabled:bg-slate-700 disabled:text-slate-500 text-white text-xs font-medium flex items-center gap-1.5 cursor-pointer transition"
            >
              <Send className="w-3.5 h-3.5" />
              发送
            </button>
          )}
        </div>
      </div>
    </aside>
  );
};
