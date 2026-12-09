import type {
  AppInfo,
  CanvasNote,
  DeviceInfo,
  DeviceRole,
  LinkInfo,
  LiveTopologyState,
  LLMSettings,
  NetworkAuditReport,
  PortScanResult,
  PromptTemplateItem,
  RemoteModelInfo,
  SavedProject,
  SnapshotMeta,
  TopologyData,
  UpdateCheckResult,
} from "./types";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      detail = data.detail || detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return res.json();
}

export function wsUrl(path: string): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${path}`;
}

export const api = {
  getTopology: () => req<TopologyData>("/api/topology"),

  refreshLiveState: () =>
    req<LiveTopologyState>("/api/topology/refresh-state", { method: "POST" }),

  runNetworkAudit: (payload?: { include_loopback?: boolean; custom_targets?: string[] }) =>
    req<NetworkAuditReport>("/api/topology/audit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        include_loopback: payload?.include_loopback ?? false,
        custom_targets: payload?.custom_targets ?? [],
      }),
    }),

  getProjects: () =>
    req<{ active_topo: string; projects: SavedProject[] }>("/api/topology/projects"),

  activateProject: (slug: string) =>
    req<{
      topo_name: string;
      devices: DeviceInfo[];
      links: LinkInfo[];
      positioned_notes: CanvasNote[];
      device_count: number;
      cli_device_count: number;
      link_count: number;
    }>(`/api/topology/projects/${encodeURIComponent(slug)}/activate`, { method: "POST" }),

  deleteProject: (slug: string) =>
    req<{ deleted: boolean }>(`/api/topology/projects/${encodeURIComponent(slug)}`, { method: "DELETE" }),

  getDevices: () => req<{ devices: DeviceInfo[] }>("/api/devices"),

  scanPorts: () => req<PortScanResult>("/api/devices/scan-ports"),

  uploadTopo: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<{
      topo_name: string;
      devices: DeviceInfo[];
      links: LinkInfo[];
      positioned_notes: CanvasNote[];
      device_count: number;
      cli_device_count: number;
      link_count: number;
    }>("/api/topology/upload", { method: "POST", body: fd });
  },

  addDevice: (payload: {
    name: string;
    model: string;
    role: DeviceRole;
    host: string;
    port: number;
    cli_capable: boolean;
    username?: string;
    password?: string;
  }) =>
    req<DeviceInfo>("/api/devices", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  updateDevice: (id: string, payload: Partial<Pick<DeviceInfo, "name" | "host" | "port" | "model">>) =>
    req<DeviceInfo>(`/api/devices/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteDevice: (id: string) => req<{ deleted: boolean }>(`/api/devices/${id}`, { method: "DELETE" }),

  connectDevice: (id: string) => req<DeviceInfo>(`/api/devices/${id}/connect`, { method: "POST" }),

  wakeupDevice: (id: string, forceReconnect = true) =>
    req<DeviceInfo>(`/api/devices/${id}/wakeup?force_reconnect=${forceReconnect ? "true" : "false"}`, {
      method: "POST",
    }),

  disconnectDevice: (id: string) => req<DeviceInfo>(`/api/devices/${id}/disconnect`, { method: "POST" }),

  connectAll: () =>
    req<{ results: Array<{ id: string; name: string; connected: boolean; error: string | null }> }>(
      "/api/devices/connect-all",
      { method: "POST" }
    ),

  saveAllDevices: () =>
    req<{
      total: number;
      ok_count: number;
      results: Array<{ id: string; name: string; ok: boolean; error: string | null; duration_ms: number }>;
    }>("/api/devices/save-all", { method: "POST" }),

  quickDisplay: (id: string, command: string) =>
    req<{ device: string; command: string; raw_output: string; has_error: boolean; error_message?: string | null }>(
      `/api/devices/${id}/quick-display`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command }),
      }
    ),

  collectDeviceConfig: (id: string) =>
    req<{ device: string; snapshot: SnapshotMeta; config: string }>(`/api/devices/${id}/config`),

  invalidateConfigCache: () =>
    req<{ cleared: boolean; invalidated_count: number }>("/api/devices/invalidate-cache", { method: "POST" }),

  getSnapshots: (id: string) => req<{ device: string; snapshots: SnapshotMeta[] }>(`/api/devices/${id}/snapshots`),

  getSnapshotDiff: (fromId: string, toId: string) =>
    req<{ device_name: string; from_snapshot: string; to_snapshot: string; diff: string }>(
      `/api/devices/snapshots/diff/${encodeURIComponent(fromId)}/${encodeURIComponent(toId)}`
    ),

  rollbackDevice: (
    deviceId: string,
    snapshotId: string,
    payload: { dry_run: boolean; commands?: string[]; save_after?: boolean }
  ) =>
    req<{
      device: string;
      target_snapshot: string;
      dry_run: boolean;
      commands?: string[];
      executed?: number;
      has_error?: boolean;
      message?: string;
    }>(`/api/devices/${deviceId}/rollback/${encodeURIComponent(snapshotId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getLLMSettings: () => req<LLMSettings>("/api/settings/llm"),

  saveLLMSettings: (payload: {
    base_url: string;
    api_key?: string;
    model: string;
    temperature: number;
    max_agent_turns: number;
    context_limit?: number;
    auto_approve_config: boolean;
    system_prompt?: string;
  }) =>
    req<LLMSettings & { saved: boolean }>("/api/settings/llm", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  upsertProfile: (payload: {
    id?: string;
    name: string;
    base_url: string;
    api_key?: string;
    model: string;
    temperature: number;
    max_agent_turns: number;
    context_limit?: number;
    system_prompt?: string;
  }) =>
    req<LLMSettings & { saved: boolean }>("/api/settings/llm/profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  fetchModels: (payload: { base_url: string; api_key?: string; profile_id?: string }) =>
    req<{ count: number; models: RemoteModelInfo[] }>("/api/settings/llm/models", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  activateProfile: (profileId: string) =>
    req<LLMSettings & { activated: string }>(`/api/settings/llm/profiles/${encodeURIComponent(profileId)}/activate`, {
      method: "POST",
    }),

  deleteProfile: (profileId: string) =>
    req<LLMSettings & { deleted: boolean }>(`/api/settings/llm/profiles/${encodeURIComponent(profileId)}`, {
      method: "DELETE",
    }),

  getAppInfo: (refresh = false) =>
    req<AppInfo>(refresh ? "/api/settings/app-info?refresh=true" : "/api/settings/app-info"),

  checkUpdate: () => req<UpdateCheckResult>("/api/settings/check-update"),

  getPromptTemplates: () => req<{ templates: PromptTemplateItem[] }>("/api/settings/templates"),

  upsertPromptTemplate: (payload: { id?: string; label: string; desc: string; prompt: string }) =>
    req<{ saved: boolean; templates: PromptTemplateItem[] }>("/api/settings/templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deletePromptTemplate: (id: string) =>
    req<{ deleted: boolean; templates: PromptTemplateItem[] }>(
      `/api/settings/templates/${encodeURIComponent(id)}`,
      { method: "DELETE" }
    ),
};
