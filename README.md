# 多平台内容运营 Agent 平台

基于 **FastAPI + LangGraph + PostgreSQL + Vue 3** 构建的 AI 内容运营 Agent 项目。系统面向小红书、公众号、抖音、视频号等内容场景，围绕“趋势参考、选题生成、草稿/脚本、视觉 brief、配图、指标反馈、经验沉淀”构建可审计、可配置、可人工干预的内容生产闭环。

项目重点不是简单套壳调用大模型，而是实现一个具备 **Agent 编排、工具调用、MCP 扩展、趋势证据链、运营反馈闭环、受控进化候选** 的 AI 应用原型。

> 当前定位：AI 内容运营 Agent 平台。  
> 当前边界：不自动改代码、不自动部署、不开放 Shell/Git/系统权限工具；进化候选、记忆和规则发布都需要人工审核。

## 核心亮点

- **LangGraph Agent Runtime**：使用 `context_loader -> planner -> action_llm -> tool_executor -> verifier -> evolution_observer -> responder` 编排 Agent 任务。
- **真实工具调用闭环**：通过 Pydantic 定义工具参数 schema，统一注册内置工具、MCP 工具和安全 HTTP 工具，并记录完整审计。
- **多平台内容生成**：支持小红书、公众号、抖音、视频号的选题、草稿/脚本和视觉 brief，不同平台使用独立 prompt 约束。
- **趋势/爆款参考工具**：支持 RSS、公开网页、搜索 API、MCP 来源；禁止模型任意访问 URL，避免不合规抓取。
- **证据链与防幻觉**：趋势结果展示来源健康、证据链接、失败原因；选题会展示参考依据，最终答复会说明使用了哪些来源。
- **MCP 能力连接**：支持配置 MCP Server、刷新工具、启用/停用工具，并内置 Tavily、Exa、Firecrawl、Notion 预设模板。
- **运营反馈闭环**：支持运营活动、内容记录、指标快照，指标可沉淀为候选记忆。
- **受控进化机制**：支持 Memory、Skill Version、Evolution Candidate、人工审核、人工发布和实验追踪。
- **Agent Workbench**：前端以任务线程、过程卡片、产物 Artifact、数据来源管理和能力连接管理为核心。

## 业务链路

```text
趋势参考
  -> 选题候选
  -> 草稿 / 短视频脚本
  -> 视觉 brief
  -> 配图
  -> 内容记录
  -> 指标反馈
  -> 经验沉淀
  -> 规则 / Skill 迭代候选
```

## 架构概览

```text
Vue 3 Agent Workbench
  -> FastAPI API
     -> Agent API
     -> Tool API
     -> MCP API
     -> Trend Source API
     -> Operations API
     -> Memory API
     -> Skill API
     -> Evolution API
     -> Legacy Workflow API

Agent API
  -> AgentRuntime (LangGraph)
     -> context_loader
     -> planner
     -> action_llm
     -> tool_executor
     -> verifier
     -> evolution_observer
     -> responder

Tool Registry
  -> internal_tool
  -> mcp_tool
  -> http_tool

Data
  -> PostgreSQL / SQLAlchemy
  -> Agent Run / Event / Tool Call
  -> ContentPiece / MetricSnapshot
  -> Memory / Skill / EvolutionCandidate
```

## 技术栈

| 层级 | 技术 |
| --- | --- |
| 前端 | Vue 3、Vite、Axios、SSE |
| 后端 | FastAPI、Uvicorn、Pydantic |
| Agent 编排 | LangGraph、LangChain |
| 模型接入 | OpenAI-compatible API、Mimo、Ark / Doubao |
| 工具生态 | Pydantic JSON Schema、MCP Client、HTTP Tool |
| 数据库 | PostgreSQL、SQLAlchemy AsyncIO、psycopg、asyncpg |
| 鉴权 | JWT、python-jose、passlib |
| 观测 | Agent Event、Tool Call Audit、Run Report、结构化日志 |

## 目录结构

```text
graph_xiaohongshu/
├── app/
│   ├── agent/
│   │   ├── runtime.py           # LangGraph Agent Runtime
│   │   ├── tool_registry.py     # 工具注册、权限、审计、调用
│   │   ├── sandbox_service.py   # E2B 适配器骨架，未接主流程
│   │   └── skill_store.py       # 本地 Skill 文件存取骨架
│   ├── api/v1/
│   │   ├── agent.py             # Agent Run、事件流、报告、AI 评估
│   │   ├── tools.py             # 工具列表与调用
│   │   ├── mcp.py               # MCP Server / Tool 管理和预设
│   │   ├── trend_sources.py     # 趋势/资料来源管理
│   │   ├── operations.py        # 运营活动、内容、指标反馈
│   │   ├── memory.py            # 候选记忆与审核
│   │   ├── skills.py            # Skill / 运营规则版本
│   │   ├── evolution.py         # 进化候选、发布、实验
│   │   └── workflow.py          # 传统固定内容工作流
│   ├── models/                  # SQLAlchemy 数据模型
│   ├── services/                # LLM、图片、趋势、模型路由
│   └── main.py                  # FastAPI 入口
├── frontend/
│   ├── src/components/          # Agent 工作台组件
│   ├── src/composables/         # 前端状态逻辑
│   └── package.json
├── doc/
│   ├── main.md                  # 当前项目阶段路线
│   ├── progress.md              # 开发进度记录
│   └── project_interview_guide.md
├── requirements.txt
└── README.md
```

## 已实现能力

### Agent Runtime

新的 Agent Runtime 位于 `app/agent/runtime.py`。

- 使用 LangGraph 构建 Agent loop。
- 支持结构化动作：`tool_call`、`final_answer`、`ask_human`、`budget_stop`。
- 支持运行预算、工具轮数限制、失败重试、人工确认、事件流。
- 读取已批准记忆、已发布 Skill、工具 schema、历史工具结果。

### Tool Registry

工具注册中心位于 `app/agent/tool_registry.py`。

内置内容运营工具：

- `content.fetch_trends`：查询热点、趋势、竞品参考。
- `content.plan_topics`：生成选题候选。
- `content.write_draft`：撰写内容草稿或短视频脚本。
- `content.extract_visual_payload`：提取视觉 brief。
- `content.generate_image`：生成配图。
- `content.search_history`：查询历史内容与任务。
- `content.asset_lookup`：查询素材记录。

权限模式：

- `default`：低风险自动执行，中高风险人工确认。
- `auto_review`：低/中风险自动审查后执行，高风险确认。
- `full_access`：已启用工具自动执行，并保留审计记录。

`full_access` 不代表系统级权限，不开放 Shell、Git、部署或任意文件操作。

### 趋势来源与证据链

趋势工具支持用户配置的数据来源：

- RSS
- 公开网页
- 搜索 API
- MCP 工具来源

安全约束：

- 只允许 `http/https`。
- 禁止 localhost、内网 IP、file 协议。
- 限制响应体大小。
- 单源失败不会导致 Agent Run 卡死。
- HTTP Tool 只能调用用户配置或已绑定的数据源，模型不能传任意 URL。

趋势结果会返回：

- `items`：标题、摘要、来源、URL、发布时间、平台、热度指标。
- `source_health`：每个来源成功条数、无结果或失败。
- `evidence_links`：可点击证据链接。
- `source_warnings`：失败来源与原因。

选题结果会附带 `topic_evidence`，最终答复会说明趋势来源、选题依据和失败来源。若没有外部证据，系统会明确说明未获取到外部趋势证据，避免“今天爆款已验证”这类无依据表达。

### MCP Client

MCP 管理接口位于 `app/api/v1/mcp.py`。

支持：

- 创建 MCP Server。
- 刷新 MCP Tool。
- 映射 MCP Tool 到 Tool Registry。
- 启用/停用工具。
- 配置风险等级和审批要求。
- 前端提供 Tavily、Exa、Firecrawl、Notion 预设模板。

### 运营反馈与受控进化

系统支持：

- 运营活动 Campaign。
- 内容记录 ContentPiece。
- 指标快照 MetricSnapshot。
- 指标反馈沉淀为候选记忆。
- 候选记忆人工审核后注入后续 Agent。
- Skill / 运营规则版本管理。
- Evolution Candidate 生成、审核、发布、实验和影响追踪。

受控边界：

- 不自动发布 Skill。
- 不自动回滚。
- 不自动改代码。
- 不自动部署。
- 实验需要人工启动，效果依赖真实指标反馈。

### 传统固定工作流

项目仍保留原 `/workflow` 固定流程：

```text
输入主题
  -> 生成候选选题
  -> 人工选择
  -> 生成文章草稿
  -> 人工审核
  -> 提取视觉要点
  -> 生成配图
```

这条链路用于兼容和验证，不是新的 Agent Core 主线。

## 当前未实现 / 未作为主线实现

以下能力在路线中保留，但当前不作为实时主流程：

- Graphiti 时间知识图谱：未接入主流程，后续适合作为异步长期记忆。
- DSPy / MiPRO：未接入实时链路，后续适合作为离线 prompt 优化任务。
- E2B 自我编程：只有适配器骨架，当前不允许 Agent 自动写代码、自动执行脚本或自动固化技能。
- 通用 Shell/Git/部署工具：明确不开放。

## 快速开始

### 1. 安装后端依赖

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

### 2. 安装前端依赖

```powershell
cd frontend
npm install
```

### 3. 配置环境变量

创建 `.env`，不要提交真实 key。

```env
DATABASE_URL=postgresql+asyncpg://postgres:password@localhost:5432/aicontent
POSTGRES_URI=postgresql://postgres:password@localhost:5432/aicontent

JWT_SECRET_KEY=change-me

LLM_PRIMARY_PROVIDER=mimo
MIMO_BASE_URL=https://token-plan-cn.xiaomimimo.com/v1
MIMO_API_KEY=your_mimo_key
MIMO_MODEL_FAST=mimo-v2.5
MIMO_MODEL_PRO=mimo-v2.5-pro

ARK_API_KEY=your_ark_key
ARK_BASE_URL=https://ark.cn-beijing.volces.com/api/v3

IMAGE_MODEL=doubao-seedream-5-0-260128
```

### 4. 启动后端

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### 5. 启动前端

```powershell
cd frontend
npm run dev
```

默认地址：

- 前端：http://localhost:3000
- 后端 API 文档：http://localhost:8000/docs

## 常用验证

```powershell
.\.venv\Scripts\python.exe -m py_compile app\agent\runtime.py app\agent\tool_registry.py app\services\trend_service.py
$env:DEBUG='true'; .\.venv\Scripts\python.exe -c "import app.main; print('app.main OK')"
cd frontend
npm run build
```

## 主要 API

### Agent

```text
POST /api/v1/agent/runs
POST /api/v1/agent/runs/async
GET  /api/v1/agent/runs
GET  /api/v1/agent/runs/{run_id}
POST /api/v1/agent/runs/{run_id}/resume
GET  /api/v1/agent/runs/{run_id}/events
GET  /api/v1/agent/runs/{run_id}/report
POST /api/v1/agent/runs/{run_id}/ai-evaluate
GET  /api/v1/agent/runs/{run_id}/tool-calls
```

### 工具 / MCP / 数据来源

```text
GET  /api/v1/tools
POST /api/v1/tools/{tool_id}/invoke

GET  /api/v1/mcp-servers/presets
GET  /api/v1/mcp-servers
POST /api/v1/mcp-servers
POST /api/v1/mcp-servers/{server_id}/refresh
GET  /api/v1/mcp-servers/{server_id}/tools
PATCH /api/v1/mcp-servers/{server_id}/tools/{tool_id}

GET    /api/v1/trend-sources
POST   /api/v1/trend-sources
PATCH  /api/v1/trend-sources/{id}
DELETE /api/v1/trend-sources/{id}
```

### 运营反馈 / 记忆 / 规则 / 进化

```text
GET  /api/v1/operations/campaigns
POST /api/v1/operations/campaigns
GET  /api/v1/operations/content-pieces
POST /api/v1/operations/content-pieces
POST /api/v1/operations/content-pieces/{content_piece_id}/metrics

GET  /api/v1/memory
POST /api/v1/memory/{memory_id}/approve
POST /api/v1/memory/{memory_id}/reject

GET  /api/v1/skills
GET  /api/v1/skills/{skill_id}/versions
POST /api/v1/skills/{skill_id}/versions/{version_id}/publish

GET  /api/v1/evolution/candidates
POST /api/v1/evolution/candidates/{candidate_id}/approve
POST /api/v1/evolution/candidates/{candidate_id}/publish
GET  /api/v1/evolution/candidates/{candidate_id}/impact
GET  /api/v1/evolution/candidates/{candidate_id}/lineage
```

## 适合展示的项目价值

这个项目适合用于展示 AI 应用开发能力，尤其是：

- 如何把 LLM 从“聊天接口”升级为可控 Agent Runtime。
- 如何用 Pydantic schema 和 Tool Registry 管理工具调用。
- 如何设计 MCP 外部能力接入和风险控制。
- 如何做内容生成中的证据链和防幻觉。
- 如何把运营指标反馈沉淀为后续生成策略。
- 如何把“自进化”控制在候选、评估、人工发布的安全边界内。

## 后续路线

推荐继续按以下顺序推进：

1. 拆分 `runtime.py`，降低 Agent Core 单文件复杂度。
2. 完善 Graphiti 异步长期记忆，但不阻塞实时任务。
3. 增加 DSPy / MiPRO 离线优化任务，只生成候选 Skill，不自动覆盖生产规则。
4. 加入更多数据来源连接器和来源质量评分。
5. 补充自动化测试，覆盖工具调用、趋势源失败、权限策略、证据链输出。

## License

MIT
