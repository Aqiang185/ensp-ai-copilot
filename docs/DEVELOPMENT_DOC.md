# eNSP AI 网络自动化配置工具（eNSP AI Copilot）开发文档

> [!NOTE]
> 本文档旨在完整复现并工程化升级《eNSP 接入 AI 大模型，实现网络自动化配置》一文中的核心能力：通过解析 eNSP 拓扑、直连本地设备 Console Telnet，结合大模型 Tool Calling 与 VRP 状态机引擎，实现自然语言驱动的网络拓扑分析、配置生成、自动下发与闭环验证。

---

## 1. 项目定位与目标

### 1.1 核心目标
打造一款面向华为 **eNSP** 实验与教学场景的 AI 网络自动化配置工具，支持：
- **拓扑自动识别**：导入 eNSP `.topo` 文件，自动提取设备清单、端口互联关系、Console 端口映射及画布标注信息；同时支持手动添加/修改设备连接。
- **实时设备终端**：内置类似 SecureCRT 的多设备交互式 CLI 终端，支持人工随时查看回显或直接接管操作。
- **一键配置采集与诊断**：自动抓取全部在线设备的当前配置（`display current-configuration`），交给 AI 进行架构分析与安全/规范巡检。
- **AI 自动配置与闭环验证**：通过自然语言（可选附带拓扑截图）描述组网需求，由 AI 规划分设备配置方案、自动下发 VRP CLI 命令、处理交互式提示（如 `save` 时的 `[Y/N]`），并自动执行 `display` / `ping` 等校验命令确认生效。
- **高可扩展性**：底层引擎与界面解耦，既可作为 **Web / 桌面三栏应用** 使用，也可一键导出为 **MCP Server** 供外部 AI 客户端调用。

### 1.2 相对原文演示工具的关键改进
结合原文演示截图中的实际表现，本设计重点补齐以下工程短板：
1. **VRP 交互状态机**：精准识别 `<Huawei>`、`[Huawei]`、`[Y/N]`、`---- More ----` 等提示符，彻底避免 `save` 后未输入 `Y` 就误发后续命令导致报错的问题。
2. **逐条命令回显校验与自愈**：每下发一条命令即检测 VRP 报错特征（`Error:`、`Unrecognized command`、`^` 语法指针等），深度模式下可将错误上下文喂回 AI 自动修正重试。
3. **写锁与人工接管**：AI 批量下发时对目标设备会话加互斥锁，支持一键「停止」，停止后用户可立即在终端手工介入。
4. **配置快照与回滚**：下发前自动保存设备原始配置快照，支持查看配置前后 Diff 及一键生成回滚命令。

---

## 2. 系统总体架构

采用 **前后端分离 + 引擎解耦** 架构，默认以本地 Web 服务运行，可通过 `PyWebView` 封装为免浏览器的 Windows 桌面客户端。

```mermaid
flowchart LR
    subgraph UI["前端交互层 (React + xterm.js)"]
        DevPanel["左侧: 设备管理面板"]
        TermPanel["中间: xterm.js 命令终端"]
        AiPanel["右侧: AI 助手与执行进度"]
    end

    subgraph API["服务接口层 (FastAPI)"]
        RestAPI["REST API (拓扑/配置/模型设置)"]
        WsTerm["WebSocket (终端实时 I/O)"]
        WsAgent["WebSocket (AI 流式输出与进度)"]
    end

    subgraph Core["核心业务引擎 (Python asyncio)"]
        TopoParser["eNSP .topo XML 解析器"]
        SessionMgr["VRP Telnet 会话池与状态机"]
        AgentOrch["AI Agent 编排器 (简单/深度模式)"]
        SafetyGuard["安全护栏与配置快照管理"]
    end

    subgraph External["外部依赖"]
        ENSP["本地 eNSP 设备 (127.0.0.1:2000+)"]
        LLM["OpenAI 兼容大模型 API"]
    end

    DevPanel --> RestAPI
    TermPanel <--> WsTerm
    AiPanel <--> WsAgent

    RestAPI --> TopoParser
    RestAPI --> SessionMgr
    WsTerm <--> SessionMgr
    WsAgent <--> AgentOrch

    AgentOrch --> TopoParser
    AgentOrch --> SessionMgr
    AgentOrch --> SafetyGuard
    AgentOrch <--> LLM
    SessionMgr <--> ENSP
```

### 2.1 技术栈选型

| 层级 | 推荐技术 | 选型理由 |
| :--- | :--- | :--- |
| **后端语言与框架** | Python 3.11+ / FastAPI / Uvicorn | 异步 I/O 契合多设备 Telnet 并发与大模型流式响应；生态成熟。 |
| **Telnet 通信** | `telnetlib3` 或自研轻量 `asyncio` Telnet 客户端 | Python 3.13 已移除标准库 `telnetlib`，异步客户端能精准处理 IAC 协商与超时控制。 |
| **大模型 SDK** | `openai` Python SDK（OpenAI 兼容协议） | 一套代码兼容 OpenAI、DeepSeek、通义千问、Gemini、Claude 代理及本地 Ollama。 |
| **前端框架** | React 18 + TypeScript + Vite + TailwindCSS | 开发高效，深色主题与三栏布局易还原。 |
| **Web 终端组件** | `xterm.js` + `xterm-addon-fit` | 工业级终端渲染体验，支持 ANSI 控制符、复制粘贴与人工直接输入。 |
| **桌面化打包（可选）** | PyWebView / Electron | 复用同一套前后端代码，打包为单窗口 Windows 桌面应用。 |
| **数据存储** | SQLite + 本地 JSON/Markdown 快照 | 轻量免部署，用于保存会话记录、模型配置与设备历史配置快照。 |

---

## 3. 核心模块详细设计

### 3.1 模块一：eNSP 拓扑解析器 (`core/topo_parser.py`)

eNSP 保存的 `.topo` 文件本质为 XML 文档，解析器需要提取以下 4 类信息并输出标准化的拓扑图模型：

1. **设备清单 (`devices`)**
   - 解析设备 `id`、`name`（如 `LSW1`、`AR1`、`PC1`）、`model`/`type`（如 `S3700`、`S5700`、`AR2220`、`USG6000V`、`PC`）、`com_port`（如 `2002`、`2003`）。
   - **设备能力分类**：
     - `cli_capable = True`：交换机（S3700/S5700/CE）、路由器（AR/NE）、防火墙（USG）、AC 等开放 VRP Console 的设备。
     - `cli_capable = False`：虚拟 PC、Cloud、Hub、Server 等不支持 Telnet CLI 的节点（在左侧栏置灰或标注「仅拓扑节点」，防止误连 `127.0.0.1:2000`）。
2. **链路关系 (`links`)**
   - 解析 `<lines>` 中两端设备的 `src_device`、`src_interface`（如 `Ethernet0/0/1`）与 `dest_device`、`dest_interface`。
3. **画布标注 (`annotations`)**
   - 解析拓扑中的文本备注框（如 `一楼`、`IT部`、`10.1.1.1/24 VLAN 10`），结合坐标邻近算法关联到最近设备，显著提升 AI 理解实验意图的准确率。
4. **端口校验与手动覆写**
   - eNSP 在某些版本下可能动态偏移端口，界面需允许用户编辑任意设备的 `host`、`port`、`device_type`，并提供「一键探测端口连通性」功能。

**标准化拓扑 JSON 结构示例**：
```json
{
  "topo_name": "enterprise_vlan_lab",
  "devices": [
    {
      "id": "dev-1",
      "name": "LSW1",
      "model": "S3700",
      "role": "switch",
      "host": "127.0.0.1",
      "port": 2002,
      "cli_capable": true,
      "annotations": ["一楼"]
    },
    {
      "id": "dev-2",
      "name": "PC1",
      "model": "PC",
      "role": "pc",
      "host": "127.0.0.1",
      "port": 2000,
      "cli_capable": false,
      "annotations": ["IT", "10.1.1.1 VLAN 10"]
    }
  ],
  "links": [
    {
      "src_device": "PC1",
      "src_interface": "Ethernet0/0/1",
      "dst_device": "LSW1",
      "dst_interface": "Ethernet0/0/1"
    },
    {
      "src_device": "LSW1",
      "src_interface": "Ethernet0/0/5",
      "dst_device": "LSW2",
      "dst_interface": "Ethernet0/0/5"
    }
  ]
}
```

---

### 3.2 模块二：VRP Telnet 会话池与状态机 (`core/vrp_session.py`)

这是决定自动化稳定性的最关键模块。每台设备对应一个长连接 `VrpSession` 对象，内部维护 **异步读写通道 + 回显广播队列（供前端 `xterm.js` 实时展示）+ 命令执行互斥锁**。

#### 3.2.1 华为 VRP 状态机设计

```mermaid
stateDiagram-v2
    [*] --> Disconnected
    Disconnected --> Connecting: TCP Connect
    Connecting --> AuthRequired: Username / Password 提示
    Connecting --> UserView: 识别到 <DeviceName>
    AuthRequired --> UserView: 登录成功 (如 USG 默认凭据)
    UserView --> SystemView: system-view
    SystemView --> SubView: interface / vlan / ospf 等
    SubView --> SystemView: quit
    SubView --> UserView: return / Ctrl+Z
    SystemView --> UserView: quit / return
    UserView --> ConfirmPrompt: save 等触发 [Y/N]
    ConfirmPrompt --> UserView: 发送 Y 并确认完成
    UserView --> Paging: 识别到 ---- More ----
    Paging --> UserView: 发送空格翻页直至提示符
```

#### 3.2.2 关键协议与边界处理
- **IAC 协议过滤**：完整处理 Telnet `0xFF`（IAC）控制指令（`DO/DONT/WILL/WONT`），对回显流清洗不可见控制字节后再交给正则匹配器（前端 `xterm.js` 保留原始 ANSI 字节流）。
- **连接初始化序列**：
  1. 建立 TCP 连接后发送 `\r\n` 唤醒 Console；
  2. 检测是否处于启动日志刷屏阶段或需要按回车；
  3. 成功进入用户视图后，默认关闭当前会话分页：`screen-length 0 temporary`（若旧版设备不支持 `temporary`，回退至 `system-view` → `user-interface console 0` → `screen-length 0` → `return`）。
- **防误判提示符正则**：
  - 用户视图：`r"<[A-Za-z0-9_.\-]+>\s*$"`
  - 系统/子视图：`r"\[[A-Za-z0-9_.\-/~]+\]\s*$"`
  - 交互确认：`r"(\[Y/N\]|\[y/n\]|Continue\?|Are you sure.*?)\s*:?\s*$"`
  - 分页提示：`r"----\s*More\s*----"`
- **单条命令执行器 `execute_command(cmd, timeout=15)`**：
  - 加设备级 `asyncio.Lock`，避免 AI 与用户或并发任务交叉写入。
  - 发送 `cmd + "\r\n"`，实时流式推送回显至前端终端。
  - 若期间出现 `---- More ----`，自动发送空格 `" "`；若出现 `[Y/N]`，按调用方策略自动应答（如 `save` 自动答 `y`，高危操作则暂停等待确认）。
  - 返回结构化结果：`{ command, raw_output, view_after, has_error, error_message, duration_ms }`。
- **VRP 错误识别规则**：
  匹配 `Error:`、`Unrecognized command`、`Incomplete command`、`Too many parameters`、`Wrong parameter`、`^\s*\^`（错误位置指示符），精准上报给 AI。

---

### 3.3 模块三：AI Agent 编排引擎 (`core/agent.py`)

采用 **OpenAI Function Calling（Tool Calling）** 驱动，避免让模型只输出纯文本再脆弱正则提取。

#### 3.3.1 内置工具集（Tools Schema）

| 工具名 | 权限级别 | 功能描述 |
| :--- | :--- | :--- |
| `get_topology` | 只读 | 获取当前拓扑的设备列表、接口连线与画布标注。 |
| `get_all_configs` | 只读 | 批量采集所有已连接设备的 `display current-configuration`。 |
| `run_display_command` | 只读 | 在指定设备执行单条 `display ...` 诊断命令并返回回显。 |
| `apply_config_commands` | 写入 | 在指定设备按顺序下发一组 VRP 配置命令（自动先回退到合适视图或按序进入 `system-view`），返回逐条执行结果与报错明细。 |
| `save_device_config` | 写入 | 专用保存工具，执行 `save` 并自动完成 `[Y/N]` 与文件名确认流程。 |
| `ping_from_device` | 只读 | 在路由器或三层交换机上执行 `ping -c 3 <ip>` 验证连通性。 |

#### 3.3.2 双模式运行策略（简单模式 vs 深度模式）

1. **简单模式（Plan & Execute）**
   - 适合明确的常规实验（如 VLAN、Trunk、静态路由、DHCP、OSPF 基础配置）。
   - 流程：
     1. 汇总拓扑 JSON + 当前配置（+ 可选拓扑图片）发送给模型；
     2. 模型一次性输出「配置分析 + 分设备命令计划」；
     3. （可选开关：自动执行 / 人工点确认后执行）后端按设备依次调用 `apply_config_commands` 与 `save_device_config`；
     4. 执行默认校验命令（如 `display vlan` / `display ip interface brief`）并生成总结报告。
2. **深度模式（ReAct 自主闭环 Agent）**
   - 适合复杂排障、多协议联调（OSPF + NAT + ACL + VRRP + 防火墙策略）或未知设备型号场景。
   - 流程如下：

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as AI Agent (ReAct)
    participant S as VRP 会话池
    participant D as eNSP 设备

    U->>A: 输入组网/排障需求 (可附拓扑图)
    A->>S: get_topology() & get_all_configs()
    S->>D: display current-configuration
    D-->>S: 返回当前配置
    S-->>A: 拓扑 + 现状配置
    loop 最多 N 轮 (默认 12 轮)
        A->>S: apply_config_commands(device, cmds)
        S->>D: 逐条下发 VRP 命令
        D-->>S: 返回回显 (含成功/报错)
        S-->>A: 结构化执行结果
        alt 发现语法或接口报错
            A->>S: run_display_command(device, "display interface brief")
            S-->>A: 返回真实接口名并重新生成修正命令
        else 下发成功
            A->>S: run_display_command / ping_from_device
            S-->>A: 返回验证结果
        end
    end
    A->>S: save_device_config(all)
    A-->>U: 输出最终配置总结与验证结果
```

#### 3.3.3 提示词工程关键约束
- 强制要求模型遵守 **华为 VRP 语法**（区分 Cisco IOS 语法，如用 `display` 而非 `show`，用 `undo` 而非 `no`，用 `system-view` 而非 `configure terminal`）。
- 强制要求下发配置前以拓扑中实际接口名（`Ethernet0/0/x` vs `GigabitEthernet0/0/x`）为准，严禁凭空臆造端口。
- 明确告知模型：**虚拟 PC 的 IP/掩码/网关无法通过 Telnet 配置**，若实验涉及 PC 配置，需在最终回复中清晰列出需要用户在 eNSP PC 界面手工核对的 IP 清单。

---

### 3.4 模块四：安全护栏与配置快照 (`core/safety.py`)

- **命令分级拦截**：
  - **白名单只读**：`display ...`、`ping ...`、`tracert ...`（自动放行）。
  - **常规配置**：`vlan`、`interface`、`port`、`ip address`、`ospf`、`acl` 等（按用户模式设置自动放行或二次确认）。
  - **高危命令拦截**：`reboot`、`reset saved-configuration`、`format`、`delete`、`startup saved-configuration` 等，**强制弹窗人工确认**，拒绝静默执行。
- **执行前自动快照**：每次 AI 任务开始修改某台设备前，自动落盘一份 `snapshots/<timestamp>_<device>.cfg`，并在前端提供「查看配置变更 Diff」功能。
- **任务中断机制**：前端点击「停止」触发 `asyncio.Event` 取消信号，立即终止后续命令队列和 Agent 循环，并将设备退回安全提示符状态。

---

### 3.5 模块五：前端三栏界面设计 (`frontend/`)

还原并优化原工具的三栏工作台布局（默认深色工程风）：

1. **左栏：设备管理（~220px）**
   - 顶部操作按钮：`上传拓扑 (.topo)`、`添加设备`、`全部连接`。
   - 设备卡片列表：展示设备名称、`host:port`、设备型号标签、连接状态指示灯（绿=已连、灰=未连、红=异常、蓝脉冲=AI 正在配置）。
   - 虚拟 PC 节点单独分组或弱化显示，避免误操作。
2. **中栏：命令终端（自适应主区域）**
   - 顶部状态栏：当前聚焦设备名、当前视图状态、快捷键（`获取当前配置`、`清屏`、`查看快照 Diff`、`断开/重连`）。
   - 主体：集成 `xterm.js`，既可实时观看 AI 敲命令的全过程，也可随时直接键盘输入交互。
3. **右栏：AI 助手（~380px–440px）**
   - 顶部栏：`简单模式 / 深度模式` 切换、模型配置按钮（API Base URL / Key / Model）、`一键采集并分析配置`。
   - 对话与执行区：Markdown 渲染分析报告 + 折叠式「执行进度卡片」（按设备展示每条命令的成功/失败状态与耗时）。
   - 输入区：支持自然语言输入、粘贴/上传拓扑截图（多模态视觉辅助）、`发送 / 停止` 按钮、`开启执行前确认` 开关。

---

## 4. 接口与通信协议设计

### 4.1 REST API
| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `POST` | `/api/topology/upload` | 上传 `.topo` 文件，解析并返回设备与链路列表 |
| `GET` | `/api/devices` | 获取当前所有设备及实时连接状态 |
| `POST` | `/api/devices` | 手动添加设备（`name`, `host`, `port`, `role`） |
| `POST` | `/api/devices/{id}/connect` | 建立单台设备 Telnet 连接 |
| `POST` | `/api/devices/connect-all` | 批量连接所有 `cli_capable` 设备 |
| `POST` | `/api/devices/{id}/disconnect` | 断开设备连接 |
| `GET` | `/api/devices/{id}/config` | 采集当前运行配置并存入快照 |
| `GET` | `/api/devices/{id}/snapshots` | 获取该设备的历史配置快照列表与 Diff |
| `GET/PUT` | `/api/settings/llm` | 读取/保存大模型 API 配置（Key 本地加密或 `.env` 存储） |

### 4.2 WebSocket 通道
1. **终端通道 `WS /ws/terminal/{device_id}`**
   - 服务端 → 前端：`{ "type": "output", "data": "<raw terminal chunk>" }`、`{ "type": "status", "connected": true, "busy_by_ai": false }`
   - 前端 → 服务端：`{ "type": "input", "data": "display vlan\r" }`、`{ "type": "resize", "cols": 120, "rows": 32 }`
2. **AI 助手通道 `WS /ws/agent/{session_id}`**
   - 前端 → 服务端：`{ "type": "chat", "mode": "simple|deep", "prompt": "...", "images": [...], "auto_approve": true }`、`{ "type": "stop" }`、`{ "type": "approve", "plan_id": "..." }`
   - 服务端 → 前端：
     - `token`：AI 思考/文本流式片段
     - `tool_start` / `tool_result`：工具调用事件
     - `cmd_progress`：`{ "device": "LSW1", "command": "vlan batch 10 20", "status": "running|ok|error", "error": null }`
     - `approval_required`：高危命令或计划确认请求
     - `done` / `error`

---

## 5. 推荐项目目录结构

建议工程目录结构 `ensp-ai-copilot/`：

```text
ensp-ai-copilot/
├── docs/
│   └── DEVELOPMENT_DOC.md        # 本文档
├── backend/
│   ├── app/
│   │   ├── main.py               # FastAPI 入口与静态资源托管
│   │   ├── config.py             # 全局配置与环境变量
│   │   ├── schemas.py            # Pydantic 数据模型
│   │   ├── core/
│   │   │   ├── topo_parser.py    # eNSP .topo XML 解析器
│   │   │   ├── vrp_session.py    # 异步 Telnet 客户端与 VRP 状态机
│   │   │   ├── session_pool.py   # 多设备会话生命周期管理
│   │   │   ├── safety.py         # 命令安全分级与配置快照 Diff
│   │   │   ├── agent.py          # 简单/深度双模式 AI 编排器
│   │   │   └── prompts.py        # 华为 VRP 专家系统提示词
│   │   ├── api/
│   │   │   ├── routes_topo.py
│   │   │   ├── routes_devices.py
│   │   │   ├── routes_settings.py
│   │   │   └── ws_handlers.py
│   │   └── mcp_server.py         # (可选) MCP Server 入口，复用 core/
│   ├── tests/
│   │   ├── mock_vrp_server.py    # 本地 Mock 华为 VRP Telnet 仿真器
│   │   ├── test_topo_parser.py
│   │   ├── test_vrp_session.py
│   │   └── test_agent_flow.py
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── DeviceSidebar.tsx # 左侧设备管理
│   │   │   ├── TerminalPane.tsx  # 中间 xterm.js 终端
│   │   │   ├── AiAssistant.tsx   # 右侧 AI 助手与进度卡片
│   │   │   └── SettingsModal.tsx # 模型与安全策略配置弹窗
│   │   ├── hooks/
│   │   ├── services/
│   │   └── App.tsx
│   └── package.json
└── desktop.py                    # (可选) PyWebView 桌面端启动脚本
```

---

## 6. 分阶段开发计划与里程碑

### Phase 1：核心通信与仿真测试基座（MVP 底座）
- 实现 `mock_vrp_server.py`（在本地端口模拟华为 S3700/S5700 交换机 CLI，包含视图切换、`---- More ----` 分页、`save` 的 `[Y/N]` 确认与错误回显），确保无 eNSP 环境也可自动化回归测试。
- 实现 `topo_parser.py` 与 `vrp_session.py`（含状态机、写锁、错误识别、自动保存）。
- 完成单元测试覆盖全部 VRP 边界场景。

### Phase 2：AI 编排与后端服务
- 实现 OpenAI 兼容客户端、工具定义与 `简单模式 / 深度模式` 编排器。
- 实现安全分级拦截、执行前配置快照与中断机制。
- 完成 FastAPI REST + WebSocket 全量接口。

### Phase 3：三栏前端工作台与联调
- 实现 React + `xterm.js` 三栏界面（设备管理、实时终端、AI 助手、进度卡片、模型设置弹窗）。
- 联调端到端流程：使用原文同款拓扑（LSW1 + LSW2 + PC1–PC5 划分 VLAN 10/20/30/40）在 Mock 与真实 eNSP 中完成验收。

### Phase 4：增强特性（按需扩展）
- **PyWebView 桌面打包**：双击启动单窗口桌面程序。
- **eNSP MCP Server**：基于同一套 `core/` 暴露 MCP 工具，支持在 Antigravity / Claude Desktop / Cursor 中直接对话控制本地 eNSP。
- **多模态拓扑识图**：支持直接拖入拓扑截图，辅助补充未标注在 `.topo` 中的业务需求。

---

## 7. 验证与验收标准

1. **拓扑解析准确**：上传真实 eNSP `.topo` 文件，正确列出 LSW/AR/PC 及对应端口，自动过滤非 CLI 节点。
2. **VRP 状态机零误发**：
   - `display current-configuration` 存在多页输出时能完整抓取无截断；
   - `save` 触发 `[Y/N]` 时自动确认并成功保存，不出现 `Invalid file name` 报错；
   - 故意下发错误命令时，能精准捕获错误行并在深度模式下自动修正。
3. **实时可视与可控**：AI 执行配置期间，中间 `xterm.js` 终端同步滚动输出，点击「停止」后 1 秒内中断并允许人工键入命令。
4. **端到端实验复现**：复现原文 VLAN 隔离实验，LSW1/LSW2 自动完成 VLAN 10/20/30/40 与 Trunk 配置，验证同部门互通、跨部门隔离。
