# EduAgent

面向 K12 与成人学习场景的**个性化课程生成与学习平台**：以多智能体流水线为内核，结合 RAG 知识库检索，把「学习目标」自动转化为可播放的课件、练习、评估与复习计划，并为教师与运营方提供知识治理后台。

---

## 1. 项目定位

学习者的诉求往往只是一句话——「我想在两周内掌握 Python 的异步编程」。EduAgent 把这句话拆解成一条可审计的生成链路：

```
目标识别 → 画像诊断 → 知识检索 → 学习规划 → 内容生成 → 练习测评 → 复习记忆 → 决策调整
```

每一阶段都由独立智能体承担，输出结构化 JSON 并落库；生成过程是**异步任务 + 事件流**，客户端可轮询进度、可断点续跑，全链路保留证据以便回溯。

## 界面预览

| 登录 | 首页 · 学习目标输入 |
|---|---|
| ![登录页](docs/screenshots/01-login.png) | ![首页](docs/screenshots/02-home.png) |

| 课程生成工作台 | 课件播放器 |
|---|---|
| ![课程生成](docs/screenshots/03-generation.png) | ![课件播放](docs/screenshots/04-course-slides.png) |

![我的课程](docs/screenshots/05-my-courses.png)

> 截图为 `demo_student` 账号在默认离线配置（`LLM_PROVIDER=none`，规则降级）下的真实界面。

## 2. 核心能力

| 能力 | 说明 |
|---|---|
| 多智能体生成流水线 | 8 个阶段编排，每个智能体有独立输入/输出 Schema、失败降级路径与验证方式 |
| 异步生成运行时 | 数据库任务队列 + 租约（lease）+ fencing token + 只追加事件流，进程重启不丢任务；`Idempotency-Key` 去重 |
| RAG 知识库 | 内置领域知识库切片（含 sha256 manifest），支持关键词检索；混合检索可切换本地 BGE 向量 |
| 课件与沉浸式学习 | Reveal.js 播放、阅读模式、讲解联动、语音朗读、课件缩略图 |
| 测评与复习调度 | 练习判分、错题归集、基于 FSRS 的间隔复习与掌握度投影 |
| 生成来源可追溯 | 真实大模型（REAL_LLM）／规则降级（fallback）／演示数据（seed）全程显式标注，降级不伪装 |
| 管理与治理后台 | 用户、课程、知识点、知识库索引版本、审计日志、生成任务、质量评审等管理页面 |
| 双端一致 | 用户端与管理端共用同一套 API 契约与类型定义 |

## 3. 技术栈

**后端** — Python 3.13+ / FastAPI 0.115 / SQLAlchemy 2.0 / Alembic / Pydantic 2.10
鉴权 JWT + bcrypt，文档解析 pypdf·python-docx·python-pptx·BeautifulSoup，复习算法 fsrs，图像处理 Pillow。
LLM 走自实现 HTTP 客户端（不依赖 SDK），支持 `none`（离线规则降级）、`ollama`（本地模型）、`openai_compatible`（DeepSeek、SiliconFlow 等）。

**前端** — Vue 3.5 / Vite 6 / TypeScript 5.7 / Element Plus / TailwindCSS 4 / Pinia / Vue Router
课件播放 Reveal.js，图表 ECharts，Markdown markdown-it + sanitize-html。

**测试** — 后端 pytest（约 170 个测试文件，`TestClient` + `monkeypatch`）；前端 Vitest + jsdom；端到端 Playwright（自动拉起前后端与隔离 SQLite）。

**部署** — Docker Compose（MVP 4 服务 / 预生产 7 服务）+ Nginx，密钥通过 `_FILE` 挂载而非明文环境变量。

## 4. 目录结构

```
EduAgent/
├── backend/                    FastAPI 服务
│   ├── app/
│   │   ├── main.py             入口；lifespan 启动内嵌生成 worker
│   │   ├── agents/             智能体实现（每智能体一个文件）
│   │   ├── api/v1/             26 个业务路由模块
│   │   ├── services/           业务逻辑层
│   │   ├── models/             SQLAlchemy ORM
│   │   ├── schemas/            Pydantic 请求/响应模型
│   │   ├── llm/                大模型 HTTP 客户端（逐次请求计量）
│   │   ├── core/config.py      全部配置项与校验规则
│   │   └── data/               内置知识库、评估集、示例画像
│   ├── alembic/                36 个数据库迁移
│   ├── evals/                  评估框架（数据集、指标、报告）
│   ├── tests/                  pytest 测试套件
│   └── scripts/                种子、评估、预检与验收脚本
├── frontend/                   Vue 3 应用
│   ├── src/
│   │   ├── api/                Axios 接口层与类型定义
│   │   ├── views/              用户端与管理端页面
│   │   ├── components/         通用组件、课程组件、课件组件
│   │   ├── stores/             Pinia 状态
│   │   └── router/             路由与守卫
│   ├── e2e/                    Playwright 冒烟用例
│   └── offline/                单文件离线播放器构建
├── deploy/                     容器编排、Dockerfile、Nginx、备份脚本
├── docs/
│   ├── submission/             需求文档 / 部署文档 / 使用手册
│   └── competition/resources/  示例数据：学习者画像、开发用例、领域导读
└── scripts/                    本地启动辅助脚本
```

## 5. 快速开始

前置：**Python 3.13.x**、**Node.js ≥ 22.12**（Vite 6 要求）。

### 5.1 后端

```bash
cd backend
pip install -r requirements.txt
cp .env.example .env          # 首次运行；默认 LLM_PROVIDER=none，可完全离线
python -m alembic upgrade head
python -m uvicorn app.main:app --reload --port 8002
```

健康检查：<http://localhost:8002/api/v1/health>
接口文档：<http://localhost:8002/docs>

### 5.2 前端

```bash
cd frontend
npm install
cp .env.example .env          # 默认代理到 http://localhost:8002
npm run dev -- --port 3000
```

访问 <http://localhost:3000>。开发服务器已配置代理，前端不需要单独处理跨域。

### 5.3 演示账号与种子数据

```bash
cd backend
python scripts/seed_demo_data.py     # 写入演示账号、画像、课程与知识库索引
```

演示环境预置账号：

| 账号 | 角色 / 画像 | 口令 |
|---|---|---|
| `demo_student` | 通用学员 | 公开演示口令 |
| `demo_rag_beginner` | 零基础学习者 | 公开演示口令 |
| `demo_rag_backend_developer` | 后端开发者 | 公开演示口令 |
| `demo_rag_knowledge_operator` | 知识运营 | 公开演示口令 |
| `demo_admin` | 管理员（管理端） | **不公开**，由部署方单独设置 |

**公开演示口令（仅学员端）：`EduAgent@2026`**

口令策略：

- 变量：`DEMO_STUDENT_PASSWORD`（学员）、`DEMO_ADMIN_PASSWORD`（管理员）、`RAG_DEMO_SEED_PASSWORD`（三画像账号）
- **本地体验时，三个变量都由你自己设定**：学员口令可直接用上面的公开口令，管理端口令自己取一个不同的值即可（例如 `openssl rand -base64 12`），不需要向任何人索取——脚本是"创建"账号，不是"读取"已有账号
- `seed_demo_data.py` 会校验 `DEMO_ADMIN_PASSWORD` **不等于** `DEMO_STUDENT_PASSWORD`，相同则直接报错退出，防止把公开的学员口令复用到管理端
- 未设置变量时脚本报错退出，不会写入任何默认口令
- 对外演示部署时，管理端口令必须与学员口令不同且不公布；`APP_ENV=production|formal|competition` 下禁止执行通用种子

### 5.4 验证一次完整生成

登录后按下面路径走一遍，即可看到从"一句话目标"到"可播放课件"的全过程：

1. 首页输入学习目标 → 回答澄清问题 → 确认目标
2. 进入「课程生成」创建任务，状态依次为 `running`（progress 递增）→ `completed`
3. 打开生成结果：课件播放、练习、学习报告均可访问

脚本化验证时对应的接口：

```text
POST /api/v1/auth/login                        登录，取 access_token
POST /api/v1/goals/recognize                   目标识别，返回 learning_goal_id
POST /api/v1/goals/{id}/clarification          提交澄清答案
POST /api/v1/goals/{id}/confirm                确认目标（未确认时创建任务会返回 400）
POST /api/v1/generation/tasks                  创建生成任务，返回 task_id
GET  /api/v1/generation/tasks/{task_id}        轮询状态 / progress / current_stage
GET  /api/v1/generation/tasks/{task_id}/result 取生成结果
```

## 6. 配置说明

配置来源：`backend/.env`（由 `app/core/config.py` 中的自定义加载器读取，非 python-dotenv）。`get_settings()` 带 `lru_cache`，**修改 `.env` 后需重启进程**。

| 变量 | 作用 | 默认 |
|---|---|---|
| `APP_ENV` | 运行环境；`production` / `formal` / `competition` 会触发严格校验 | `development` |
| `DATABASE_URL` | 数据库连接；默认 SQLite，正式环境用 PostgreSQL | `sqlite:///./zhixue.db` |
| `SECRET_KEY` | JWT 签名密钥；严格模式下要求 ≥32 字节 | 占位符 |
| `LLM_PROVIDER` | `none` / `ollama` / `openai_compatible` | `none` |
| `OPENAI_COMPATIBLE_*` | 兼容端点的 BASE_URL / API_KEY / MODEL | 空 |
| `TTS_PROVIDER` | `none` / `mock` / `local_tts` / `siliconflow` / `mimo`；控制语音朗读 | `none`（朗读默认关闭） |
| `KNOWLEDGE_RETRIEVAL_MODE` | `keyword`（无需向量） / `hybrid`（需本地 BGE 模型） | `keyword` |
| `GENERATION_WORKER_*` | 生成 worker 的租约、心跳、轮询与恢复参数 | 见 `.env.example` |

完整配置项与校验规则见 `backend/app/core/config.py` 与 `backend/.env.example`。

> **凭据策略**：真实密钥一律只写入本地 `.env`（已被 `.gitignore` 排除）；正式环境通过 `_FILE` 后缀变量从挂载文件读取，仓库内不出现任何明文密钥。

### 6.1 接入真实大模型（获得真实的课程生成效果）

默认 `LLM_PROVIDER=none` 时全链路走规则降级：流程完整、结构正确，但内容是模板化产出，只能用来验证功能。要看到真实的课程生成质量，接入一个 OpenAI 兼容端点即可。

**方式一：云端兼容端点（DeepSeek / 硅基流动 等）**

```ini
# backend/.env
LLM_PROVIDER=openai_compatible
OPENAI_COMPATIBLE_BASE_URL=https://api.deepseek.com/v1
OPENAI_COMPATIBLE_API_KEY=sk-你的密钥
OPENAI_COMPATIBLE_MODEL=deepseek-chat
LLM_MAX_TOKENS=2048
LLM_TIMEOUT_SECONDS=120
```

**方式二：本地 Ollama（无需 API Key）**

```ini
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434/v1
OLLAMA_MODEL=deepseek-r1:8b-llama-distill-q4_K_M
```

改完 `.env` 后**必须重启后端**（配置带 `lru_cache`，只在进程启动时读取一次）。

**如何确认真的走了大模型**

| 观察点 | 规则降级 | 真实模型 |
|---|---|---|
| `GET /api/v1/health` → `llm_provider` | `none` | `openai_compatible` / `ollama` |
| 生成任务详情 `agent_trace[].status` | `fallback` | `ok` |
| 生成结果中的 `fallback` 字段 | `true` | `false` |
| 结果中的 `llm_provider` / `model_name` | 空 | 实际提供方与模型名 |

注意：`APP_ENV` 为 `formal` / `production` / `competition` 且使用真实 provider 时，启动校验还会要求配置计费参数（`FORMAL_GENERATION_PRICING_VERSION` 与 `*_CNY_MICROS_PER_MILLION_TOKENS`），否则进程无法启动。密钥只写本地 `.env`，已在 `.gitignore` 中。

## 7. 测试

```bash
# 后端全量（离线，不调用真实大模型）
cd backend
LLM_PROVIDER=none EMBEDDING_PROVIDER=none python -m pytest -q

# 单个模块
python -m pytest tests/test_generation.py -q

# 前端单元测试
cd frontend && npm test

# 前端端到端（自动拉起前后端与隔离数据库，无需手动启动服务）
cd frontend && npm run e2e

# 前端类型与构建检查
cd frontend && npm run lint && npm run build
```

## 8. 部署

```bash
docker compose --env-file <mvp.env> -f deploy/compose/mvp.compose.yml up -d
```

- `deploy/compose/mvp.compose.yml` — MVP 四服务（backend / frontend / postgres / nginx）
- `deploy/compose/preprod.compose.yml` — 预生产七服务（含独立 worker 与 TTS sidecar）
- `deploy/docker/` — 三个 Dockerfile；`deploy/nginx/` — 反向代理配置
- `deploy/scripts/backup.sh` — 数据库备份

Secret 文件准备方式见 `deploy/README.md` 与 `deploy/compose/mvp.env.example`。

## 9. 文档索引

| 文档 | 内容 |
|---|---|
| `docs/submission/需求文档_EduAgent.md` | 产品需求：角色、用例、功能边界 |
| `docs/submission/部署文档_EduAgent.md` | 本地与云端部署、参数、故障排查 |
| `docs/submission/使用手册_EduAgent.md` | 用户端与管理端操作指引 |
| `backend/README.md` | 接口流程、生成生命周期、LLM 配置细节 |
| `AGENTS.md` | 架构索引、开发约定、环境与测试要点 |
| `docs/competition/resources/rag-main-sample-v1/README.md` | 示例数据说明与来源标注 |

## 10. 数据与合规

1. 仓库内的学习者画像、学习记录、答题结果、开发用例**全部为合成数据**，不含真实个人信息；
2. 生成来源（真实大模型 / 规则降级 / 演示数据）在接口与界面中显式声明；
3. 未经实测的评估指标一律标注「未测量」，不给出推断数值；
4. 演示数据与正式数据按数据作用域（`formal` / `demo` / `test`）隔离。

## 11. 已知限制

- 默认 `LLM_PROVIDER=none` 时，智能体走规则降级路径，生成质量与真实模型存在差距，接口会如实标注来源（接入方式见 §6.1）；
- 规则降级时每个智能体会抛出 `LLMProviderDisabledError` 并立即兜底，控制台会打印堆栈，**属预期行为**，生成任务不会中断；
- 语音朗读默认关闭（`TTS_PROVIDER=none`），启用需配置 TTS provider 并准备对应依赖；
- `KNOWLEDGE_RETRIEVAL_MODE=hybrid` 需另行准备本地 BGE 模型快照，仓库不包含模型权重；
- 全新数据库首次启动时，健康检查中的 `knowledge_index.status` 可能显示 `degraded`，属索引生命周期视图的初始状态，不影响文件知识库的检索与生成；
- 生产级部署需自行提供 PostgreSQL、挂载 Secret 文件并配置计费参数。
