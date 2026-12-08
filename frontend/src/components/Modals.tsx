import React, { useEffect, useState } from "react";
import { X, Save, Plus, GitCompare, Trash2, RotateCcw, Radar, Check, Loader2, ClipboardCheck, AlertTriangle, CheckCircle2, XCircle, Wrench, RefreshCw, Search, ChevronDown, ExternalLink, Download, ArrowUpCircle, Sparkles, KeyRound, BookOpen, Pencil } from "lucide-react";
import type { AppInfo, DeviceInfo, DeviceRole, LLMSettings, NetworkAuditReport, PortScanResult, PromptTemplateItem, RemoteModelInfo, SnapshotMeta, UpdateCheckResult } from "../types";
import { api } from "../api";

/* ---------- Multi-Profile LLM Settings Modal ---------- */
const PRESETS = [
  { label: "DeepSeek", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat", context_limit: 128000 },
  { label: "OpenAI", base_url: "https://api.openai.com/v1", model: "gpt-4o", context_limit: 128000 },
  { label: "通义千问 (DashScope)", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-plus", context_limit: 128000 },
  { label: "Ollama 本地", base_url: "http://127.0.0.1:11434/v1", model: "qwen2.5:14b", context_limit: 32768 },
];

const CTX_PRESETS = [
  { label: "32K", value: 32768 },
  { label: "64K", value: 64000 },
  { label: "128K", value: 128000 },
  { label: "200K", value: 200000 },
  { label: "1M", value: 1000000 },
];

function fmtCtxLimit(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n % 1_000_000 === 0 ? 0 : 1)}M`;
  if (n >= 1_000) return `${Math.round(n / 1_000)}K`;
  return String(n);
}

export const SettingsModal: React.FC<{
  open: boolean;
  settings: LLMSettings | null;
  appInfo?: AppInfo | null;
  onClose: () => void;
  onSaved: (s: LLMSettings) => void;
}> = ({ open, settings, appInfo, onClose, onSaved }) => {
  const [editingId, setEditingId] = useState<string | undefined>(undefined);
  const [profileName, setProfileName] = useState("默认模型");
  const [baseUrl, setBaseUrl] = useState("https://api.deepseek.com/v1");
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("deepseek-chat");
  const [temperature, setTemperature] = useState(0.2);
  const [maxTurns, setMaxTurns] = useState(12);
  const [contextLimit, setContextLimit] = useState(128000);
  const [systemPrompt, setSystemPrompt] = useState("");
  const [saving, setSaving] = useState(false);

  const [remoteModels, setRemoteModels] = useState<RemoteModelInfo[]>([]);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [modelListOpen, setModelListOpen] = useState(false);
  const [modelSearch, setModelSearch] = useState("");

  const resetModelFetchState = () => {
    setRemoteModels([]);
    setFetchError(null);
    setModelListOpen(false);
    setModelSearch("");
  };

  const loadProfileIntoForm = (profId?: string) => {
    if (!settings) return;
    const p = settings.profiles.find((x) => x.id === (profId || settings.active_profile_id)) || settings.profiles[0];
    if (p) {
      setEditingId(p.id);
      setProfileName(p.name);
      setBaseUrl(p.base_url);
      setModel(p.model);
      setTemperature(p.temperature);
      setMaxTurns(p.max_agent_turns);
      setContextLimit(p.context_limit || 128000);
      setApiKey("");
      resetModelFetchState();
    }
  };

  useEffect(() => {
    if (open && settings) {
      loadProfileIntoForm(settings.active_profile_id);
      setSystemPrompt(
        settings.system_prompt && settings.system_prompt.trim()
          ? settings.system_prompt
          : settings.default_system_prompt || ""
      );
    }
  }, [settings, open]);

  if (!open) return null;

  const currentProfile = settings?.profiles.find((p) => p.id === editingId);

  const handleSave = async () => {
    setSaving(true);
    try {
      const safeCtx = Math.max(4096, Math.round(Number(contextLimit) || 128000));
      const defaultPrompt = (settings?.default_system_prompt || "").trim();
      const trimmedPrompt = systemPrompt.trim();
      const promptToSave = !trimmedPrompt || trimmedPrompt === defaultPrompt ? "" : systemPrompt;
      const updated = await api.upsertProfile({
        id: editingId,
        name: profileName.trim() || model.trim(),
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        model: model.trim(),
        temperature,
        max_agent_turns: maxTurns,
        context_limit: safeCtx,
        system_prompt: promptToSave,
      });
      onSaved(updated);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  const handleFetchModels = async () => {
    if (!baseUrl.trim()) {
      setFetchError("请先填写 API Base URL");
      return;
    }
    setFetchingModels(true);
    setFetchError(null);
    try {
      const res = await api.fetchModels({
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        profile_id: editingId,
      });
      setRemoteModels(res.models || []);
      setModelSearch("");
      setModelListOpen(true);
      if (!res.models || res.models.length === 0) {
        setFetchError("接口返回成功，但模型列表为空");
      }
    } catch (e) {
      setFetchError((e as Error).message || "获取模型列表失败");
      setModelListOpen(false);
    } finally {
      setFetchingModels(false);
    }
  };

  const handleSelectRemoteModel = (m: RemoteModelInfo) => {
    setModel(m.id);
    if (m.context_limit && m.context_limit >= 4096) {
      setContextLimit(m.context_limit);
    }
    setModelListOpen(false);
  };

  const handleNewProfile = () => {
    setEditingId(undefined);
    setProfileName("新模型方案");
    setBaseUrl("https://api.deepseek.com/v1");
    setModel("deepseek-chat");
    setApiKey("");
    setTemperature(0.2);
    setMaxTurns(16);
    setContextLimit(128000);
    resetModelFetchState();
  };

  const handleDeleteProfile = async (id: string) => {
    const updated = await api.deleteProfile(id);
    onSaved(updated);
  };

  const filteredModels = modelSearch.trim()
    ? remoteModels.filter((m) =>
        m.id.toLowerCase().includes(modelSearch.trim().toLowerCase()) ||
        (m.owned_by || "").toLowerCase().includes(modelSearch.trim().toLowerCase())
      )
    : remoteModels;

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-xl max-h-[90vh] flex flex-col rounded-xl bg-[#162036] border border-slate-700 shadow-2xl overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-700 flex items-center justify-between shrink-0">
          <h3 className="text-sm font-semibold text-slate-100">多模型 API 配置管理（OpenAI 兼容）</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3 text-xs overflow-y-auto flex-1">
          {/* Saved profiles strip */}
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <span className="text-slate-400">已保存方案（点击切换编辑）</span>
              <button
                onClick={handleNewProfile}
                className="text-sky-400 hover:text-sky-300 flex items-center gap-0.5 cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" />
                新增方案
              </button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {(settings?.profiles || []).map((p) => {
                const isSelected = editingId === p.id;
                const isActive = settings?.active_profile_id === p.id;
                return (
                  <div
                    key={p.id}
                    className={`flex items-center gap-1 rounded-md border px-2 py-1 cursor-pointer transition ${
                      isSelected
                        ? "bg-blue-600/25 border-blue-500 text-blue-200"
                        : "bg-slate-900 border-slate-700 text-slate-300 hover:bg-slate-800"
                    }`}
                    onClick={() => loadProfileIntoForm(p.id)}
                  >
                    {isActive && <Check className="w-3 h-3 text-emerald-400" />}
                    <span>{p.name}</span>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteProfile(p.id);
                      }}
                      className="ml-1 text-slate-500 hover:text-rose-400 cursor-pointer"
                      title={
                        (settings?.profiles.length || 0) <= 1
                          ? "删除并重置为空白默认方案"
                          : "删除此方案"
                      }
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  </div>
                );
              })}
              {!editingId && (
                <span className="px-2 py-1 rounded-md border border-dashed border-sky-500/60 text-sky-300 bg-sky-950/30">
                  * 新建中
                </span>
              )}
            </div>
          </div>

          {/* Quick presets */}
          <div>
            <span className="text-slate-400 block mb-1.5">快速预设</span>
            <div className="flex flex-wrap gap-1.5">
              {PRESETS.map((p) => (
                <button
                  key={p.label}
                  onClick={() => {
                    setBaseUrl(p.base_url);
                    setModel(p.model);
                    setContextLimit(p.context_limit);
                    if (!editingId) setProfileName(p.label);
                    resetModelFetchState();
                  }}
                  className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-sky-300 border border-slate-700 cursor-pointer"
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="text-slate-300 block mb-1">API Base URL</label>
            <input
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              className="w-full rounded-md bg-slate-900 border border-slate-700 px-3 py-1.5 text-slate-100 focus:border-blue-500 focus:outline-none"
            />
          </div>

          <div>
            <div className="flex items-center justify-between mb-1 gap-2">
              <label className="text-slate-300">
                API Key{" "}
                {currentProfile?.has_api_key && (
                  <span className="text-emerald-400 font-mono">
                    （已配置: {currentProfile.api_key_masked}，留空保持不变）
                  </span>
                )}
              </label>
              {appInfo?.api_invite_url && (
                <a
                  href={appInfo.api_invite_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="shrink-0 text-[11px] text-amber-300 hover:text-amber-200 flex items-center gap-0.5 transition"
                  title="前往注册获取 API Key"
                >
                  <span>{appInfo.api_invite_button || "获取 API Key"}</span>
                  <ExternalLink className="w-2.5 h-2.5" />
                </a>
              )}
            </div>
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={currentProfile?.has_api_key ? "留空则保留原 Key" : "sk-..."}
              className="w-full rounded-md bg-slate-900 border border-slate-700 px-3 py-1.5 text-slate-100 focus:border-blue-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-5 gap-3">
            <div className="col-span-2">
              <label className="text-slate-300 block mb-1">方案名称</label>
              <input
                value={profileName}
                onChange={(e) => setProfileName(e.target.value)}
                placeholder="如 DeepSeek 快速"
                className="w-full rounded-md bg-slate-900 border border-slate-700 px-3 py-1.5 text-slate-100 focus:border-blue-500 focus:outline-none"
              />
            </div>
            <div className="col-span-3">
              <div className="flex items-center justify-between mb-1">
                <label className="text-slate-300">模型名称</label>
                {remoteModels.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setModelListOpen((v) => !v)}
                    className="text-[11px] text-emerald-400 hover:text-emerald-300 flex items-center gap-0.5 cursor-pointer"
                  >
                    已获取 {remoteModels.length} 个
                    <ChevronDown className={`w-3 h-3 transition-transform ${modelListOpen ? "rotate-180" : ""}`} />
                  </button>
                )}
              </div>
              <div className="flex gap-1.5">
                <input
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  placeholder="手动输入或点击右侧获取"
                  className="flex-1 min-w-0 rounded-md bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100 font-mono text-[11.5px] focus:border-blue-500 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={handleFetchModels}
                  disabled={fetchingModels || !baseUrl.trim()}
                  title="请求 API Base URL 下的 /models 接口一键拉取可用模型"
                  className="shrink-0 px-2.5 py-1.5 rounded-md bg-sky-600/20 hover:bg-sky-600/35 border border-sky-500/40 text-sky-300 flex items-center gap-1 cursor-pointer disabled:opacity-50 transition"
                >
                  {fetchingModels ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="w-3.5 h-3.5" />
                  )}
                  <span>{fetchingModels ? "获取中" : "获取模型"}</span>
                </button>
              </div>
            </div>
          </div>

          {/* Fetch Error Banner */}
          {fetchError && (
            <div className="rounded-md bg-rose-950/50 border border-rose-500/40 px-2.5 py-1.5 text-[11px] text-rose-300 flex items-start gap-1.5">
              <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
              <span className="break-all">{fetchError}</span>
            </div>
          )}

          {/* Fetched Models Picker Panel */}
          {modelListOpen && remoteModels.length > 0 && (
            <div className="rounded-lg bg-[#0d1526] border border-slate-700 overflow-hidden">
              <div className="px-2.5 py-1.5 border-b border-slate-800 flex items-center gap-2">
                <Search className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                <input
                  value={modelSearch}
                  onChange={(e) => setModelSearch(e.target.value)}
                  placeholder={`筛选模型（共 ${remoteModels.length} 个，点击自动填充名称与上下文）...`}
                  className="flex-1 bg-transparent text-slate-200 text-[11.5px] focus:outline-none placeholder:text-slate-500"
                />
                <button
                  type="button"
                  onClick={() => setModelListOpen(false)}
                  className="text-slate-500 hover:text-slate-300 cursor-pointer"
                  title="收起列表"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
              <div className="max-h-44 overflow-y-auto divide-y divide-slate-800/70">
                {filteredModels.length === 0 ? (
                  <div className="px-3 py-3 text-center text-slate-500 text-[11px]">无匹配模型</div>
                ) : (
                  filteredModels.map((m) => {
                    const selected = m.id === model;
                    return (
                      <button
                        key={m.id}
                        type="button"
                        onClick={() => handleSelectRemoteModel(m)}
                        className={`w-full px-2.5 py-1.5 text-left flex items-center justify-between gap-2 transition cursor-pointer ${
                          selected ? "bg-blue-600/25 text-blue-200" : "hover:bg-slate-800/80 text-slate-200"
                        }`}
                      >
                        <div className="min-w-0 flex items-center gap-1.5">
                          {selected && <Check className="w-3 h-3 text-emerald-400 shrink-0" />}
                          <span className="font-mono text-[11.5px] truncate">{m.id}</span>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          {m.owned_by && (
                            <span className="text-[10px] text-slate-500 max-w-[90px] truncate">
                              {m.owned_by}
                            </span>
                          )}
                          <span
                            className="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] font-mono text-emerald-300"
                            title={`识别/推断上下文窗口: ${m.context_limit.toLocaleString()} tokens`}
                          >
                            {fmtCtxLimit(m.context_limit)}
                          </span>
                        </div>
                      </button>
                    );
                  })
                )}
              </div>
            </div>
          )}

          {/* Context Limit */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="text-slate-300">
                上下文限制 (Tokens){" "}
                <span className="text-emerald-400 font-mono">({fmtCtxLimit(contextLimit)})</span>
              </label>
              <div className="flex items-center gap-1">
                {CTX_PRESETS.map((c) => (
                  <button
                    key={c.label}
                    type="button"
                    onClick={() => setContextLimit(c.value)}
                    className={`px-1.5 py-0.5 rounded text-[10.5px] font-mono border cursor-pointer transition ${
                      contextLimit === c.value
                        ? "bg-emerald-600/25 border-emerald-500/60 text-emerald-300"
                        : "bg-slate-800/90 border-slate-700 text-slate-400 hover:text-slate-200 hover:bg-slate-700"
                    }`}
                  >
                    {c.label}
                  </button>
                ))}
              </div>
            </div>
            <input
              type="number"
              min={4096}
              max={4000000}
              step={1024}
              value={contextLimit}
              onChange={(e) => setContextLimit(Number(e.target.value))}
              className="w-full rounded-md bg-slate-900 border border-slate-700 px-3 py-1.5 text-slate-100 font-mono focus:border-blue-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-2 gap-3 items-center">
            <div>
              <label className="text-slate-300 block mb-1">Temperature ({temperature})</label>
              <input
                type="range"
                min={0}
                max={1}
                step={0.1}
                value={temperature}
                onChange={(e) => setTemperature(Number(e.target.value))}
                className="w-full accent-blue-500"
              />
            </div>
            <div>
              <label className="text-slate-300 block mb-1">最大 Agent 轮次（深度模式）</label>
              <input
                type="number"
                min={2}
                max={30}
                value={maxTurns}
                onChange={(e) => setMaxTurns(Number(e.target.value))}
                className="w-full rounded-md bg-slate-900 border border-slate-700 px-3 py-1.5 text-slate-100 focus:border-blue-500 focus:outline-none"
              />
            </div>
          </div>

          {/* Custom System Prompt Editor */}
          {(() => {
            const defaultPrompt = settings?.default_system_prompt || "";
            const isCustom = Boolean(defaultPrompt && systemPrompt.trim() !== defaultPrompt.trim());
            return (
              <div className="pt-1 border-t border-slate-800/90">
                <div className="flex items-center justify-between mb-1.5">
                  <div className="flex items-center gap-1.5">
                    <label className="text-slate-300 font-medium">系统提示词 (System Prompt)</label>
                    <span
                      className={`px-1.5 py-0.5 rounded text-[10px] border ${
                        isCustom
                          ? "bg-amber-500/15 border-amber-500/40 text-amber-300"
                          : "bg-slate-800 border-slate-700 text-slate-400"
                      }`}
                    >
                      {isCustom ? "已自定义" : "默认"}
                    </span>
                  </div>
                  <button
                    type="button"
                    disabled={!isCustom}
                    onClick={() => setSystemPrompt(defaultPrompt)}
                    title="一键恢复内置默认的华为 VRP 工程规范提示词"
                    className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-sky-300 flex items-center gap-1 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed transition text-[11px]"
                  >
                    <RotateCcw className="w-3 h-3" />
                    一键恢复默认
                  </button>
                </div>
                <textarea
                  rows={6}
                  value={systemPrompt}
                  onChange={(e) => setSystemPrompt(e.target.value)}
                  placeholder="留空则使用内置默认的华为 VRP 自动化配置专家提示词..."
                  className="w-full rounded-md bg-slate-900 border border-slate-700 px-2.5 py-2 text-[11.5px] leading-relaxed text-slate-100 font-sans resize-y focus:border-blue-500 focus:outline-none"
                />
                <p className="mt-1 text-[10.5px] text-slate-500">
                  全局生效（切换模型方案时保留）；清空或点击「一键恢复默认」保存即可还原为内置默认规范。
                </p>
              </div>
            );
          })()}
        </div>

        <div className="px-4 py-3 border-t border-slate-700 flex justify-end gap-2 shrink-0">
          <button
            onClick={onClose}
            className="px-3 py-1.5 text-xs rounded bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
          >
            取消
          </button>
          <button
            onClick={handleSave}
            disabled={saving || !baseUrl.trim() || !model.trim()}
            className="px-3.5 py-1.5 text-xs rounded bg-blue-600 hover:bg-blue-500 text-white font-medium flex items-center gap-1 cursor-pointer disabled:opacity-50"
          >
            <Save className="w-3.5 h-3.5" />
            {saving ? "保存中..." : "保存并启用此方案"}
          </button>
        </div>
      </div>
    </div>
  );
};

/* ---------- Add Device Modal (with optional USG auth) ---------- */
export const AddDeviceModal: React.FC<{
  open: boolean;
  onClose: () => void;
  onAdded: () => void;
}> = ({ open, onClose, onAdded }) => {
  const [name, setName] = useState("FW1");
  const [model, setModel] = useState("USG6000V");
  const [role, setRole] = useState<DeviceRole>("firewall");
  const [host, setHost] = useState("127.0.0.1");
  const [port, setPort] = useState(2008);
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("Admin@123");
  const [submitting, setSubmitting] = useState(false);

  if (!open) return null;

  const handleAdd = async () => {
    setSubmitting(true);
    try {
      await api.addDevice({
        name: name.trim(),
        model: model.trim(),
        role,
        host: host.trim(),
        port,
        cli_capable: role !== "pc" && role !== "cloud",
        username: role === "firewall" ? username.trim() : "",
        password: role === "firewall" ? password : "",
      });
      onAdded();
      onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-sm rounded-xl bg-[#162036] border border-slate-700 shadow-2xl overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-700 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-slate-100">手动添加 eNSP 设备</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="text-slate-300 block mb-1">设备名称</label>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="w-full rounded-md bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100"
              />
            </div>
            <div>
              <label className="text-slate-300 block mb-1">设备型号</label>
              <input
                value={model}
                onChange={(e) => setModel(e.target.value)}
                className="w-full rounded-md bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100"
              />
            </div>
          </div>
          <div>
            <label className="text-slate-300 block mb-1">角色类型</label>
            <select
              value={role}
              onChange={(e) => {
                const r = e.target.value as DeviceRole;
                setRole(r);
                if (r === "switch") setModel("S5700");
                else if (r === "router") setModel("AR2240");
                else if (r === "firewall") setModel("USG6000V");
                else if (r === "ac") setModel("AC6605");
              }}
              className="w-full rounded-md bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100"
            >
              <option value="switch">交换机 (Switch)</option>
              <option value="router">路由器 (Router)</option>
              <option value="firewall">防火墙 (USG6000V)</option>
              <option value="ac">无线控制器 (AC)</option>
            </select>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <div className="col-span-2">
              <label className="text-slate-300 block mb-1">Telnet 主机</label>
              <input
                value={host}
                onChange={(e) => setHost(e.target.value)}
                className="w-full rounded-md bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100 font-mono"
              />
            </div>
            <div>
              <label className="text-slate-300 block mb-1">端口</label>
              <input
                type="number"
                value={port}
                onChange={(e) => setPort(Number(e.target.value))}
                className="w-full rounded-md bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100 font-mono"
              />
            </div>
          </div>
          {role === "firewall" && (
            <div className="grid grid-cols-2 gap-3 pt-1 border-t border-slate-700/70">
              <div>
                <label className="text-slate-400 block mb-1">登录用户名（USG）</label>
                <input
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  className="w-full rounded-md bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100 font-mono"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">登录密码</label>
                <input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full rounded-md bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100 font-mono"
                />
              </div>
            </div>
          )}
        </div>

        <div className="px-4 py-3 border-t border-slate-700 flex justify-end gap-2">
          <button
            onClick={onClose}
            className="px-3 py-1.5 text-xs rounded bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
          >
            取消
          </button>
          <button
            onClick={handleAdd}
            disabled={submitting || !name.trim()}
            className="px-3.5 py-1.5 text-xs rounded bg-blue-600 hover:bg-blue-500 text-white font-medium flex items-center gap-1 cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" />
            添加
          </button>
        </div>
      </div>
    </div>
  );
};

/* ---------- Snapshot Diff & One-Click Rollback Modal ---------- */
export const SnapshotModal: React.FC<{
  device: DeviceInfo | null;
  onClose: () => void;
  onRolledBack?: (msg: string) => void;
}> = ({ device, onClose, onRolledBack }) => {
  const [snapshots, setSnapshots] = useState<SnapshotMeta[]>([]);
  const [fromId, setFromId] = useState("");
  const [toId, setToId] = useState("");
  const [diffText, setDiffText] = useState("");
  const [rollbackDraft, setRollbackDraft] = useState<string | null>(null);
  const [loadingRb, setLoadingRb] = useState(false);

  const loadSnaps = () => {
    if (!device) return;
    api.getSnapshots(device.id).then((res) => {
      setSnapshots(res.snapshots);
      if (res.snapshots.length >= 2) {
        setToId(res.snapshots[0].id);
        setFromId(res.snapshots[1].id);
      } else if (res.snapshots.length === 1) {
        setFromId(res.snapshots[0].id);
      }
    });
  };

  useEffect(() => {
    setRollbackDraft(null);
    loadSnaps();
  }, [device]);

  useEffect(() => {
    if (fromId && toId && fromId !== toId) {
      api.getSnapshotDiff(fromId, toId).then((res) => setDiffText(res.diff)).catch(() => {});
    }
  }, [fromId, toId]);

  if (!device) return null;

  const handlePreviewRollback = async () => {
    if (!fromId) return;
    setLoadingRb(true);
    try {
      const res = await api.rollbackDevice(device.id, fromId, { dry_run: true });
      const cmds = res.commands || [];
      setRollbackDraft(cmds.length ? cmds.join("\n") : "# 当前运行配置已与该快照一致，无需回滚");
    } catch (e) {
      onRolledBack?.(`回滚预览失败: ${(e as Error).message}`);
    } finally {
      setLoadingRb(false);
    }
  };

  const handleExecuteRollback = async () => {
    if (!fromId || !rollbackDraft) return;
    const cmds = rollbackDraft
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter((l) => l && !l.startsWith("#"));
    if (!cmds.length) return;
    setLoadingRb(true);
    try {
      const res = await api.rollbackDevice(device.id, fromId, {
        dry_run: false,
        commands: cmds,
        save_after: true,
      });
      setRollbackDraft(null);
      loadSnaps();
      onRolledBack?.(
        res.has_error
          ? `${device.name} 回滚已执行（部分命令有告警，请在终端核查）`
          : `${device.name} 已成功回滚并保存配置（执行 ${res.executed} 条命令）`
      );
    } catch (e) {
      onRolledBack?.(`回滚执行失败: ${(e as Error).message}`);
    } finally {
      setLoadingRb(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-3xl max-h-[85vh] rounded-xl bg-[#162036] border border-slate-700 shadow-2xl flex flex-col overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-700 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <GitCompare className="w-4 h-4 text-amber-400" />
            <h3 className="text-sm font-semibold text-slate-100">配置快照对比与一键回滚 — {device.name}</h3>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 flex-1 overflow-y-auto space-y-3 text-xs">
          {snapshots.length === 0 ? (
            <p className="text-slate-400 py-8 text-center">
              当前设备暂无快照，可先点击「采集配置」或让 AI 执行一次配置。
            </p>
          ) : (
            <>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="text-slate-400 block mb-1">基准快照（也是回滚目标）</label>
                  <select
                    value={fromId}
                    onChange={(e) => {
                      setFromId(e.target.value);
                      setRollbackDraft(null);
                    }}
                    className="w-full rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-200"
                  >
                    {snapshots.map((s) => (
                      <option key={s.id} value={s.id}>
                        [{s.label}] {s.timestamp} ({s.line_count} 行)
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="text-slate-400 block mb-1">对比快照（新）</label>
                  <select
                    value={toId}
                    onChange={(e) => setToId(e.target.value)}
                    disabled={snapshots.length < 2}
                    className="w-full rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-200 disabled:opacity-50"
                  >
                    {snapshots.map((s) => (
                      <option key={s.id} value={s.id}>
                        [{s.label}] {s.timestamp} ({s.line_count} 行)
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {/* Rollback action bar */}
              <div className="flex items-center justify-between gap-2 rounded-lg bg-slate-900/70 border border-slate-700/80 px-3 py-2">
                <span className="text-slate-300">
                  可将 <b>{device.name}</b> 当前运行配置一键恢复至所选「基准快照」状态（先预览可编辑回滚命令）
                </span>
                <button
                  onClick={handlePreviewRollback}
                  disabled={loadingRb || !fromId}
                  className="px-3 py-1.5 rounded bg-amber-600/25 hover:bg-amber-600/35 text-amber-300 border border-amber-500/40 font-medium flex items-center gap-1 cursor-pointer shrink-0 disabled:opacity-50"
                >
                  {loadingRb ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RotateCcw className="w-3.5 h-3.5" />}
                  生成回滚命令
                </button>
              </div>

              {rollbackDraft !== null && (
                <div className="rounded-lg border border-amber-500/50 bg-amber-950/25 p-3 space-y-2">
                  <div className="flex items-center justify-between text-amber-300 font-semibold">
                    <span>回滚命令预览（可手工修改后执行）</span>
                    <button
                      onClick={() => setRollbackDraft(null)}
                      className="text-slate-400 hover:text-slate-200 cursor-pointer"
                    >
                      收起
                    </button>
                  </div>
                  <textarea
                    value={rollbackDraft}
                    onChange={(e) => setRollbackDraft(e.target.value)}
                    rows={Math.min(12, Math.max(4, rollbackDraft.split("\n").length + 1))}
                    spellCheck={false}
                    className="w-full rounded bg-[#090d16] border border-slate-700 p-2 font-mono text-[11px] text-amber-200 focus:outline-none focus:border-amber-400"
                  />
                  <div className="flex justify-end gap-2">
                    <button
                      onClick={() => setRollbackDraft(null)}
                      className="px-3 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
                    >
                      取消
                    </button>
                    <button
                      onClick={handleExecuteRollback}
                      disabled={loadingRb || rollbackDraft.trim().startsWith("#")}
                      className="px-3.5 py-1 rounded bg-rose-600 hover:bg-rose-500 text-white font-medium cursor-pointer disabled:opacity-40"
                    >
                      {loadingRb ? "回滚执行中..." : "确认执行回滚并保存"}
                    </button>
                  </div>
                </div>
              )}

              {snapshots.length >= 2 && (
                <pre className="rounded-lg bg-[#090d16] border border-slate-800 p-3 font-mono text-[11px] overflow-x-auto leading-relaxed">
                  {diffText.split("\n").map((line, i) => {
                    const cls = line.startsWith("+")
                      ? "text-emerald-400"
                      : line.startsWith("-")
                      ? "text-rose-400"
                      : line.startsWith("@@")
                      ? "text-sky-400"
                      : "text-slate-300";
                    return (
                      <div key={i} className={cls}>
                        {line}
                      </div>
                    );
                  })}
                </pre>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};

/* ---------- Local eNSP Port Scanner Modal ---------- */
export const PortScanModal: React.FC<{
  open: boolean;
  onClose: () => void;
  onUpdated: () => void;
}> = ({ open, onClose, onUpdated }) => {
  const [scanning, setScanning] = useState(false);
  const [result, setResult] = useState<PortScanResult | null>(null);
  const [portEdits, setPortEdits] = useState<Record<string, number>>({});

  const doScan = async () => {
    setScanning(true);
    try {
      const res = await api.scanPorts();
      setResult(res);
      const initEdits: Record<string, number> = {};
      res.missing_devices.forEach((d, i) => {
        initEdits[d.id] = res.unassigned_ports[i] ?? d.expected_port;
      });
      setPortEdits(initEdits);
    } finally {
      setScanning(false);
    }
  };

  useEffect(() => {
    if (open) doScan();
  }, [open]);

  if (!open) return null;

  const handleApplyPort = async (devId: string) => {
    const newPort = portEdits[devId];
    if (!newPort) return;
    await api.updateDevice(devId, { port: newPort });
    onUpdated();
    await doScan();
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-lg rounded-xl bg-[#162036] border border-slate-700 shadow-2xl overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-700 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Radar className="w-4 h-4 text-amber-400" />
            <h3 className="text-sm font-semibold text-slate-100">本机 eNSP 串口端口探测 (2000–2050)</h3>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3 text-xs max-h-[70vh] overflow-y-auto">
          {scanning || !result ? (
            <div className="py-8 flex items-center justify-center gap-2 text-slate-400">
              <Loader2 className="w-4 h-4 animate-spin text-sky-400" />
              正在并发探测 127.0.0.1:2000–2050...
            </div>
          ) : (
            <>
              <div className="rounded-lg bg-slate-900 border border-slate-800 p-3">
                <div className="text-slate-400 mb-1.5">
                  当前开放端口（共 <b className="text-emerald-400">{result.open_ports.length}</b> 个）
                </div>
                {result.open_ports.length === 0 ? (
                  <p className="text-amber-300">未检测到开放的 eNSP Console 端口，请确认 eNSP 中设备已开机启动。</p>
                ) : (
                  <div className="flex flex-wrap gap-1.5 font-mono">
                    {result.matched.map((m) => (
                      <span
                        key={m.port}
                        className="px-2 py-0.5 rounded bg-emerald-950/70 text-emerald-300 border border-emerald-700/50"
                      >
                        :{m.port} ({m.device})
                      </span>
                    ))}
                    {result.unassigned_ports.map((pt) => (
                      <span
                        key={pt}
                        className="px-2 py-0.5 rounded bg-amber-950/70 text-amber-300 border border-amber-700/50"
                      >
                        :{pt} (未绑定)
                      </span>
                    ))}
                  </div>
                )}
              </div>

              {result.missing_devices.length > 0 && (
                <div className="rounded-lg bg-rose-950/25 border border-rose-800/50 p-3 space-y-2">
                  <div className="text-rose-300 font-semibold">以下设备预期端口未响应（可手动校准端口号）：</div>
                  {result.missing_devices.map((d) => (
                    <div key={d.id} className="flex items-center justify-between gap-2">
                      <span className="text-slate-200 font-medium">
                        {d.name} <span className="text-slate-500 font-mono">(原 :{d.expected_port})</span>
                      </span>
                      <div className="flex items-center gap-1.5">
                        <input
                          type="number"
                          value={portEdits[d.id] ?? d.expected_port}
                          onChange={(e) =>
                            setPortEdits((prev) => ({ ...prev, [d.id]: Number(e.target.value) }))
                          }
                          className="w-20 rounded bg-slate-900 border border-slate-700 px-2 py-1 text-slate-100 font-mono"
                        />
                        <button
                          onClick={() => handleApplyPort(d.id)}
                          className="px-2.5 py-1 rounded bg-blue-600 hover:bg-blue-500 text-white cursor-pointer"
                        >
                          修正
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>

        <div className="px-4 py-3 border-t border-slate-700 flex justify-between">
          <button
            onClick={doScan}
            disabled={scanning}
            className="px-3 py-1.5 text-xs rounded bg-slate-800 hover:bg-slate-700 text-sky-300 cursor-pointer"
          >
            重新扫描
          </button>
          <button
            onClick={onClose}
            className="px-3.5 py-1.5 text-xs rounded bg-blue-600 hover:bg-blue-500 text-white cursor-pointer"
          >
            完成
          </button>
        </div>
      </div>
    </div>
  );
};

/* ---------- Full-Network Acceptance Audit Modal ---------- */
export const AuditModal: React.FC<{
  open: boolean;
  onClose: () => void;
  onLiveStateUpdated?: (st: NonNullable<NetworkAuditReport["live_state"]>) => void;
  onSendIssuesToAi?: (prompt: string) => void;
}> = ({ open, onClose, onLiveStateUpdated, onSendIssuesToAi }) => {
  const [running, setRunning] = useState(false);
  const [report, setReport] = useState<NetworkAuditReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [includeLoopback, setIncludeLoopback] = useState(false);
  const [customTargetsInput, setCustomTargetsInput] = useState("");

  const runAudit = async (opts?: { includeLoopback?: boolean; customTargetsStr?: string }) => {
    const useLo = opts?.includeLoopback ?? includeLoopback;
    const rawStr = opts?.customTargetsStr ?? customTargetsInput;
    const customTargets = rawStr
      .split(/[\s,;，；]+/)
      .map((s) => s.trim())
      .filter(Boolean);

    setRunning(true);
    setError(null);
    try {
      const res = await api.runNetworkAudit({
        include_loopback: useLo,
        custom_targets: customTargets,
      });
      setReport(res);
      if (res.live_state && onLiveStateUpdated) {
        onLiveStateUpdated(res.live_state);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRunning(false);
    }
  };

  useEffect(() => {
    if (open) runAudit();
  }, [open]);

  if (!open) return null;

  const handleAskAiFix = () => {
    if (!report || !onSendIssuesToAi) return;
    const summary = report.issues.map((x, i) => `${i + 1}. ${x}`).join("\n");
    const prompt = `全网自动验收发现以下异常（当前通过率 ${report.score}%，${report.passed_checks}/${report.total_checks} 项通过）：\n${summary}\n\n请帮我排查根因并制定修复配置方案。`;
    onSendIssuesToAi(prompt);
    onClose();
  };

  const scoreColor =
    (report?.score ?? 0) >= 90
      ? "text-emerald-400"
      : (report?.score ?? 0) >= 60
      ? "text-amber-400"
      : "text-rose-400";

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-4xl max-h-[86vh] rounded-xl bg-[#162036] border border-slate-700 shadow-2xl flex flex-col overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-700 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <ClipboardCheck className="w-4 h-4 text-sky-400" />
            <h3 className="text-sm font-semibold text-slate-100">全网连通性自动验收矩阵</h3>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="px-4 py-2.5 border-b border-slate-800 bg-[#11192b] flex flex-wrap items-center gap-3 text-xs">
          <label className="flex items-center gap-1.5 text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={includeLoopback}
              onChange={(e) => setIncludeLoopback(e.target.checked)}
              className="rounded accent-blue-500"
            />
            <span>包含 LoopBack 接口</span>
          </label>
          <div className="flex-1 min-w-[210px] flex items-center gap-1.5">
            <span className="text-slate-400 shrink-0">自定义必测 IP：</span>
            <input
              value={customTargetsInput}
              onChange={(e) => setCustomTargetsInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !running) runAudit();
              }}
              placeholder="如 8.8.8.8, 192.168.100.1（可选）"
              className="flex-1 min-w-0 rounded bg-slate-900 border border-slate-700 px-2.5 py-1 text-[11.5px] font-mono text-slate-100 focus:border-blue-500 focus:outline-none"
            />
          </div>
          <button
            type="button"
            disabled={running}
            onClick={() => runAudit()}
            className="px-2.5 py-1 rounded bg-sky-600/25 hover:bg-sky-600/40 border border-sky-500/40 text-sky-300 font-medium cursor-pointer disabled:opacity-50 transition"
          >
            按参数验收
          </button>
        </div>

        <div className="p-4 flex-1 overflow-y-auto space-y-4 text-xs">
          {running ? (
            <div className="py-12 flex flex-col items-center justify-center gap-2.5 text-slate-300">
              <Loader2 className="w-6 h-6 animate-spin text-sky-400" />
              <p>正在并发执行链路体检、路由协议核查与三层网关 ping -a 交叉互测...</p>
            </div>
          ) : error ? (
            <div className="p-4 rounded-lg bg-rose-950/50 border border-rose-800 text-rose-200">{error}</div>
          ) : report ? (
            <>
              {/* KPI cards */}
              <div className="grid grid-cols-4 gap-3">
                <div className="rounded-lg bg-slate-900 border border-slate-800 p-3">
                  <div className="text-slate-400 text-[11px]">验收得分</div>
                  <div className={`text-2xl font-bold font-mono mt-0.5 ${scoreColor}`}>{report.score}%</div>
                  <div className="text-[10.5px] text-slate-500">
                    {report.passed_checks}/{report.total_checks} 项通过
                  </div>
                </div>
                <div className="rounded-lg bg-slate-900 border border-slate-800 p-3">
                  <div className="text-slate-400 text-[11px]">在线设备 / 三层端点</div>
                  <div className="text-lg font-semibold font-mono text-slate-100 mt-1">
                    {report.connected_devices} 台 / {report.l3_endpoint_count} IP
                  </div>
                </div>
                <div className="rounded-lg bg-slate-900 border border-slate-800 p-3">
                  <div className="text-slate-400 text-[11px]">物理链路健康</div>
                  <div className="text-lg font-semibold font-mono text-emerald-300 mt-1">
                    {report.link_checks.filter((l) => l.ok).length}/{report.link_checks.length} UP
                  </div>
                </div>
                <div className="rounded-lg bg-slate-900 border border-slate-800 p-3">
                  <div className="text-slate-400 text-[11px]">跨网段 Ping 互测</div>
                  <div className="text-lg font-semibold font-mono text-sky-300 mt-1">
                    {report.ping_matrix.filter((p) => p.reachable).length}/{report.ping_matrix.length} 通
                  </div>
                </div>
              </div>

              {/* Issues Alert */}
              {report.issues.length > 0 && (
                <div className="rounded-lg bg-amber-950/30 border border-amber-600/40 p-3 space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-amber-300 flex items-center gap-1.5">
                      <AlertTriangle className="w-4 h-4" />
                      检测到 {report.issues.length} 项异常
                    </span>
                    {onSendIssuesToAi && (
                      <button
                        onClick={handleAskAiFix}
                        className="px-2.5 py-1 rounded bg-blue-600 hover:bg-blue-500 text-white text-[11px] font-medium flex items-center gap-1 cursor-pointer"
                      >
                        <Wrench className="w-3 h-3" />
                        发给 AI 排障
                      </button>
                    )}
                  </div>
                  <ul className="list-disc pl-4 space-y-0.5 text-amber-100/90 font-mono text-[11px]">
                    {report.issues.map((it, idx) => (
                      <li key={idx}>{it}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Pairwise Ping Matrix */}
              <div>
                <h4 className="font-semibold text-slate-200 mb-2">三层网关 / 接口交叉 Ping 矩阵</h4>
                {report.ping_matrix.length === 0 ? (
                  <p className="text-slate-500 bg-slate-900/60 border border-slate-800 rounded p-3">
                    当前暂无可互测的跨设备三层 IP（请先配置路由器接口或交换机 Vlanif IP 后重新验收）。
                  </p>
                ) : (
                  <div className="rounded-lg border border-slate-800 overflow-hidden">
                    <table className="w-full text-left border-collapse font-mono text-[11px]">
                      <thead className="bg-slate-900 text-slate-400">
                        <tr>
                          <th className="px-3 py-2">源设备 (源 IP)</th>
                          <th className="px-3 py-2">目标设备 (目标 IP)</th>
                          <th className="px-3 py-2">丢包率</th>
                          <th className="px-3 py-2">平均延迟</th>
                          <th className="px-3 py-2">结果</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800 bg-[#0c1322]">
                        {report.ping_matrix.map((pm, idx) => (
                          <tr key={idx}>
                            <td className="px-3 py-1.5 text-slate-200">
                              {pm.src_device} <span className="text-slate-400">({pm.src_ip})</span>
                            </td>
                            <td className="px-3 py-1.5 text-slate-200">
                              {pm.dst_device} <span className="text-slate-400">({pm.dst_ip})</span>
                            </td>
                            <td className="px-3 py-1.5 text-slate-300">{pm.loss_pct.toFixed(0)}%</td>
                            <td className="px-3 py-1.5 text-slate-300">
                              {pm.avg_ms !== null ? `${pm.avg_ms} ms` : "-"}
                            </td>
                            <td className="px-3 py-1.5">
                              {pm.reachable ? (
                                <span className="inline-flex items-center gap-1 text-emerald-400 font-sans font-medium">
                                  <CheckCircle2 className="w-3.5 h-3.5" /> 互通
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 text-rose-400 font-sans font-medium">
                                  <XCircle className="w-3.5 h-3.5" /> 不通
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              {/* Link checks + Routing protocol summary */}
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <h4 className="font-semibold text-slate-200 mb-2">链路端口状态检查</h4>
                  <div className="rounded-lg border border-slate-800 bg-[#0c1322] divide-y divide-slate-800/80 max-h-48 overflow-y-auto font-mono text-[11px]">
                    {report.link_checks.map((lk, idx) => (
                      <div key={idx} className="px-2.5 py-1.5 flex items-center justify-between gap-2">
                        <span className="truncate text-slate-300">
                          {lk.src_device}:{lk.src_interface.replace("GigabitEthernet", "GE").replace("Ethernet", "E")} ↔{" "}
                          {lk.dst_device}:{lk.dst_interface.replace("GigabitEthernet", "GE").replace("Ethernet", "E")}
                        </span>
                        <span className={lk.ok ? "text-emerald-400 shrink-0" : "text-rose-400 shrink-0"}>
                          {lk.ok ? "UP" : `${lk.src_status} / ${lk.dst_status}`}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>

                <div>
                  <h4 className="font-semibold text-slate-200 mb-2">路由表与协议摘要</h4>
                  <div className="rounded-lg border border-slate-800 bg-[#0c1322] divide-y divide-slate-800/80 max-h-48 overflow-y-auto font-mono text-[11px]">
                    {Object.entries(report.routing).map(([devName, rt]) => {
                      const rs = rt.routes_summary || {};
                      const parts = Object.entries(rs)
                        .filter(([k]) => k !== "summary")
                        .map(([k, v]) => `${k.toUpperCase()}:${v.active}`);
                      return (
                        <div key={devName} className="px-2.5 py-1.5 flex items-center justify-between gap-2">
                          <span className="text-slate-200 font-semibold">{devName}</span>
                          <span className="text-slate-400 truncate">
                            {parts.length ? parts.join(" ") : "L2 / 无路由"}
                            {(rt.ospf_full_peers || 0) > 0 && (
                              <span className="ml-1.5 text-sky-400">OSPF-Full:{rt.ospf_full_peers}</span>
                            )}
                            {(rt.bgp_established_peers || 0) > 0 && (
                              <span className="ml-1.5 text-purple-400">BGP-Est:{rt.bgp_established_peers}</span>
                            )}
                            {rt.vrrp_groups && rt.vrrp_groups.length > 0 && (
                              <span className="ml-1.5 text-amber-300">
                                VRRP:{rt.vrrp_groups.map((g) => `${g.interface}(${g.state})`).join(",")}
                              </span>
                            )}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </div>
            </>
          ) : null}
        </div>

        <div className="px-4 py-3 border-t border-slate-700 flex justify-between">
          <button
            onClick={() => runAudit()}
            disabled={running}
            className="px-3 py-1.5 text-xs rounded bg-slate-800 hover:bg-slate-700 text-sky-300 cursor-pointer disabled:opacity-50"
          >
            重新执行验收
          </button>
          <button
            onClick={onClose}
            className="px-3.5 py-1.5 text-xs rounded bg-blue-600 hover:bg-blue-500 text-white cursor-pointer"
          >
            关闭
          </button>
        </div>
      </div>
    </div>
  );
};

/* ---------- About & GitHub Update Check Modal ---------- */
export const AboutUpdateModal: React.FC<{
  open: boolean;
  appInfo: AppInfo | null;
  updateInfo: UpdateCheckResult | null;
  checking: boolean;
  onCheckUpdate: () => void;
  onOpenOnboarding?: () => void;
  onClose: () => void;
}> = ({ open, appInfo, updateInfo, checking, onCheckUpdate, onOpenOnboarding, onClose }) => {
  if (!open) return null;

  const version = appInfo?.version || updateInfo?.current_version || "0.5.0";
  const author = appInfo?.author || "阿强";
  const githubUrl = appInfo?.github_url || "https://github.com/Aqiang185/ensp-ai-copilot";
  const releasesUrl = appInfo?.releases_url || `${githubUrl}/releases`;

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-md rounded-xl bg-[#162036] border border-slate-700 shadow-2xl overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-700 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <ArrowUpCircle className="w-4 h-4 text-sky-400" />
            <h3 className="text-sm font-semibold text-slate-100">关于与版本更新</h3>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3.5 text-xs">
          {/* App Identity Card */}
          <div className="rounded-lg bg-[#0d1526] border border-slate-800 p-3 space-y-2">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-sm font-semibold text-slate-100">eNSP AI Copilot</div>
                <div className="text-[11px] text-slate-400 mt-0.5">华为 eNSP 网络自动化配置与排障工作台</div>
              </div>
              <span className="px-2 py-0.5 rounded bg-blue-600/20 border border-blue-500/40 text-blue-300 font-mono text-[11px]">
                v{version}
              </span>
            </div>

            <div className="pt-2 border-t border-slate-800/90 flex items-center justify-between text-[11.5px]">
              <span className="text-slate-400">
                作者：<span className="text-slate-100 font-medium">{author}</span>
                <span className="text-slate-600 mx-1.5">·</span>
                <span className="text-slate-400">Apache-2.0</span>
              </span>
              <a
                href={githubUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="text-sky-400 hover:text-sky-300 flex items-center gap-1 transition"
              >
                <svg className="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M12 0.5C5.37 0.5 0 5.87 0 12.5c0 5.3 3.438 9.8 8.205 11.387.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61-.546-1.387-1.333-1.756-1.333-1.756-1.089-.745.083-.729.083-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.295 24 17.795 24 12.5 24 5.87 18.627.5 12 .5z" />
                </svg>
                <span>GitHub 主页</span>
                <ExternalLink className="w-3 h-3" />
              </a>
            </div>
            <div className="text-[11px] font-mono text-slate-500 break-all">{githubUrl}</div>
          </div>

          {/* Update Check Status */}
          <div className="rounded-lg bg-[#0d1526] border border-slate-800 p-3 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-slate-300 font-medium">版本更新检测</span>
              <button
                type="button"
                onClick={onCheckUpdate}
                disabled={checking}
                className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-sky-300 flex items-center gap-1 cursor-pointer disabled:opacity-50 transition"
              >
                {checking ? <Loader2 className="w-3 h-3 animate-spin" /> : <RefreshCw className="w-3 h-3" />}
                <span>{checking ? "检测中..." : "立即检查"}</span>
              </button>
            </div>

            {checking ? (
              <div className="py-3 flex items-center justify-center gap-2 text-slate-400">
                <Loader2 className="w-4 h-4 animate-spin text-sky-400" />
                正在连接 GitHub Releases 检查最新版本...
              </div>
            ) : !updateInfo ? (
              <div className="text-slate-400">点击上方「立即检查」从 GitHub 获取最新版本信息。</div>
            ) : !updateInfo.checked ? (
              <div className="rounded-md bg-amber-950/35 border border-amber-600/40 px-2.5 py-2 text-amber-300 flex items-start gap-2">
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                <div className="space-y-1 min-w-0">
                  <div>检查更新失败：{updateInfo.error || "网络连接异常"}</div>
                  <a
                    href={releasesUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300 underline"
                  >
                    手动前往 GitHub Releases 查看
                    <ExternalLink className="w-3 h-3" />
                  </a>
                </div>
              </div>
            ) : updateInfo.has_update ? (
              <div className="space-y-2.5">
                <div className="rounded-md bg-emerald-950/40 border border-emerald-500/45 px-2.5 py-2 text-emerald-200 flex items-center justify-between gap-2">
                  <div>
                    <div className="font-semibold text-emerald-300">
                      发现新版本 v{updateInfo.latest_version}
                    </div>
                    <div className="text-[11px] text-slate-300 mt-0.5">
                      当前版本 v{updateInfo.current_version} → 最新版本 v{updateInfo.latest_version}
                    </div>
                  </div>
                  <a
                    href={updateInfo.download_url || updateInfo.release_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="shrink-0 px-2.5 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-medium flex items-center gap-1 transition"
                  >
                    <Download className="w-3.5 h-3.5" />
                    前往下载
                  </a>
                </div>
                {updateInfo.release_notes && (
                  <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap rounded bg-slate-950/80 border border-slate-800 p-2.5 text-[11px] text-slate-300 font-sans leading-relaxed">
                    {updateInfo.release_notes}
                  </pre>
                )}
              </div>
            ) : (
              <div className="rounded-md bg-emerald-950/25 border border-emerald-700/40 px-2.5 py-2 text-emerald-300 flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                <span>
                  当前已是最新版本（<span className="font-mono">v{updateInfo.current_version}</span>，线上最新{" "}
                  <span className="font-mono">v{updateInfo.latest_version}</span>）
                </span>
              </div>
            )}
          </div>
        </div>

        <div className="px-4 py-3 border-t border-slate-700 flex items-center justify-between gap-2">
          <div className="flex items-center gap-3">
            <a
              href={releasesUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="text-xs text-slate-400 hover:text-sky-300 flex items-center gap-1 transition"
            >
              历史版本
              <ExternalLink className="w-3 h-3" />
            </a>
            {onOpenOnboarding && (
              <button
                type="button"
                onClick={onOpenOnboarding}
                className="text-xs text-slate-400 hover:text-amber-300 cursor-pointer transition"
              >
                初始化引导
              </button>
            )}
          </div>
          <button
            onClick={onClose}
            className="px-3.5 py-1.5 text-xs rounded bg-blue-600 hover:bg-blue-500 text-white cursor-pointer"
          >
            关闭
          </button>
        </div>
      </div>
    </div>
  );
};

/* ---------- First-Run Onboarding Setup Wizard Modal ---------- */
export const OnboardingModal: React.FC<{
  open: boolean;
  settings: LLMSettings | null;
  appInfo: AppInfo | null;
  onCompleted: (s: LLMSettings) => void;
  onSkip: () => void;
}> = ({ open, settings, appInfo, onCompleted, onSkip }) => {
  const [baseUrl, setBaseUrl] = useState("https://api.deepseek.com/v1");
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("deepseek-chat");
  const [contextLimit, setContextLimit] = useState(128000);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const [remoteModels, setRemoteModels] = useState<RemoteModelInfo[]>([]);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [modelListOpen, setModelListOpen] = useState(false);
  const [modelSearch, setModelSearch] = useState("");

  useEffect(() => {
    if (open && settings) {
      setBaseUrl(settings.base_url || "https://api.deepseek.com/v1");
      setModel(settings.model || "deepseek-chat");
      setContextLimit(settings.context_limit || 128000);
      setApiKey("");
      setSaveError(null);
      setFetchError(null);
      setRemoteModels([]);
      setModelListOpen(false);
      setModelSearch("");
    }
  }, [open, settings]);

  if (!open) return null;

  const inviteUrl = (appInfo?.api_invite_url || "").trim();
  const inviteTitle = appInfo?.api_invite_title || "还没有 API Key？推荐使用兼容中转站快速开通";
  const inviteBtn = appInfo?.api_invite_button || "立即获取 API";

  const handleFetchModels = async () => {
    if (!baseUrl.trim()) {
      setFetchError("请先填写 API Base URL");
      return;
    }
    setFetchingModels(true);
    setFetchError(null);
    try {
      const res = await api.fetchModels({
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        profile_id: settings?.active_profile_id,
      });
      setRemoteModels(res.models || []);
      setModelSearch("");
      setModelListOpen(true);
      if (!res.models || res.models.length === 0) {
        setFetchError("接口返回成功，但模型列表为空");
      }
    } catch (e) {
      setFetchError((e as Error).message || "获取模型列表失败");
      setModelListOpen(false);
    } finally {
      setFetchingModels(false);
    }
  };

  const handleSave = async () => {
    if (!baseUrl.trim() || !model.trim()) return;
    setSaving(true);
    setSaveError(null);
    try {
      const updated = await api.upsertProfile({
        id: settings?.active_profile_id || "default",
        name: model.trim(),
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        model: model.trim(),
        temperature: settings?.temperature ?? 0.2,
        max_agent_turns: settings?.max_agent_turns ?? 16,
        context_limit: Math.max(4096, Math.round(Number(contextLimit) || 128000)),
      });
      onCompleted(updated);
    } catch (e) {
      setSaveError((e as Error).message || "保存配置失败");
    } finally {
      setSaving(false);
    }
  };

  const filteredModels = modelSearch.trim()
    ? remoteModels.filter((m) =>
        m.id.toLowerCase().includes(modelSearch.trim().toLowerCase()) ||
        (m.owned_by || "").toLowerCase().includes(modelSearch.trim().toLowerCase())
      )
    : remoteModels;

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-xl max-h-[92vh] flex flex-col rounded-xl bg-[#162036] border border-slate-700 shadow-2xl overflow-hidden">
        {/* Hero Header */}
        <div className="px-5 py-4 border-b border-slate-700/80 bg-gradient-to-r from-[#172542] via-[#162036] to-[#132238] flex items-start justify-between gap-3 shrink-0">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-amber-400" />
              <h3 className="text-sm font-semibold text-slate-100">
                欢迎使用 eNSP AI Copilot · 初始化配置引导
              </h3>
            </div>
            <p className="text-[11.5px] text-slate-400">
              只需 1 分钟配置好大模型 API，即可自动解析华为 eNSP `.topo` 拓扑、下发 VRP 配置并全网验收。
            </p>
          </div>
          <button onClick={onSkip} className="text-slate-400 hover:text-slate-200 cursor-pointer" title="暂时跳过">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-4 text-xs overflow-y-auto flex-1">
          {/* Quick 3-step guide strip */}
          <div className="grid grid-cols-3 gap-2">
            <div className="rounded-lg bg-blue-600/15 border border-blue-500/40 px-2.5 py-2">
              <div className="text-[10.5px] font-semibold text-sky-300">第 1 步 · 配置模型 API</div>
              <div className="text-[10.5px] text-slate-400 mt-0.5">填写任意 OpenAI 兼容接口</div>
            </div>
            <div className="rounded-lg bg-slate-900/80 border border-slate-800 px-2.5 py-2">
              <div className="text-[10.5px] font-semibold text-slate-200">第 2 步 · 上传 .topo 拓扑</div>
              <div className="text-[10.5px] text-slate-400 mt-0.5">先在 eNSP 中启动实验设备</div>
            </div>
            <div className="rounded-lg bg-slate-900/80 border border-slate-800 px-2.5 py-2">
              <div className="text-[10.5px] font-semibold text-slate-200">第 3 步 · 全连并开始对话</div>
              <div className="text-[10.5px] text-slate-400 mt-0.5">支持自动配置与全网验收</div>
            </div>
          </div>

          {/* API Invite Banner (loaded dynamically from GitHub remote_config.json) */}
          {inviteUrl && (
            <div className="rounded-lg bg-amber-500/10 border border-amber-500/35 px-3.5 py-2.5 flex items-center justify-between gap-3">
              <div className="min-w-0 space-y-0.5">
                <div className="flex items-center gap-1.5 text-amber-300 font-medium">
                  <KeyRound className="w-3.5 h-3.5 shrink-0" />
                  <span>{inviteTitle}</span>
                </div>
                <div className="text-[11px] text-slate-300 font-mono truncate">{inviteUrl}</div>
              </div>
              <a
                href={inviteUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="shrink-0 px-3 py-1.5 rounded-md bg-amber-500 hover:bg-amber-400 text-slate-950 font-semibold flex items-center gap-1 transition"
              >
                <span>{inviteBtn}</span>
                <ExternalLink className="w-3.5 h-3.5" />
              </a>
            </div>
          )}

          {/* Quick presets */}
          <div>
            <span className="text-slate-400 block mb-1.5">常用接口快速预设（也支持任意自定义中转站）</span>
            <div className="flex flex-wrap gap-1.5">
              {PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => {
                    setBaseUrl(p.base_url);
                    setModel(p.model);
                    setContextLimit(p.context_limit);
                    setFetchError(null);
                    setRemoteModels([]);
                    setModelListOpen(false);
                  }}
                  className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-sky-300 border border-slate-700 cursor-pointer transition"
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          {/* Base URL + API Key + Model */}
          <div className="space-y-3">
            <div>
              <label className="text-slate-300 block mb-1">API Base URL</label>
              <input
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="例如 https://api.deepseek.com/v1"
                className="w-full rounded-md bg-slate-900 border border-slate-700 px-3 py-1.5 text-slate-100 font-mono text-[11.5px] focus:border-blue-500 focus:outline-none"
              />
            </div>

            <div>
              <label className="text-slate-300 block mb-1">API Key（本地加密存储于 data/settings.json，绝不上传）</label>
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="粘贴你的 sk-... 密钥（本地 Ollama 可留空）"
                className="w-full rounded-md bg-slate-900 border border-slate-700 px-3 py-1.5 text-slate-100 focus:border-blue-500 focus:outline-none"
              />
            </div>

            <div>
              <div className="flex items-center justify-between mb-1">
                <label className="text-slate-300">
                  模型名称{" "}
                  <span className="text-emerald-400 font-mono text-[11px]">
                    (上下文 {fmtCtxLimit(contextLimit)})
                  </span>
                </label>
                {remoteModels.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setModelListOpen((v) => !v)}
                    className="text-[11px] text-emerald-400 hover:text-emerald-300 flex items-center gap-0.5 cursor-pointer"
                  >
                    已获取 {remoteModels.length} 个
                    <ChevronDown className={`w-3 h-3 transition-transform ${modelListOpen ? "rotate-180" : ""}`} />
                  </button>
                )}
              </div>
              <div className="flex gap-1.5">
                <input
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  placeholder="手动输入模型 ID 或点击右侧一键获取"
                  className="flex-1 min-w-0 rounded-md bg-slate-900 border border-slate-700 px-3 py-1.5 text-slate-100 font-mono text-[11.5px] focus:border-blue-500 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={handleFetchModels}
                  disabled={fetchingModels || !baseUrl.trim()}
                  className="shrink-0 px-2.5 py-1.5 rounded-md bg-sky-600/20 hover:bg-sky-600/35 border border-sky-500/40 text-sky-300 flex items-center gap-1 cursor-pointer disabled:opacity-50 transition"
                >
                  {fetchingModels ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
                  <span>{fetchingModels ? "获取中" : "获取模型"}</span>
                </button>
              </div>
            </div>

            {fetchError && (
              <div className="rounded-md bg-rose-950/50 border border-rose-500/40 px-2.5 py-1.5 text-[11px] text-rose-300 flex items-start gap-1.5">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                <span className="break-all">{fetchError}</span>
              </div>
            )}

            {modelListOpen && remoteModels.length > 0 && (
              <div className="rounded-lg bg-[#0d1526] border border-slate-700 overflow-hidden">
                <div className="px-2.5 py-1.5 border-b border-slate-800 flex items-center gap-2">
                  <Search className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                  <input
                    value={modelSearch}
                    onChange={(e) => setModelSearch(e.target.value)}
                    placeholder={`筛选模型（共 ${remoteModels.length} 个）...`}
                    className="flex-1 bg-transparent text-slate-200 text-[11.5px] focus:outline-none placeholder:text-slate-500"
                  />
                  <button
                    type="button"
                    onClick={() => setModelListOpen(false)}
                    className="text-slate-500 hover:text-slate-300 cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
                <div className="max-h-36 overflow-y-auto divide-y divide-slate-800/70">
                  {filteredModels.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => {
                        setModel(m.id);
                        if (m.context_limit >= 4096) setContextLimit(m.context_limit);
                        setModelListOpen(false);
                      }}
                      className={`w-full px-2.5 py-1.5 text-left flex items-center justify-between gap-2 transition cursor-pointer ${
                        m.id === model ? "bg-blue-600/25 text-blue-200" : "hover:bg-slate-800/80 text-slate-200"
                      }`}
                    >
                      <span className="font-mono text-[11.5px] truncate">{m.id}</span>
                      <span className="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] font-mono text-emerald-300 shrink-0">
                        {fmtCtxLimit(m.context_limit)}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {saveError && (
              <div className="rounded-md bg-rose-950/50 border border-rose-500/40 px-2.5 py-1.5 text-[11px] text-rose-300">
                {saveError}
              </div>
            )}
          </div>
        </div>

        <div className="px-5 py-3 border-t border-slate-700 flex items-center justify-between gap-2 shrink-0 bg-[#121b2e]">
          <button
            type="button"
            onClick={onSkip}
            className="px-3 py-1.5 text-xs rounded bg-slate-800 hover:bg-slate-700 text-slate-400 hover:text-slate-200 cursor-pointer transition"
          >
            暂不配置，先看看界面
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={saving || !baseUrl.trim() || !model.trim()}
            className="px-4 py-1.5 text-xs rounded bg-blue-600 hover:bg-blue-500 text-white font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50 transition"
          >
            <Save className="w-3.5 h-3.5" />
            {saving ? "保存中..." : "保存并开始使用"}
          </button>
        </div>
      </div>
    </div>
  );
};

/* ---------- Custom Prompt Templates Manager Modal ---------- */
export const PromptTemplateModal: React.FC<{
  open: boolean;
  templates: PromptTemplateItem[];
  onUpdated: (templates: PromptTemplateItem[]) => void;
  onApplyTemplate: (prompt: string) => void;
  onClose: () => void;
}> = ({ open, templates, onUpdated, onApplyTemplate, onClose }) => {
  const [editingId, setEditingId] = useState<string | undefined>(undefined);
  const [label, setLabel] = useState("");
  const [desc, setDesc] = useState("");
  const [prompt, setPrompt] = useState("");
  const [saving, setSaving] = useState(false);

  if (!open) return null;

  const customList = templates.filter((t) => !t.builtin);

  const resetForm = () => {
    setEditingId(undefined);
    setLabel("");
    setDesc("");
    setPrompt("");
  };

  const handleSave = async () => {
    if (!label.trim() || !prompt.trim()) return;
    setSaving(true);
    try {
      const res = await api.upsertPromptTemplate({
        id: editingId,
        label: label.trim(),
        desc: desc.trim(),
        prompt: prompt.trim(),
      });
      onUpdated(res.templates);
      resetForm();
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: string) => {
    const res = await api.deletePromptTemplate(id);
    onUpdated(res.templates);
    if (editingId === id) resetForm();
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-2xl max-h-[88vh] rounded-xl bg-[#162036] border border-slate-700 shadow-2xl flex flex-col overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-700 flex items-center justify-between shrink-0">
          <div className="flex items-center gap-2">
            <BookOpen className="w-4 h-4 text-emerald-400" />
            <h3 className="text-sm font-semibold text-slate-100">自定义实验提示词模板管理</h3>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 flex-1 overflow-y-auto space-y-4 text-xs">
          {/* Add / Edit Form */}
          <div className="rounded-lg bg-[#0d1526] border border-slate-800 p-3 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-slate-200">
                {editingId ? "编辑自定义模板" : "新增自定义模板"}
              </span>
              {editingId && (
                <button
                  type="button"
                  onClick={resetForm}
                  className="text-[11px] text-slate-400 hover:text-slate-200 cursor-pointer"
                >
                  取消编辑
                </button>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <div>
                <label className="text-slate-400 block mb-1">模板名称 *</label>
                <input
                  value={label}
                  onChange={(e) => setLabel(e.target.value)}
                  placeholder="如 BGP 选路 + 路由反射器实验"
                  className="w-full rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100 focus:border-blue-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">简短说明</label>
                <input
                  value={desc}
                  onChange={(e) => setDesc(e.target.value)}
                  placeholder="一句话描述适用场景（选填）"
                  className="w-full rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100 focus:border-blue-500 focus:outline-none"
                />
              </div>
            </div>
            <div>
              <label className="text-slate-400 block mb-1">提示词内容 *</label>
              <textarea
                rows={4}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="输入点击模板后自动填入 AI 输入框的完整指令..."
                className="w-full rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-slate-100 leading-relaxed resize-y focus:border-blue-500 focus:outline-none"
              />
            </div>
            <div className="flex justify-end">
              <button
                type="button"
                disabled={saving || !label.trim() || !prompt.trim()}
                onClick={handleSave}
                className="px-3 py-1.5 rounded bg-blue-600 hover:bg-blue-500 text-white font-medium flex items-center gap-1 cursor-pointer disabled:opacity-50"
              >
                <Save className="w-3.5 h-3.5" />
                {saving ? "保存中..." : editingId ? "更新模板" : "保存为自定义模板"}
              </button>
            </div>
          </div>

          {/* Saved Custom Templates List */}
          <div>
            <div className="text-slate-300 font-semibold mb-2">
              我的自定义模板（{customList.length}）
            </div>
            {customList.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-700 p-4 text-center text-slate-500">
                还没有自定义模板，可在上方填写并保存常用实验需求（保存在本地 data/templates.json）。
              </div>
            ) : (
              <div className="space-y-2">
                {customList.map((t) => (
                  <div
                    key={t.id}
                    className="rounded-lg bg-[#0d1526] border border-slate-800 p-2.5 flex items-start justify-between gap-3"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="font-semibold text-slate-100 flex items-center gap-1.5">
                        <span>{t.label}</span>
                        {t.desc && <span className="text-[10.5px] font-normal text-slate-400">· {t.desc}</span>}
                      </div>
                      <p className="text-[11px] text-slate-400 line-clamp-2">{t.prompt}</p>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        onClick={() => {
                          onApplyTemplate(t.prompt);
                          onClose();
                        }}
                        className="px-2 py-1 rounded bg-emerald-600/20 hover:bg-emerald-600/35 border border-emerald-500/40 text-emerald-300 cursor-pointer"
                      >
                        填入
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingId(t.id);
                          setLabel(t.label);
                          setDesc(t.desc);
                          setPrompt(t.prompt);
                        }}
                        className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-sky-300 cursor-pointer"
                        title="编辑"
                      >
                        <Pencil className="w-3 h-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDelete(t.id)}
                        className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-rose-400 cursor-pointer"
                        title="删除"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="px-4 py-3 border-t border-slate-700 flex justify-end shrink-0">
          <button
            onClick={onClose}
            className="px-3.5 py-1.5 text-xs rounded bg-blue-600 hover:bg-blue-500 text-white cursor-pointer"
          >
            完成
          </button>
        </div>
      </div>
    </div>
  );
};
