# eNSP AI Copilot — MCP Server 接入指南

`eNSP-AI-Copilot.exe` 内置了标准 **JSON-RPC 2.0 (stdio) MCP Server** 模式，可直接接入 Antigravity、Cursor、Claude Desktop 等支持 MCP 的 AI 客户端，用更强的云端旗舰模型直接对话操控你本机的华为 eNSP 模拟器。

## 配置示例（`mcp_config.json`）

### 方式一：使用独立 EXE（无需配置 Python 环境）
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

### 方式二：使用源码 Python 环境
```json
{
  "mcpServers": {
    "ensp-copilot": {
      "command": "C:\\path\\to\\ensp-ai-copilot\\backend\\.venv\\Scripts\\python.exe",
      "args": ["-m", "app.mcp_server"],
      "cwd": "C:\\path\\to\\ensp-ai-copilot\\backend"
    }
  }
}
```

## 可用 MCP 工具列表（共 13 个）

### 拓扑与连接
- `ensp_load_topology`：从本机路径加载 `.topo` 拓扑文件
- `ensp_scan_ports`：扫描本机 `127.0.0.1:2000–2050` 开放的 eNSP Console 端口
- `ensp_connect_all`：一键连接所有 CLI 设备
- `ensp_get_topology`：获取拓扑设备、接口连线与画布实验要求

### 配置采集、下发与保存
- `ensp_get_all_configs`：并发采集全部在线设备的运行配置并自动留存快照
- `ensp_run_display`：执行 `display` / `ping` / `tracert` 只读诊断命令
- `ensp_apply_commands`：按顺序下发 VRP 配置命令（自动快照与高危拦截）
- `ensp_save_config`：安全保存配置（自动处理 `[Y/N]` 与文件名提示）

### 实时状态、全网验收与快照回滚
- `ensp_refresh_live_state`：抓取全网接口 UP/DOWN、IP、VLAN 及 STP 根桥/阻塞端口状态
- `ensp_run_audit`：**全网连通性自动验收矩阵**——并发核查物理链路状态、路由表与 OSPF 邻居摘要、跨设备三层接口 `ping -a` 交叉互测，输出验收得分与异常清单（默认 `include_live_state=false` 精简返回）
- `ensp_list_snapshots`：查询当前拓扑下指定设备（或全部设备）的历史配置快照列表
- `ensp_diff_snapshots`：对比两份快照的配置差异，输出标准 unified diff
- `ensp_rollback_snapshot`：**配置快照一键回滚**——默认 `dry_run=true` 仅预览自动生成的最小化华为 VRP 回滚命令；确认无误后传入 `dry_run=false` 执行回滚、自动留存回滚前后快照并默认 `save` 持久化（高危命令同样会被拦截）
