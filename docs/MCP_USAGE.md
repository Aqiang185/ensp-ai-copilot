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

## 可用 MCP 工具列表
- `ensp_load_topology`：从本机路径加载 `.topo` 拓扑文件
- `ensp_scan_ports`：扫描本机 `127.0.0.1:2000–2050` 开放的 eNSP Console 端口
- `ensp_connect_all`：一键连接所有 CLI 设备
- `ensp_get_topology`：获取拓扑设备、接口连线与画布实验要求
- `ensp_get_all_configs`：并发采集全部在线设备的运行配置
- `ensp_run_display`：执行 `display` / `ping` / `tracert` 只读诊断命令
- `ensp_apply_commands`：按顺序下发 VRP 配置命令（自动快照与高危拦截）
- `ensp_save_config`：安全保存配置（自动处理 `[Y/N]` 与文件名提示）
- `ensp_refresh_live_state`：抓取全网接口 UP/DOWN、IP、VLAN 及 STP 根桥/阻塞端口状态
