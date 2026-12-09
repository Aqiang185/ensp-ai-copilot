import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, wsUrl } from "./api";
import type {
  AppInfo,
  ApprovalRequest,
  CanvasNote,
  ChatMessage,
  ChatSessionSummary,
  DeviceInfo,
  LinkInfo,
  LiveTopologyState,
  LLMSettings,
  PromptTemplateItem,
  SavedProject,
  TokenTelemetry,
  UpdateCheckResult,
} from "./types";
import { DeviceSidebar } from "./components/DeviceSidebar";
import { CenterViewMode, TerminalPane } from "./components/TerminalPane";
import { AiAssistant } from "./components/AiAssistant";
import { AboutUpdateModal, AddDeviceModal, AuditModal, OnboardingModal, PortScanModal, PromptTemplateModal, SettingsModal, SnapshotModal } from "./components/Modals";

export default function App() {
  const [topoName, setTopoName] = useState<string>("");
  const [projects, setProjects] = useState<SavedProject[]>([]);
  const [devices, setDevices] = useState<DeviceInfo[]>([]);
  const [links, setLinks] = useState<LinkInfo[]>([]);
  const [notes, setNotes] = useState<CanvasNote[]>([]);
  const [liveState, setLiveState] = useState<LiveTopologyState | null>(null);
  const [refreshingState, setRefreshingState] = useState(false);
  const [viewMode, setViewMode] = useState<CenterViewMode>("split");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loadingAction, setLoadingAction] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const [llmSettings, setLlmSettings] = useState<LLMSettings | null>(null);
  const [mode, setMode] = useState<"simple" | "deep">("simple");
  const [autoApprove, setAutoApprove] = useState(true);
  const [chatSessions, setChatSessions] = useState<ChatSessionSummary[]>([]);
  const [activeChatSessionId, setActiveChatSessionId] = useState<string>("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [running, setRunning] = useState(false);
  const [compacting, setCompacting] = useState(false);
  const [pendingApproval, setPendingApproval] = useState<ApprovalRequest | null>(null);
  const [telemetry, setTelemetry] = useState<TokenTelemetry | null>(null);
  const [prefillPrompt, setPrefillPrompt] = useState<{ id: number; text: string } | null>(null);

  const [settingsOpen, setSettingsOpen] = useState(false);
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [portScanOpen, setPortScanOpen] = useState(false);
  const [auditOpen, setAuditOpen] = useState(false);
  const [aboutOpen, setAboutOpen] = useState(false);
  const [onboardingOpen, setOnboardingOpen] = useState(false);
  const [templateModalOpen, setTemplateModalOpen] = useState(false);
  const [promptTemplates, setPromptTemplates] = useState<PromptTemplateItem[]>([]);
  const [snapshotDevice, setSnapshotDevice] = useState<DeviceInfo | null>(null);
  const [appInfo, setAppInfo] = useState<AppInfo | null>(null);
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState(false);

  // Resizable column widths (persisted to localStorage)
  const [leftWidth, setLeftWidth] = useState<number>(() => {
    try {
      const v = Number(localStorage.getItem("ensp_left_width"));
      if (v >= 180 && v <= 460) return v;
    } catch {
      // ignore
    }
    return 248;
  });
  const [rightWidth, setRightWidth] = useState<number>(() => {
    try {
      const v = Number(localStorage.getItem("ensp_right_width"));
      if (v >= 280 && v <= 720) return v;
    } catch {
      // ignore
    }
    return 410;
  });
  const [resizingCol, setResizingCol] = useState<"left" | "right" | null>(null);

  const startColResize = (side: "left" | "right") => (e: React.MouseEvent) => {
    e.preventDefault();
    setResizingCol(side);
    document.body.style.userSelect = "none";
    document.body.style.cursor = "col-resize";

    const startX = e.clientX;
    const initLeft = leftWidth;
    const initRight = rightWidth;
    const minCenter = 300;

    const onMove = (ev: MouseEvent) => {
      const dx = ev.clientX - startX;
      const totalW = window.innerWidth;
      if (side === "left") {
        const maxLeft = Math.min(460, totalW - initRight - minCenter);
        const next = Math.min(Math.max(180, initLeft + dx), Math.max(180, maxLeft));
        setLeftWidth(Math.round(next));
      } else {
        const maxRight = Math.min(720, totalW - initLeft - minCenter);
        const next = Math.min(Math.max(280, initRight - dx), Math.max(280, maxRight));
        setRightWidth(Math.round(next));
      }
    };

    const onUp = () => {
      setResizingCol(null);
      document.body.style.userSelect = "";
      document.body.style.cursor = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      if (side === "left") {
        setLeftWidth((cur) => {
          try {
            localStorage.setItem("ensp_left_width", String(cur));
          } catch {
            // ignore
          }
          return cur;
        });
      } else {
        setRightWidth((cur) => {
          try {
            localStorage.setItem("ensp_right_width", String(cur));
          } catch {
            // ignore
          }
          return cur;
        });
      }
    };

    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const agentWsRef = useRef<WebSocket | null>(null);
  const activeAssistantIdRef = useRef<string | null>(null);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 3200);
  }, []);

  const refreshProjects = useCallback(async () => {
    try {
      const res = await api.getProjects();
      setProjects(res.projects || []);
    } catch {
      // ignore
    }
  }, []);

  const refreshTopology = useCallback(async () => {
    try {
      const [topoRes, devRes] = await Promise.all([api.getTopology(), api.getDevices()]);
      setTopoName(topoRes.topo_name || "");
      setLinks(topoRes.links || []);
      setNotes(topoRes.positioned_notes || []);
      setDevices(devRes.devices);
      setSelectedId((prev) => {
        if (prev && devRes.devices.some((d) => d.id === prev)) return prev;
        const firstCli = devRes.devices.find((d) => d.cli_capable);
        return firstCli ? firstCli.id : null;
      });
      refreshProjects();
    } catch {
      // ignore transient error
    }
  }, [refreshProjects]);

  const refreshDevices = useCallback(async () => {
    try {
      const res = await api.getDevices();
      setDevices(res.devices);
      setSelectedId((prev) => {
        if (prev && res.devices.some((d) => d.id === prev)) return prev;
        const firstCli = res.devices.find((d) => d.cli_capable);
        return firstCli ? firstCli.id : null;
      });
    } catch {
      // ignore transient error
    }
  }, []);

  const runUpdateCheck = useCallback(
    async (silent = false) => {
      setCheckingUpdate(true);
      try {
        const [res, refreshedInfo] = await Promise.all([
          api.checkUpdate(),
          silent ? Promise.resolve(null) : api.getAppInfo(true).catch(() => null),
        ]);
        if (refreshedInfo) setAppInfo(refreshedInfo);
        setUpdateInfo(res);
        if (res.has_update) {
          notify(`发现新版本 v${res.latest_version}，可在左下角查看并下载`);
        } else if (!silent) {
          notify(res.checked ? `当前已是最新版本 (v${res.current_version})` : `检查更新失败: ${res.error || "网络异常"}`);
        }
      } catch (e) {
        if (!silent) {
          notify(`检查更新失败: ${(e as Error).message}`);
        }
      } finally {
        setCheckingUpdate(false);
      }
    },
    [notify]
  );

  useEffect(() => {
    refreshTopology();
    api.getLLMSettings().then((s) => {
      setLlmSettings(s);
      setAutoApprove(s.auto_approve_config);
      let dismissed = false;
      try {
        dismissed = localStorage.getItem("ensp_onboarding_dismissed") === "1";
      } catch {
        // ignore
      }
      if (!s.has_api_key && !dismissed) {
        setOnboardingOpen(true);
      }
    }).catch(() => {});
    api.getAppInfo().then((info) => setAppInfo(info)).catch(() => {});
    api.getPromptTemplates().then((res) => setPromptTemplates(res.templates || [])).catch(() => {});
    const timer = setTimeout(() => {
      runUpdateCheck(true);
    }, 1500);
    return () => clearTimeout(timer);
  }, [refreshTopology, runUpdateCheck]);

  // Periodically refresh device status while running AI
  useEffect(() => {
    const timer = setInterval(() => {
      refreshDevices();
    }, running ? 1500 : 5000);
    return () => clearInterval(timer);
  }, [running, refreshDevices]);

  // Persistent Agent WebSocket with automatic reconnect
  useEffect(() => {
    const sessionId = `sess-${Math.random().toString(36).slice(2, 10)}`;
    let disposed = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let needsTurnBreak = false;

    const connectWs = () => {
      if (disposed) return;
      const ws = new WebSocket(wsUrl(`/ws/agent/${sessionId}`));
      agentWsRef.current = ws;

      ws.onmessage = (evt) => {
        try {
          const ev = JSON.parse(evt.data);
          const curId = activeAssistantIdRef.current;

          if (ev.type === "sessions") {
            if (Array.isArray(ev.sessions)) {
              setChatSessions(ev.sessions);
            }
            if (ev.active_session_id) {
              setActiveChatSessionId(ev.active_session_id);
            }
            if (ev.replace && Array.isArray(ev.messages)) {
              const restored = ev.messages.map(
                (m: { role: "user" | "assistant"; content: string }, i: number) => ({
                  id: `hist-${ev.active_session_id || "s"}-${i}-${Date.now()}`,
                  role: m.role,
                  content: m.content,
                })
              );
              setMessages(restored);
              setTelemetry(null);
            }
          } else if (ev.type === "history" && Array.isArray(ev.messages)) {
            const restored = ev.messages.map(
              (m: { role: "user" | "assistant"; content: string }, i: number) => ({
                id: `hist-${i}-${Date.now()}`,
                role: m.role,
                content: m.content,
              })
            );
            if (ev.replace) {
              setMessages(restored);
            } else {
              setMessages((prev) => (prev.length > 0 ? prev : restored));
            }
          } else if (ev.type === "compacted") {
            setCompacting(false);
            if (ev.summary) {
              setMessages([
                {
                  id: `compact-${Date.now()}`,
                  role: "assistant",
                  content: `**[已压缩历史上下文摘要]**\n\n${ev.summary}`,
                },
              ]);
              notify(`上下文已压缩：${ev.before_tokens} → ${ev.after_tokens} tokens`);
            }
          } else if (ev.type === "token" && curId) {
            const sep = needsTurnBreak ? "\n\n" : "";
            needsTurnBreak = false;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === curId
                  ? { ...m, content: (m.content ? m.content + sep : "") + ev.data }
                  : m
              )
            );
          } else if (ev.type === "status" && curId) {
            setMessages((prev) =>
              prev.map((m) => (m.id === curId ? { ...m, statusText: ev.message } : m))
            );
          } else if (ev.type === "tool_start" && curId) {
            needsTurnBreak = true;
            const toolLabels: Record<string, string> = {
              get_topology: "正在读取拓扑结构与画布标注...",
              get_device_config: `正在读取指定设备配置 (${Array.isArray(ev.args?.device_names) ? ev.args.device_names.join(", ") : ""})...`,
              get_all_configs: "正在读取全部已连接设备配置...",
              run_display_command: `正在查询 ${ev.args?.device_name || ""} (${ev.args?.command || ""})...`,
              apply_config_commands: `正在向 ${ev.args?.device_name || ""} 下发配置...`,
              save_device_config: `正在保存 ${ev.args?.device_name || ""} 配置...`,
              ping_from_device: `正在从 ${ev.args?.device_name || ""} 测试 ping ${ev.args?.target_ip || ""}...`,
            };
            const label = toolLabels[ev.tool] || `正在调用工具 ${ev.tool}...`;
            setMessages((prev) =>
              prev.map((m) => (m.id === curId ? { ...m, statusText: label } : m))
            );
          } else if (ev.type === "cmd_progress" && curId) {
            setDevices((devs) => {
              const target = devs.find((d) => d.name.toLowerCase() === String(ev.device).toLowerCase());
              if (target) setSelectedId(target.id);
              return devs;
            });
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== curId) return m;
                const cmds = [...(m.commands || [])];
                const lastIdx = cmds.length - 1;
                if (
                  ev.status !== "running" &&
                  lastIdx >= 0 &&
                  cmds[lastIdx].device === ev.device &&
                  cmds[lastIdx].command === ev.command &&
                  cmds[lastIdx].status === "running"
                ) {
                  cmds[lastIdx] = {
                    device: ev.device,
                    command: ev.command,
                    status: ev.status,
                    error: ev.error,
                    duration_ms: ev.duration_ms,
                  };
                } else {
                  cmds.push({
                    device: ev.device,
                    command: ev.command,
                    status: ev.status,
                    error: ev.error,
                    duration_ms: ev.duration_ms,
                  });
                }
                return { ...m, commands: cmds };
              })
            );
          } else if (ev.type === "device_done" && curId) {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === curId
                  ? { ...m, devicesDone: { ...(m.devicesDone || {}), [ev.device]: true } }
                  : m
              )
            );
            refreshDevices();
          } else if (ev.type === "approval_required") {
            if (curId) {
              setMessages((prev) =>
                prev.map((m) => (m.id === curId ? { ...m, statusText: "等待人工审批确认..." } : m))
              );
            }
            setPendingApproval({
              plan_id: ev.plan_id,
              device: ev.device,
              commands: ev.commands,
              reason: ev.reason,
              dangerous: ev.dangerous,
            });
          } else if (ev.type === "usage") {
            setTelemetry({
              turn_prompt_tokens: ev.turn_prompt_tokens ?? 0,
              turn_completion_tokens: ev.turn_completion_tokens ?? 0,
              session_prompt_tokens: ev.session_prompt_tokens ?? 0,
              session_completion_tokens: ev.session_completion_tokens ?? 0,
              session_total_tokens: ev.session_total_tokens ?? 0,
              context_tokens: ev.context_tokens ?? 0,
              context_limit: ev.context_limit ?? 128000,
              speed_tps: ev.speed_tps ?? 0,
              ttft_ms: ev.ttft_ms ?? null,
              elapsed_s: ev.elapsed_s ?? 0,
              estimated: Boolean(ev.estimated),
            });
          } else if (ev.type === "done") {
            needsTurnBreak = false;
            setRunning(false);
            setPendingApproval(null);
            if (curId) {
              setMessages((prev) =>
                prev.map((m) => (m.id === curId ? { ...m, statusText: undefined } : m))
              );
            }
            activeAssistantIdRef.current = null;
            refreshDevices();
          } else if (ev.type === "stopped") {
            needsTurnBreak = false;
            setRunning(false);
            setPendingApproval(null);
            if (curId) {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === curId
                    ? { ...m, statusText: undefined, content: m.content + "\n\n*(已手动停止)*" }
                    : m
                )
              );
            }
            activeAssistantIdRef.current = null;
            refreshDevices();
          } else if (ev.type === "error") {
            needsTurnBreak = false;
            setRunning(false);
            setCompacting(false);
            setPendingApproval(null);
            setMessages((prev) => [
              ...prev.filter((m) => !(m.id === curId && !m.content && !(m.commands?.length))),
              {
                id: `err-${Date.now()}`,
                role: "system",
                content: `执行出错：${ev.message}`,
              },
            ]);
            activeAssistantIdRef.current = null;
          }
        } catch {
          // ignore
        }
      };

      ws.onclose = () => {
        if (!disposed) {
          reconnectTimer = setTimeout(connectWs, 1500);
        }
      };
    };

    connectWs();
    return () => {
      disposed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      agentWsRef.current?.close();
    };
  }, [refreshDevices]);

  const syncAgentTopo = (nextTopoName: string) => {
    setTelemetry(null);
    if (agentWsRef.current && agentWsRef.current.readyState === WebSocket.OPEN) {
      agentWsRef.current.send(JSON.stringify({ type: "switch_topo", topo_name: nextTopoName }));
    }
  };

  const handleUploadTopo = async (file: File) => {
    setLoadingAction("upload");
    try {
      const res = await api.uploadTopo(file);
      setTopoName(res.topo_name);
      setDevices(res.devices);
      setLinks(res.links || []);
      setNotes(res.positioned_notes || []);
      setLiveState(null);
      const firstCli = res.devices.find((d) => d.cli_capable);
      setSelectedId(firstCli ? firstCli.id : null);
      syncAgentTopo(res.topo_name);
      refreshProjects();
      notify(`已导入拓扑「${res.topo_name}」：${res.cli_device_count} 台可配置设备，${res.link_count} 条链路`);
    } catch (e) {
      notify(`导入失败: ${(e as Error).message}`);
    } finally {
      setLoadingAction(null);
    }
  };

  const handleSwitchProject = async (slug: string) => {
    if (!slug) return;
    setLoadingAction("project");
    try {
      const res = await api.activateProject(slug);
      setTopoName(res.topo_name);
      setDevices(res.devices);
      setLinks(res.links || []);
      setNotes(res.positioned_notes || []);
      setLiveState(null);
      const firstCli = res.devices.find((d) => d.cli_capable);
      setSelectedId(firstCli ? firstCli.id : null);
      syncAgentTopo(res.topo_name);
      refreshProjects();
      notify(`已切换至项目「${res.topo_name}」（已加载专属对话历史与快照）`);
    } catch (e) {
      notify(`切换项目失败: ${(e as Error).message}`);
    } finally {
      setLoadingAction(null);
    }
  };

  const handleDeleteProject = async (slug: string) => {
    try {
      await api.deleteProject(slug);
      const res = await api.getProjects();
      setProjects(res.projects || []);
      if (res.projects && res.projects.length > 0) {
        await handleSwitchProject(res.projects[0].slug);
        notify("已移除该项目历史记录");
      } else {
        setTopoName("");
        setDevices([]);
        setLinks([]);
        setNotes([]);
        setLiveState(null);
        setSelectedId(null);
        setMessages([]);
        setTelemetry(null);
        syncAgentTopo("");
        notify("已删除最后一个项目，工作台已清空");
      }
    } catch (e) {
      notify(`删除失败: ${(e as Error).message}`);
    }
  };

  const handleRefreshLiveState = async () => {
    setRefreshingState(true);
    try {
      const st = await api.refreshLiveState();
      setLiveState(st);
      notify(`已刷新 ${st.collected_count} 台设备的实时接口、IP 与 STP 状态`);
    } catch (e) {
      notify(`刷新现网状态失败: ${(e as Error).message}`);
    } finally {
      setRefreshingState(false);
    }
  };

  const handleSwitchProfile = async (profileId: string) => {
    try {
      const updated = await api.activateProfile(profileId);
      setLlmSettings(updated);
      notify(`已切换模型方案：${updated.model}`);
    } catch (e) {
      notify(`切换失败: ${(e as Error).message}`);
    }
  };

  const handleCompactChat = () => {
    const ws = agentWsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    setCompacting(true);
    ws.send(JSON.stringify({ type: "compact" }));
  };

  const handleExportReport = () => {
    window.open("/api/topology/export-report", "_blank");
    notify("正在生成并下载 Markdown 实验报告...");
  };

  const handleConnectAll = async () => {
    setLoadingAction("connect-all");
    try {
      const res = await api.connectAll();
      const okCount = res.results.filter((r) => r.connected).length;
      await refreshDevices();
      notify(`批量连接完成：${okCount}/${res.results.length} 台设备已连接`);
    } catch (e) {
      notify(`连接失败: ${(e as Error).message}`);
    } finally {
      setLoadingAction(null);
    }
  };

  const handleSaveAllDevices = async () => {
    setLoadingAction("save-all");
    try {
      const res = await api.saveAllDevices();
      notify(`全网保存完成：${res.ok_count}/${res.total} 台设备已持久化配置`);
    } catch (e) {
      notify(`全网保存失败: ${(e as Error).message}`);
    } finally {
      setLoadingAction(null);
    }
  };

  const handleExportConfigs = () => {
    window.open("/api/devices/export-configs", "_blank");
    notify("正在采集全部在线设备配置并打包 .cfg ZIP...");
  };

  const handleQuickDisplay = async (dev: DeviceInfo, command: string) => {
    try {
      notify(`正在 ${dev.name} 上执行 ${command}...`);
      const res = await api.quickDisplay(dev.id, command);
      if (res.has_error) {
        notify(`${dev.name} 执行提示异常: ${res.error_message || "请查看终端输出"}`);
      } else {
        notify(`${dev.name} 已完成 ${command}（结果已输出至下方终端）`);
      }
    } catch (e) {
      notify(`快捷诊断失败: ${(e as Error).message}`);
    }
  };

  const handleToggleConnect = async (dev: DeviceInfo) => {
    try {
      if (dev.connected) {
        await api.disconnectDevice(dev.id);
        notify(`已断开 ${dev.name}`);
      } else {
        await api.connectDevice(dev.id);
        setSelectedId(dev.id);
        notify(`已连接 ${dev.name}`);
      }
      await refreshDevices();
    } catch (e) {
      notify(`${dev.name} 连接失败: ${(e as Error).message}`);
      await refreshDevices();
    }
  };

  const handleWakeupDevice = async (dev: DeviceInfo) => {
    try {
      notify(`正在唤醒并重连 ${dev.name}...`);
      await api.wakeupDevice(dev.id, true);
      await refreshDevices();
      notify(`${dev.name} Console 已唤醒就绪`);
    } catch (e) {
      notify(`${dev.name} 唤醒失败: ${(e as Error).message}`);
      await refreshDevices();
    }
  };

  const handleDeleteDevice = async (dev: DeviceInfo) => {
    await api.deleteDevice(dev.id);
    await refreshDevices();
  };

  const handleCollectConfig = async (dev: DeviceInfo) => {
    try {
      const res = await api.collectDeviceConfig(dev.id);
      notify(`已采集 ${dev.name} 配置并生成快照（${res.snapshot.line_count} 行）`);
    } catch (e) {
      notify(`采集失败: ${(e as Error).message}`);
    }
  };

  const handleSendChat = (prompt: string, images: string[]) => {
    const ws = agentWsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      notify("AI 服务连接尚未就绪，请稍候重试");
      return;
    }
    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      role: "user",
      content: prompt,
      images,
    };
    const asstId = `a-${Date.now() + 1}`;
    const asstMsg: ChatMessage = {
      id: asstId,
      role: "assistant",
      content: "",
      commands: [],
      devicesDone: {},
      statusText: "正在调度 AI 分析...",
    };
    activeAssistantIdRef.current = asstId;
    setMessages((prev) => [...prev, userMsg, asstMsg]);
    setRunning(true);
    ws.send(
      JSON.stringify({
        type: "chat",
        prompt,
        mode,
        images,
        auto_approve: autoApprove,
      })
    );
  };

  const handleStopChat = () => {
    agentWsRef.current?.send(JSON.stringify({ type: "stop" }));
  };

  const handleClearChat = () => {
    setMessages([]);
    setTelemetry(null);
    agentWsRef.current?.send(JSON.stringify({ type: "clear" }));
  };

  const handleInvalidateCache = async () => {
    try {
      await api.invalidateConfigCache();
      if (agentWsRef.current && agentWsRef.current.readyState === WebSocket.OPEN) {
        agentWsRef.current.send(JSON.stringify({ type: "invalidate_cache" }));
      }
      notify("已清空设备配置缓存，下次对话将重新抓取 eNSP 最新配置");
    } catch (e) {
      notify(`刷新缓存失败: ${(e as Error).message}`);
    }
  };

  const handleNewChatSession = () => {
    if (running) return;
    agentWsRef.current?.send(JSON.stringify({ type: "new_session" }));
  };

  const handleSwitchChatSession = (sid: string) => {
    if (running || !sid) return;
    agentWsRef.current?.send(JSON.stringify({ type: "switch_session", session_id: sid }));
  };

  const handleRenameChatSession = (sid: string, title: string) => {
    if (!sid || !title.trim()) return;
    agentWsRef.current?.send(JSON.stringify({ type: "rename_session", session_id: sid, title: title.trim() }));
  };

  const handleDeleteChatSession = (sid: string) => {
    if (running || !sid) return;
    agentWsRef.current?.send(JSON.stringify({ type: "delete_session", session_id: sid }));
  };

  const handleApprove = (planId: string, approved: boolean, editedCommands?: string[]) => {
    agentWsRef.current?.send(
      JSON.stringify({ type: "approve", plan_id: planId, approved, commands: editedCommands })
    );
    setPendingApproval(null);
  };

  const selectedDevice = devices.find((d) => d.id === selectedId) || null;

  return (
    <div className="h-screen w-screen flex bg-[#0f172a] text-slate-100 overflow-hidden relative">
      <DeviceSidebar
        width={leftWidth}
        topoName={topoName}
        projects={projects}
        devices={devices}
        selectedId={selectedId}
        loadingAction={loadingAction}
        appInfo={appInfo}
        updateInfo={updateInfo}
        checkingUpdate={checkingUpdate}
        onSelect={setSelectedId}
        onSwitchProject={handleSwitchProject}
        onDeleteProject={handleDeleteProject}
        onUploadTopo={handleUploadTopo}
        onOpenAddModal={() => setAddModalOpen(true)}
        onOpenPortScan={() => setPortScanOpen(true)}
        onOpenAboutUpdate={() => {
          setAboutOpen(true);
          if (!updateInfo && !checkingUpdate) {
            runUpdateCheck(true);
          }
        }}
        onConnectAll={handleConnectAll}
        onSaveAll={handleSaveAllDevices}
        onExportConfigs={handleExportConfigs}
        onToggleConnect={handleToggleConnect}
        onDelete={handleDeleteDevice}
      />

      {/* Left ↔ Center Resize Divider */}
      <div
        onMouseDown={startColResize("left")}
        onDoubleClick={() => {
          setLeftWidth(248);
          try {
            localStorage.setItem("ensp_left_width", "248");
          } catch {
            // ignore
          }
        }}
        title="左右拖拽调整设备栏宽度（双击恢复默认）"
        className={`w-1.5 shrink-0 cursor-col-resize flex items-center justify-center transition-colors ${
          resizingCol === "left" ? "bg-blue-500/80" : "bg-slate-800 hover:bg-blue-500/60"
        }`}
      >
        <div className="h-10 w-0.5 rounded-full bg-slate-500/70" />
      </div>

      <TerminalPane
        viewMode={viewMode}
        onViewModeChange={setViewMode}
        topoName={topoName}
        devices={devices}
        links={links}
        notes={notes}
        liveState={liveState}
        refreshingState={refreshingState}
        onRefreshLiveState={handleRefreshLiveState}
        onOpenAudit={() => setAuditOpen(true)}
        device={selectedDevice}
        onSelectDevice={setSelectedId}
        onConnect={handleToggleConnect}
        onWakeup={handleWakeupDevice}
        onQuickDisplay={handleQuickDisplay}
        onCollectConfig={handleCollectConfig}
        onOpenSnapshots={(dev) => setSnapshotDevice(dev)}
      />

      {/* Center ↔ Right Resize Divider */}
      <div
        onMouseDown={startColResize("right")}
        onDoubleClick={() => {
          setRightWidth(410);
          try {
            localStorage.setItem("ensp_right_width", "410");
          } catch {
            // ignore
          }
        }}
        title="左右拖拽调整 AI 助手宽度（双击恢复默认）"
        className={`w-1.5 shrink-0 cursor-col-resize flex items-center justify-center transition-colors ${
          resizingCol === "right" ? "bg-blue-500/80" : "bg-slate-800 hover:bg-blue-500/60"
        }`}
      >
        <div className="h-10 w-0.5 rounded-full bg-slate-500/70" />
      </div>

      <AiAssistant
        width={rightWidth}
        sessions={chatSessions}
        activeSessionId={activeChatSessionId}
        messages={messages}
        mode={mode}
        running={running}
        compacting={compacting}
        autoApprove={autoApprove}
        llmSettings={llmSettings}
        telemetry={telemetry}
        pendingApproval={pendingApproval}
        promptTemplates={promptTemplates}
        onOpenTemplateManager={() => setTemplateModalOpen(true)}
        onModeChange={setMode}
        onAutoApproveChange={setAutoApprove}
        onSwitchProfile={handleSwitchProfile}
        onNewSession={handleNewChatSession}
        onSwitchSession={handleSwitchChatSession}
        onRenameSession={handleRenameChatSession}
        onDeleteSession={handleDeleteChatSession}
        onSend={handleSendChat}
        onStop={handleStopChat}
        onClear={handleClearChat}
        onCompact={handleCompactChat}
        onInvalidateCache={handleInvalidateCache}
        onExportReport={handleExportReport}
        onApprove={handleApprove}
        onOpenSettings={() => setSettingsOpen(true)}
        prefillPrompt={prefillPrompt}
      />

      {/* Toast Notification */}
      {toast && (
        <div className="fixed bottom-4 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-lg bg-slate-800/95 border border-slate-600 text-xs text-slate-100 shadow-xl">
          {toast}
        </div>
      )}

      <SettingsModal
        open={settingsOpen}
        settings={llmSettings}
        appInfo={appInfo}
        onClose={() => setSettingsOpen(false)}
        onSaved={(s) => {
          setLlmSettings(s);
          notify("大模型配置已保存");
        }}
      />

      <AddDeviceModal
        open={addModalOpen}
        onClose={() => setAddModalOpen(false)}
        onAdded={() => {
          refreshDevices();
          notify("已添加设备");
        }}
      />

      <SnapshotModal
        device={snapshotDevice}
        onClose={() => setSnapshotDevice(null)}
        onRolledBack={(msg) => {
          notify(msg);
          refreshDevices();
        }}
      />

      <PortScanModal
        open={portScanOpen}
        onClose={() => setPortScanOpen(false)}
        onUpdated={() => {
          refreshTopology();
          notify("已更新设备端口号");
        }}
      />

      <AuditModal
        open={auditOpen}
        onClose={() => setAuditOpen(false)}
        onLiveStateUpdated={(st) => setLiveState(st)}
        onSendIssuesToAi={(prompt) => {
          setPrefillPrompt({ id: Date.now(), text: prompt });
          notify("已将验收异常填入 AI 输入框，确认后可发送排障");
        }}
      />

      <AboutUpdateModal
        open={aboutOpen}
        appInfo={appInfo}
        updateInfo={updateInfo}
        checking={checkingUpdate}
        onCheckUpdate={() => runUpdateCheck(false)}
        onOpenOnboarding={() => {
          setAboutOpen(false);
          setOnboardingOpen(true);
        }}
        onClose={() => setAboutOpen(false)}
      />

      <OnboardingModal
        open={onboardingOpen}
        settings={llmSettings}
        appInfo={appInfo}
        onCompleted={(s) => {
          setLlmSettings(s);
          setOnboardingOpen(false);
          try {
            localStorage.setItem("ensp_onboarding_dismissed", "1");
          } catch {
            // ignore
          }
          notify("初始化配置已保存，现在可以上传 .topo 开始实验！");
        }}
        onSkip={() => {
          setOnboardingOpen(false);
          try {
            localStorage.setItem("ensp_onboarding_dismissed", "1");
          } catch {
            // ignore
          }
        }}
      />

      <PromptTemplateModal
        open={templateModalOpen}
        templates={promptTemplates}
        onUpdated={(tpls) => {
          setPromptTemplates(tpls);
          notify("实验提示词模板已更新");
        }}
        onApplyTemplate={(text) => {
          setPrefillPrompt({ id: Date.now(), text });
        }}
        onClose={() => setTemplateModalOpen(false)}
      />
    </div>
  );
}
