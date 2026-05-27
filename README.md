# AgentOrg — Agent 数据总线

> 让每个 AI Agent 自动注册、汇报日志、共享记忆、接收任务。  
> **零外部依赖，一键启动。**

```
Agent (OpenClaw / Claude Code / Codex / 任何 OpenAI 兼容 Agent)
    → POST /api/agents/register    # 自动注册 + 心跳
    → POST /api/logs               # 写操作日志
    → POST /api/memories           # 写记忆/洞察
    → POST /api/tasks              # 建任务
    ← GET /api/tasks?assignee=self # 领取任务

    ─── Web UI 看全部 ───
    http://127.0.0.1:18789/
```

## ✨ 功能

| 模块 | 说明 |
|------|------|
| 📊 **仪表盘** | 全局概览，Agent 状态、任务统计、实时活动流 |
| 🤖 **Agent 管理** | 注册、心跳、状态切换（激活/暂停/熔断），批量操作 |
| 🔔 **告警** | 实时告警，CPU/Token 超限检测，确认/清除 |
| 📋 **任务看板** | 待办/进行中/已完成/已取消，看板视图 |
| 💬 **调试终端** | 直接向 Agent 发送指令，查看实时反馈 |
| ⚙️ **指令面板** | 常用指令快捷键（状态/待办/创建任务等） |
| 📝 **配置管理** | 多版本提示词管理，草稿/发布/回滚 |
| 🔄 **工作流** | Agent 协作流程编排 |
| 📈 **分析** | 用量统计、成本分析 |
| 🔗 **Agent 链接** | Agent 间协作通信，订阅/发布模式 |

## 🚀 快速开始

```bash
# 启动（不需要装任何包）
python server.py

# 打开控制台
open http://127.0.0.1:18789/
```

## 🛠 CLI 工具

```bash
python agentorg-cli.py status
python agentorg-cli.py register --id alpha --name "开发助手" --role dev
python agentorg-cli.py log --agent alpha --action "完成任务" --detail "写了登录页"
python agentorg-cli.py memory --agent alpha --content "用户偏好暗色主题"
python agentorg-cli.py task --title "修复API" --assignee alpha --priority high
python agentorg-cli.py tasks --assignee alpha
python agentorg-cli.py agents
```

## 🔌 集成示例

### curl
```bash
curl -X POST http://127.0.0.1:18789/api/agents/register \
  -H "Content-Type: application/json" \
  -d '{"id":"cron","name":"定时任务","role":"monitor"}'

curl -X POST http://127.0.0.1:18789/api/logs \
  -H "Content-Type: application/json" \
  -d '{"agent_id":"cron","action":"健康检查","detail":"所有服务正常"}'
```

### OpenClaw / Claude Code / Codex
任意支持 post-action hook 的 Agent 工具，注册为 post_action：

```bash
python /path/to/agentorg-cli.py log --agent main --action "回复用户" --detail "<简述>"
```

### Python
```python
import requests
requests.post("http://127.0.0.1:18789/api/logs",
    json={"agent_id":"script","action":"数据清洗","detail":"处理1000条"})
```

### 定时心跳 (cron)
```cron
*/1 * * * * curl -s -X POST http://localhost:18789/api/agents/register \
  -H "Content-Type: application/json" \
  -d '{"id":"monitor","name":"心跳守护"}'
```

## 🗄 数据模型

| 表 | 用途 |
|-----|------|
| `agents` | Agent 注册 + 心跳 + 元数据 |
| `sessions` | 会话记录 |
| `memories` | 记忆/洞察/决策 |
| `logs` | 操作日志 |
| `tasks` | 任务分配 |
| `alerts` | 告警 |
| `configs` | 提示词版本管理 |
| `workflows` | 工作流编排 |
| `collaborations` | Agent 间协作 |
| `audit_log` | 安全审计 |
| `metrics_hourly` | 用量统计 |

## 🧱 技术栈

- **零外部依赖** — 纯 Python 标准库（sqlite3, http.server）
- **SQLite + WAL** — 并发安全读写
- **单文件 Web UI** — 自包含 dashboard.html，无需构建
- **RESTful API** — JSON 输入输出，全 CRUD

## 📜 许可

MIT
