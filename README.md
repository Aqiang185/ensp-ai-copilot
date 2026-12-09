# eNSP AI Copilot — 华为 eNSP 网络自动化配置工作台

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11+-green.svg)](backend/pyproject.toml)
[![React](https://img.shields.io/badge/Frontend-React_19_+_TypeScript-61dafb.svg)](frontend/package.json)
[![Author](https://img.shields.io/badge/作者-阿强-orange.svg)](https://github.com/Aqiang185/ensp-ai-copilot)

- **项目地址**：https://github.com/Aqiang185/ensp-ai-copilot
- **作者**：阿强

基于 **Python (FastAPI + asyncio Telnet)** + **React (`xterm.js`)** 打造的华为 **eNSP 接入 AI 大模型自动化配置与排障工作台**，同时提供绿色单文件 Windows 桌面程序、内置 GitHub 自动更新检测与标准 MCP Server 模式。

## 界面预览

### 三栏一体化工作台（设备管理 · 活拓扑 + VRP 终端 · AI 助手）
![主工作台全景](docs/images/workbench.png)

### 交互式「活」拓扑（IP / VLAN / STP 根桥与阻塞口实时叠加）
![交互式活拓扑视图](docs/images/topology-live.png)

### 全网连通性自动验收矩阵（链路体检 · 路由摘要 · 跨设备 Ping 互测）
![全网验收矩阵](docs/images/network-audit.png)

### 多模型 API 管理（一键获取模型列表 · 自定义上下文限制）
![多模型配置弹窗](docs/images/model-settings.png)

## 核心能力

- **`.topo` 拓扑深度解析**：支持华为 eNSP 1.3 XML 格式，自动提取设备、端口连线、Console 端口、画布实验要求与 PC IP/DHCP 配置，自动消歧重名设备。
- **交互式「活」拓扑与右键快捷诊断**：支持分屏/全屏拓扑/全屏终端切换、四区域自由拖拽缩放；一键 **「刷新现网」** 叠加接口 UP/DOWN、IP、VLAN 及 STP 根桥/阻塞端口状态；**右键任意设备节点**即可在终端快捷执行 `display ip interface brief` / `vlan` / `stp` / `routing-table` / `ospf` / `bgp` / `vrrp` 诊断。
- **全网连通性自动验收矩阵**：一键核查拓扑物理链路、路由表与 OSPF / **BGP** / **VRRP** 协议状态，自动执行跨设备三层接口（支持勾选 **包含 LoopBack** 与填入 **自定义必测 IP**）`ping -a` 交叉互测，异常项可一键转交 AI 排障。
- **0 Token 全网批量运维**：支持 **「全网保存」**（并发安全 `save` 全部在线设备）、**「导出 `.cfg` 包」**（并发采集全部纯净配置打包 ZIP 下载）与本机 `2000–2050` 端口扫描校准。
- **高稳定华为 VRP Telnet 状态机（防假死自愈）**：支持 S3700 / S5700 / AR2240 / USG6000V（含防火墙自动登录），自动处理分页、syslog 日志干扰与 `save` 确认；内置 **Telnet NOP 后台无感保活**、**命令前自动探活与半开假死透明自愈重连**、**4 路错峰并发全连**与终端一键唤醒，彻底告别多设备/长闲置卡死。
- **智能配置缓存与省 Token 加速引擎（v0.5.1）**：
  - **内存配置缓存 + 自动脏标记**：设备配置缓存 5 分钟免重复 Telnet 抓取，人工在终端敲回车、设备重连/唤醒、拓扑切换时自动标脏失效，AI 下发配置/回滚/导出后自动刷新缓存；
  - **拓扑静默注入 + 按需单机读取**：系统上下文自动注入拓扑清单与连线（省去每轮重复调用 `get_topology`），新增 `get_device_config` 按需查单台/指定设备；
  - **VRP 配置无损精简 + 会话增量跳过**：发给大模型的配置自动裁剪空白接口与出厂默认噪音（省 50%–75% Token，本地快照与 Diff 仍保存完整原配置），同会话无变化设备自动返回 `unchanged` 跳过；对话栏右上角提供 **「刷新缓存」** 一键强制重拉。
- **多会话 AI Agent 与个性化工作流**：
  - **多 AI 会话窗口**：同一拓扑下支持新建多个独立上下文标签页，首问自动命名、双击行内改名，并按拓扑项目隔离持久化历史与配置快照（均支持自由删除最后一项）；
  - **模板与提示词自由定制**：内置 7 套实验模板并支持 **自定义模板增删改**（`data/templates.json`）、**自定义 System Prompt 与一键恢复默认**、多模型方案切换（支持 **一键获取 `/models` 模型列表** 与 **自定义上下文限制**）；
  - **安全护栏与报告工具**：简单/深度双模式、可编辑命令审批、高危命令拦截、配置快照 Diff 与一键回滚、AI 命令卡片 **一键复制纯净 VRP 脚本**、`Ctrl+V` 截图粘贴、实时 Token 监控与上下文一键压缩、Markdown 实验报告导出；
  - **新手引导与自动更新**：首次启动自动弹出初始化配置引导（支持 GitHub 云端 `remote_config.json` 热更新），左下角常驻版本信息与 **GitHub Releases 自动更新检测**。
- **标准 MCP Server 模式**：通过 `eNSP-AI-Copilot.exe --mcp` 暴露 **13 个标准 MCP 工具**（含全网验收矩阵与配置快照回滚），可直接接入 Antigravity / Cursor / Claude Desktop。

## MCP Server 接入（无须单独配置 API Key）

`eNSP-AI-Copilot.exe` 内置零依赖的 **JSON-RPC 2.0 (`stdio`) MCP Server**，可直接挂载到 **Antigravity、Cursor、Claude Desktop** 等支持 MCP 的 AI 客户端中，直接复用客户端自带大模型对话操控本机 eNSP 设备。

### 客户端配置示例（`mcp_config.json`）

```json
{
  "mcpServers": {
    "ensp-copilot": {
      "command": "C:\\path\\to\\eNSP-AI-Copilot.exe",
      "args": ["--mcp"]
    }
  }
}
```

### 已内置 13 个 MCP 工具

| 分类 | 工具列表 | 说明 |
| --- | --- | --- |
| **拓扑与连接** | `ensp_load_topology` · `ensp_scan_ports` · `ensp_connect_all` · `ensp_get_topology` | 加载 `.topo`、扫描本机 `2000–2050` Console 端口、批量连接设备、读取连线与画布要求 |
| **配置与诊断** | `ensp_get_all_configs` · `ensp_run_display` · `ensp_apply_commands` · `ensp_save_config` | 并发采集配置、只读 `display/ping/tracert`、顺序下发配置（自动快照+高危拦截）、安全 `save` |
| **状态与验收** | `ensp_refresh_live_state` · `ensp_run_audit` | 抓取全网 UP/DOWN、IP、VLAN、STP 状态；执行 **全网验收矩阵**（链路 + OSPF/BGP/VRRP + 可选 LoopBack/自定义 IP `ping -a`） |
| **快照与回滚** | `ensp_list_snapshots` · `ensp_diff_snapshots` · `ensp_rollback_snapshot` | 查询设备快照、查看 unified diff、一键回滚（默认 `dry_run=true` 先预览最小 VRP 回滚命令） |

> 完整配置（含源码 Python 接入方式）见 [docs/MCP_USAGE.md](docs/MCP_USAGE.md)。注意 MCP 模式与 Web 工作台/eNSP CLI 窗口共用本地 Console 串口，同一时间建议只用一种方式连接设备。

## 文档导航

- **用户使用手册**：[docs/USER_GUIDE.md](docs/USER_GUIDE.md)
- **MCP Server 接入指南**：[docs/MCP_USAGE.md](docs/MCP_USAGE.md)
- **开发架构文档**：[docs/DEVELOPMENT_DOC.md](docs/DEVELOPMENT_DOC.md)

## 快速开始

### 方式一：直接运行单文件 EXE（推荐）
前往本仓库的 **Releases** 页面下载 Windows 绿色单文件版 `eNSP-AI-Copilot.exe`，解压后双击运行即可（无需安装 Python 或 Node.js）。

### 方式二：源码运行（Windows PowerShell）

```powershell
# 1. 初始化后端虚拟环境并安装依赖
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"

# 2. 构建前端静态资源
cd ..\frontend
npm install
npm run build

# 3. 启动服务（访问 http://127.0.0.1:8000）
cd ..
.\start.ps1
```

### 打包单文件 EXE 与运行测试

```powershell
# 打包绿色单文件 Windows EXE（输出到 release\eNSP-AI-Copilot.exe）
.\build_exe.ps1

# 运行后端自动化测试
cd backend
.\.venv\Scripts\pytest.exe -v
```

## 安全与隐私说明

- 所有大模型 API Key、历史对话和设备快照均仅保存在本地 `data/` 目录中（已加入 `.gitignore`，不会上传到仓库）。
- 工具仅连接本机回环地址 `127.0.0.1` 的 eNSP Console 端口，且默认拦截高危破坏性命令并保留配置回滚快照。

## 开源协议与作者

- **作者**：阿强
- **GitHub 仓库**：https://github.com/Aqiang185/ensp-ai-copilot
- **开源协议**：本项目基于 [Apache License 2.0](LICENSE) 开源。
