export type DeviceRole = "switch" | "router" | "firewall" | "ac" | "pc" | "cloud" | "other";

export interface DeviceInfo {
  id: string;
  name: string;
  model: string;
  role: DeviceRole;
  host: string;
  port: number;
  cli_capable: boolean;
  username?: string;
  password?: string;
  x?: number;
  y?: number;
  annotations: string[];
  connected: boolean;
  busy_by_ai: boolean;
  current_view: string;
  last_error: string | null;
}

export interface CanvasNote {
  text: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface LinkInfo {
  src_device: string;
  src_interface: string;
  dst_device: string;
  dst_interface: string;
}

export interface TopologyData {
  topo_name: string;
  devices: DeviceInfo[];
  links: LinkInfo[];
  positioned_notes: CanvasNote[];
}

export interface LiveInterfaceState {
  phy?: "up" | "down";
  proto?: "up" | "down";
  ip?: string;
  stp_role?: string;
  stp_state?: string;
  vlans?: number[];
}

export interface LiveDeviceState {
  connected: boolean;
  sysname?: string;
  stp_is_root?: boolean;
  vlanifs?: Array<{ name: string; ip: string; status: string }>;
  interfaces: Record<string, LiveInterfaceState>;
}

export interface LiveTopologyState {
  devices: Record<string, LiveDeviceState>;
  collected_count: number;
}

export interface PortScanResult {
  range: [number, number];
  open_ports: number[];
  matched: Array<{ port: number; device: string }>;
  unassigned_ports: number[];
  missing_devices: Array<{ id: string; name: string; expected_port: number; connected: boolean }>;
}

export interface LLMProfile {
  id: string;
  name: string;
  base_url: string;
  model: string;
  temperature: number;
  max_agent_turns: number;
  context_limit: number;
  has_api_key: boolean;
  api_key_masked: string;
}

export interface LLMSettings {
  base_url: string;
  model: string;
  temperature: number;
  max_agent_turns: number;
  context_limit: number;
  auto_approve_config: boolean;
  system_prompt: string;
  default_system_prompt: string;
  has_api_key: boolean;
  api_key_masked: string;
  active_profile_id: string;
  profiles: LLMProfile[];
}

export interface RemoteModelInfo {
  id: string;
  context_limit: number;
  owned_by?: string;
}

export interface AppInfo {
  name: string;
  version: string;
  author: string;
  github_repo: string;
  github_url: string;
  releases_url: string;
  api_invite_url?: string;
  api_invite_title?: string;
  api_invite_button?: string;
  announcement?: string;
}

export interface UpdateCheckResult {
  checked: boolean;
  current_version: string;
  latest_version: string;
  has_update: boolean;
  release_name: string;
  release_notes: string;
  release_url: string;
  download_url: string;
  published_at: string;
  error: string | null;
}

export interface SnapshotMeta {
  id: string;
  device_id: string;
  device_name: string;
  timestamp: string;
  label: string;
  line_count: number;
}

export interface CommandProgressItem {
  device: string;
  command: string;
  status: "running" | "ok" | "error";
  error?: string | null;
  duration_ms?: number;
}

export interface ApprovalRequest {
  plan_id: string;
  device: string;
  commands: string[];
  reason: string;
  dangerous: boolean;
}

export interface TokenTelemetry {
  turn_prompt_tokens: number;
  turn_completion_tokens: number;
  session_prompt_tokens: number;
  session_completion_tokens: number;
  session_total_tokens: number;
  context_tokens: number;
  context_limit: number;
  speed_tps: number;
  ttft_ms: number | null;
  elapsed_s: number;
  estimated: boolean;
}

export interface SavedProject {
  slug: string;
  topo_name: string;
  updated_at: string;
  device_count: number;
  cli_device_count: number;
  link_count: number;
}

export interface NetworkAuditReport {
  topo_name: string;
  connected_devices: number;
  l3_endpoint_count: number;
  include_loopback?: boolean;
  custom_targets?: string[];
  score: number;
  total_checks: number;
  passed_checks: number;
  link_checks: Array<{
    src_device: string;
    src_interface: string;
    src_status: string;
    dst_device: string;
    dst_interface: string;
    dst_status: string;
    ok: boolean;
  }>;
  ping_matrix: Array<{
    src_device: string;
    src_ip: string;
    src_interface: string;
    dst_device: string;
    dst_ip: string;
    dst_interface: string;
    reachable: boolean;
    loss_pct: number;
    avg_ms: number | null;
  }>;
  routing: Record<
    string,
    {
      ospf_full_peers?: number;
      bgp_established_peers?: number;
      vrrp_groups?: Array<{ interface: string; vrid: string; state: string }>;
      routes_summary?: Record<string, { total: number; active: number }>;
    }
  >;
  issues: string[];
  live_state?: LiveTopologyState;
}

export interface PromptTemplateItem {
  id: string;
  label: string;
  desc: string;
  prompt: string;
  builtin: boolean;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  images?: string[];
  commands?: CommandProgressItem[];
  devicesDone?: Record<string, boolean>;
  statusText?: string;
}

export interface ChatSessionSummary {
  id: string;
  title: string;
  message_count: number;
  updated_at: string;
}
