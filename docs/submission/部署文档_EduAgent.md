# EduAgent 部署文档 v1.0

# 基于多智能体协同与 RAG 知识库的个性化课程生成与学习平台

---

## 1. 文档说明

| 项目 | 说明 |
|---|---|
| 文档名称 | 《EduAgent 部署文档 v1.0》 |
| 适用读者 | 负责云端/本地部署与运维的人员 |
| 配套文档 | 《需求文档 v1.0》《使用手册 v1.0》 |
| 仓库部署资产 | `deploy/`（Docker 包）、`start-project.bat`（本地一键）、`backend/.env.example`、`backend/alembic/` |

---

## 2. 部署形态总览

EduAgent 提供三种部署形态，按场景选择：

| 形态 | 适用场景 | 服务组成 | 数据库 | 入口 |
|---|---|---|---|---|
| **A. 云端 Docker（MVP 精简包）** | 首次上云、公开演示（推荐） | PostgreSQL + 迁移 + FastAPI（内嵌生成 worker）+ Nginx，共 4 服务 | PostgreSQL | `deploy/compose/mvp.compose.yml` |
| **B. 云端 Docker（预生产 formal 包）** | 含语音朗读的全量预生产 | 上述 + 独立生成 worker + TTS 侧车 + 工件清理 + 备份，共 7 服务 | PostgreSQL | `deploy/compose/preprod.compose.yml` |
| **C. Windows 本地一键** | 本地开发、比赛现场演示 | 直跑 uvicorn + Vite dev | SQLite | `start-project.bat` |

三种形态共用同一套后端代码与 Alembic 迁移；区别在于环境校验强度（`APP_ENV`）、数据库与外围服务。

> **重要**：`APP_ENV ∈ {production, formal, competition}` 时进入"保护模式"——强制 PostgreSQL、密钥只允许 `*_FILE` 文件挂载（明文配置直接拒绝启动）、SECRET_KEY ≥32 字节、真实模型 Provider 必须配置计价快照。这是有意设计（fail-closed），不要尝试绕过。

---

## 3. 系统架构与端口

### 3.1 架构（形态 B 全量包，形态 A 为其子集）

```text
                    公网 (HTTPS :443)
                         │
          ┌──────────────▼───────────────┐
          │  frontend-nginx               │  前端静态资源 + 反向代理
          │  /api/v1/ → http://backend:8080│  TLS 1.2/1.3
          └──────────────┬───────────────┘
          ┌──────────────▼───────────────┐
          │  backend (FastAPI/uvicorn)    │  业务 API + 8 阶段编排
          │  健康检查 /api/v1/health/ready │
          └──┬──────────┬──────────┬─────┘
   ┌─────────▼──┐ ┌─────▼──────┐ ┌─▼──────────────┐
   │ postgres   │ │ 生成 worker │ │ TTS 侧车(可选) │
   │ (B 包独立)  │ │ (A 包内嵌)  │ │ 离线模型卷      │
   └────────────┘ └────────────┘ └────────────────┘
   另有：migrate（一次性迁移）、artifact-reaper（工件清理）、backup（每日备份，仅 B 包）
```

### 3.2 端口约定

| 场景 | 后端 | 前端 | 说明 |
|---|---|---|---|
| 本地一键（形态 C） | **8002** | **3000**（Vite dev，固定端口） | `start-project.bat` |
| Docker（形态 A/B） | 8080（仅容器网络内） | 宿主 **443** → 容器 8443 | 对外只暴露 443 |
| 健康检查 | `/api/v1/health`、`/health/live`、`/health/ready` | — | 见第 9 章 |

### 3.3 关键设计约束

1. **无外部队列**：生成任务并发安全由数据库租约 + fencing token（lease_epoch/lease_token/heartbeat）保证，不依赖 Redis/Celery；
2. **迁移 fail-closed**：Alembic 迁移失败时后端拒绝启动；
3. **TTS 隔离与离线**：TTS 跑在独立容器（Python 3.12），主 API 进程不加载模型；镜像构建与运行期均禁止联网下载（离线 wheelhouse + 模型卷 sha256 校验）；
4. **同源反代**：前端与 API 同域（nginx 反代 `/api/v1/`），无跨域问题；后端 `CORS_ORIGINS` 固定为站点域名。

---

## 4. 环境要求

| 项目 | 要求 |
|---|---|
| 服务器 | 64 位 Linux（形态 A/B）；Windows 10/11（形态 C） |
| Docker | Docker Engine + Compose 插件（形态 A/B） |
| 运行时（形态 C） | Python **3.13.x**（代码使用 `typing.Self`，低于 3.11 无法运行）、Node ≥22.12 |
| 网络 | 公网域名已解析；443 端口开放（形态 A/B） |
| 大模型 API | OpenAI 兼容端点（如 DeepSeek/SiliconFlow）的 BASE_URL + API Key + 模型名 |
| 磁盘 | ≥20GB（不含 TTS 模型卷；TTS 模型卷另需约 2–3GB） |

---

## 5. 形态 A：云端 Docker 部署（MVP 精简包，推荐）

该包只运行 PostgreSQL、数据库迁移、单进程 FastAPI（内嵌生成 worker）和前端 Nginx，明确关闭 TTS、语音 Provider、Embedding/重排与独立任务队列，适合首个公开版本。

### 5.1 第 1 步：准备非密配置

在仓库之外的运维目录（如 `/opt/eduagent/`）创建 `mvp.env`，可参考 `deploy/compose/mvp.env.example`：

```sh
EDUAGENT_PUBLIC_HOST=learn.example.com        # 站点域名，同时是后端唯一 CORS origin
EDUAGENT_BUILD_SHA=<40 位仓库冻结提交 SHA>
EDUAGENT_SECRETS_DIR=/opt/eduagent/secrets    # 绝对路径
FORMAL_V2_RECEIPT_PUBLIC_KEY=<base64 Ed25519 公钥>
POSTGRES_DB=eduagent
POSTGRES_USER=eduagent

# —— AI Provider（真实接入时填写）——
LLM_PROVIDER=openai_compatible
OPENAI_COMPATIBLE_BASE_URL=https://api.deepseek.com   # 示例
OPENAI_COMPATIBLE_MODEL=deepseek-chat
# API Key 不写在这里，见 5.2 的 provider_api_key
# 真实 Provider 必须提供计价快照（版本号 + 输入/输出单价，整数，单位：CNY 微/百万 token）
FORMAL_GENERATION_PRICING_VERSION=2026-09
FORMAL_GENERATION_INPUT_CNY_MICROS_PER_MILLION_TOKENS=<输入单价>
FORMAL_GENERATION_OUTPUT_CNY_MICROS_PER_MILLION_TOKENS=<输出单价>

# 零调度默认（不接模型也能跑通界面与规则生成）：
# LLM_PROVIDER=none TTS_ENABLED=false
```

### 5.2 第 2 步：准备 Secret 文件

在 `EDUAGENT_SECRETS_DIR` 指向的目录中创建以下文件，**每个文件只含一个值**，权限限制为部署用户可读：

| 文件名 | 内容 |
|---|---|
| `database_url` | `postgresql+psycopg://eduagent:<URL编码密码>@postgres:5432/eduagent` |
| `postgres_password` | 数据库密码（与上一条对应） |
| `jwt_secret` | JWT 签名密钥（≥32 字节随机串） |
| `provider_api_key` | 大模型 Provider API Key |
| `formal_v2_receipt_signing_key` | Ed25519 回执签发私钥 |
| `formal_v2_execution_ticket_secret` | 执行票据 HMAC 密钥（与上一条不得互相派生） |
| `formal_provider_session_ticket_secret` | Provider 会话票据 HMAC 密钥（同样独立） |
| `tls_certificate.pem` / `tls_private_key.pem` | 站点 TLS 证书与私钥 |

> 任何 Secret 与实际 `.env` 不得提交 Git。

### 5.3 第 3 步：静态预检

```bash
docker compose --env-file /opt/eduagent/mvp.env \
  -f deploy/compose/mvp.compose.yml config --quiet
```

无输出即通过（`${VAR:?}` 强制变量缺失会在此报错）。

### 5.4 第 4 步：构建并启动

```bash
docker compose --env-file /opt/eduagent/mvp.env \
  -f deploy/compose/mvp.compose.yml build

docker compose --env-file /opt/eduagent/mvp.env \
  -f deploy/compose/mvp.compose.yml up -d
```

启动顺序由 compose 依赖链自动保证：**postgres(healthy) → migrate（alembic upgrade head）→ backend(healthy) → nginx**。迁移失败会阻止后端启动；后端 readiness 未通过会阻止前端依赖就绪。

### 5.5 第 5 步：初始化演示数据（可选）

```bash
# 在 backend 容器内执行种子脚本（幂等，可重复执行）
docker compose --env-file /opt/eduagent/mvp.env \
  -f deploy/compose/mvp.compose.yml exec backend \
  python scripts/seed_demo_data.py
```

种子脚本读取 `DEMO_STUDENT_PASSWORD` / `DEMO_ADMIN_PASSWORD` / `RAG_DEMO_SEED_PASSWORD` 等环境变量提供演示账号密码（见第 7.6 节）。

---

## 6. 形态 B：预生产 formal 包（含 TTS 全量）

在形态 A 基础上增加：独立生成 worker（外部进程 + 健康探测）、Kokoro TTS 侧车、工件清理 reaper、每日备份（pg_dump + 工件 sha256 清单，保留 7 天）。compose 文件为 `deploy/compose/preprod.compose.yml`。

在形态 A 步骤之外，额外准备：

1. **12 个 secret 文件**（在形态 A 的 9 个基础上增加 `tts_internal_token`、`worker_health_token`、`pgpass`）；
2. **TTS 离线 wheelhouse**（`deploy/tts-wheelhouse/`，仓库不含二进制，需在 linux/amd64 + Python 3.12 环境预下载）：

   ```bash
   pip download -r deploy/tts-requirements.txt -d deploy/tts-wheelhouse/
   ```

3. **Kokoro 模型卷**（external Docker volume，名字由 `KOKORO_MODEL_VOLUME` 指定）：卷内为单一模型快照，含 `eduagent-kokoro-manifest.json`、`config.json`、`kokoro-v1_0.pth`、`voices/zf_xiaobei.pt` 等；manifest 记录逐文件 sha256，`KOKORO_MODEL_REVISION` 必须与之完全一致。缺失/被改动时 TTS 侧车返回 503，**绝不联网回退下载**；
4. **预检脚本**（零调度校验，在 backend 目录执行）：

   ```bash
   python -m scripts.preprod_deploy_preflight --compose deploy/compose/preprod.compose.yml
   ```

   该脚本要求 `LLM_PROVIDER/TUTOR_PROVIDER/EMBEDDING_PROVIDER` 均为 none、检索模式为 keyword、TTS 关闭，否则 exit 2（用于验证离线部署包本身的完整性；真实接入按需另行配置）；
5. **离线回归**（可选但建议）：

   ```bash
   LLM_PROVIDER=none EMBEDDING_PROVIDER=none python -m pytest \
     backend/tests/test_preprod_runtime.py backend/tests/test_preprod_compose_static.py -q
   ```

---

## 7. 形态 C：Windows 本地一键启动（开发/现场演示）

### 7.1 一键启动

```bat
start-project.bat            # 启动（端口占用时报错）
start-project.bat --reuse    # 服务已存活（健康检查通过）则复用
start-project.bat --restart  # 强制结束占用 8002/3000 的进程后启动
start-project.bat --check    # 只做环境体检，不启动
```

脚本自动完成：环境检查 → 创建/复用 `backend\.venv` → 安装依赖 → **`python -m alembic upgrade head`** → 写入演示种子（5 个账号）→ 新窗口启动 uvicorn（8002）与 Vite（3000）→ 自动打开浏览器。

### 7.2 前置条件

- Python 3.13.x、Node ≥22.12；
- `backend/.env` 按需配置（参考 `backend/.env.example`）。最小可运行配置：

```ini
APP_ENV=development
DATABASE_URL=sqlite:///./eduagent.db
SECRET_KEY=change-me-for-local-development-only
# 真实模型接入（示例为 OpenAI 兼容端点）
LLM_PROVIDER=openai_compatible
OPENAI_COMPATIBLE_BASE_URL=<端点>
OPENAI_COMPATIBLE_API_KEY=<Key>
OPENAI_COMPATIBLE_MODEL=<模型名>
# RAG 检索（与已构建索引一致，首次 RAG 请求时才校验，务必与索引键匹配）
KNOWLEDGE_BASE_ID=eduagent-rag-demo
KNOWLEDGE_DATA_SCOPE=demo
KNOWLEDGE_INDEX_KEY=canonical-keyword
```

### 7.3 手动分步启动（等价于脚本行为）

```bash
# 后端
cd backend
python -m venv .venv && .venv\Scripts\activate      # Windows
pip install -r requirements.txt
python -m alembic upgrade head
python scripts/seed_demo_data.py
python -m uvicorn app.main:app --reload --port 8002

# 前端（新终端）
cd frontend
npm install
npm run dev -- --port 3000
```

### 7.4 配置注意事项

1. `backend/.env` 由应用自带的解析器加载（`os.environ.setdefault` 语义）——**修改 .env 后必须重启进程**；
2. `get_settings()` 带 `@lru_cache`，测试中覆盖 settings 需成对 `cache_clear`；
3. `KNOWLEDGE_BASE_ID / KNOWLEDGE_DATA_SCOPE / KNOWLEDGE_INDEX_KEY` 必须与实际已构建索引一致（无启动期自检，首次 RAG 请求才报错）；
4. `KNOWLEDGE_RETRIEVAL_MODE=hybrid` 时必须同时配置 `EMBEDDING_PROVIDER=local_bge` 与 `EMBEDDING_MODEL_PATH`（本地 BGE 模型快照路径），并安装 `requirements-retrieval.txt`；
5. 前端无需创建 `frontend/.env`：Vite 开发代理默认指向 `http://localhost:8002`；
6. 前端 Mock/Seed 开关（`VITE_USE_MOCK` 等）保持关闭；生产构建下这些开关会被强制拦截并显示告警条。

### 7.5 演示数据种子说明

`python scripts/seed_demo_data.py` 为幂等 upsert，两种模式：

| 模式 | 开关 | 产出 |
|---|---|---|
| RAG 三画像演示 | `ENABLE_RAG_DEMO_SEED=true` + `RAG_DEMO_SEED_{BEGINNER,BACKEND_DEVELOPER,KNOWLEDGE_OPERATOR}_USERNAME` + `RAG_DEMO_SEED_PASSWORD` | 3 个画像账号（beginner/backend_developer/knowledge_operator） |
| 通用演示 | 默认 | `demo_student`、`demo_admin` + 3 门预置课程（含课件/指南/测试题/学习路径）与 Agent 日志 |

密码通过环境变量提供：`DEMO_STUDENT_PASSWORD` 为公开展示的学员口令，`DEMO_ADMIN_PASSWORD` 必须与之不同、由部署方单独保管；种子脚本会校验二者不能相同，相同则拒绝执行。`production/formal/competition` 环境下禁止执行通用种子。

---

## 8. 数据库与迁移

| 事项 | 说明 |
|---|---|
| 开发库 | SQLite（`DATABASE_URL=sqlite:///./eduagent.db`） |
| 生产库 | PostgreSQL（保护环境强制 `postgresql+` 前缀；驱动 psycopg 已在依赖内） |
| 迁移 | `backend/alembic/versions/` 共 36 个迁移；连接串来自 `DATABASE_URL`（alembic.ini 中为占位） |
| 执行 | 本地：启动前 `python -m alembic upgrade head`；Docker：一次性 `migrate` 服务自动执行 |
| 校验 | `/api/v1/health/ready` 校验源码 head 与库中 `alembic_version` 对齐，不一致返回 503 `migration_not_at_head` |
| 备份 | 形态 B 内置每日 `pg_dump`（custom 格式）+ 工件 sha256 清单，保留 7 天；形态 A 建议开启云盘快照 |

---

## 9. 部署验证

### 9.1 健康检查端点

| 端点 | 检查内容 | 通过标准 |
|---|---|---|
| `GET /api/v1/health/live` | 进程存活 | HTTP 200 |
| `GET /api/v1/health/ready` | 五组件聚合：数据库、迁移对齐、生成 worker、工件存储、TTS | 全部 ready/disabled → 200；任一异常 → 503 + 原因 |
| `GET /api/v1/health` | 汇总状态 + worker/知识索引/检索摘要 | 200（degraded 不失败，但可看原因码） |

### 9.2 命令行验证

```bash
# Docker 形态
docker compose --env-file <env> -f deploy/compose/<包名>.compose.yml ps   # 各服务 healthy
curl --fail https://<域名>/api/v1/health/live
curl --fail https://<域名>/api/v1/health/ready

# 本地形态
curl --fail http://localhost:8002/api/v1/health
```

### 9.3 浏览器真实用户验收

按下列顺序走一遍（不能只看 HTTP 200）：

```text
打开站点 → 注册/登录 → 输入学习目标 → 目标识别/澄清 → 大纲确认
→ 生成完整课程 → 打开课件学习 → 完成练习/测验 → 返回学习中心查看掌握度
```

**真实 LLM 验收要点**：进入管理端「生成任务」查看任务终态为 completed、阶段执行方式为 REAL_LLM（而非 fallback）、课程已持久化、Provider 调用计数与成本有记录。若模型未配置，系统会以规则降级完成任务并如实标注 fallback——这属于正常降级而非故障，但**正式演示必须确认走的是真实 Provider**。

### 9.4 管理端检查

管理员登录 → 总览看板有数据 → 知识治理可查询文档与检索记录 → 审计中心有登录事件。

---

## 10. 环境变量参考

> 完整清单见 `backend/.env.example` 与 `backend/app/core/config.py`。此处按组摘录常用项。

### 10.1 应用与安全

| 变量 | 说明 | 默认 |
|---|---|---|
| `APP_ENV` | development / competition_local / production / formal / competition | development |
| `DATABASE_URL`（或 `_FILE`） | 连接串 | sqlite:///./zhixue.db |
| `SECRET_KEY`（或 `_FILE`） | JWT 密钥 | 本地默认值（生产强制 ≥32B 且 `_FILE`） |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 令牌有效期 | 120 |
| `CORS_ORIGINS` | 跨域白名单（生产设为站点域名） | 本地四项 |

### 10.2 生成 LLM / 审计模型 / AI 导师

| 变量 | 说明 | 默认 |
|---|---|---|
| `LLM_PROVIDER` | none / ollama / openai_compatible | none（规则降级） |
| `OPENAI_COMPATIBLE_BASE_URL/MODEL` | OpenAI 兼容端点与模型 | 空 |
| `OPENAI_COMPATIBLE_API_KEY`（或 `_FILE`） | API Key | 空 |
| `LLM_TIMEOUT` / `LLM_MAX_TOKENS` / `LLM_TEMPERATURE` | 单请求超时 180s / 4096 / 0.1 | — |
| `LLM_MAX_ATTEMPTS` / `LLM_STRUCTURED_MAX_MODEL_REPAIRS` | 重试与结构化修复（formal 包强制 1/0） | 3 / 1 |
| `LLM_TASK_MAX_PROVIDER_REQUESTS` / `..._SECONDS` | 单任务调用预算 / 死线 | 48 / 1200 |
| `AUDIT_PROVIDER/MODEL/BASE_URL/API_KEY` | 独立审计模型组（与生成隔离） | none |
| `TUTOR_PROVIDER/MODEL/...` | AI 导师组（含限流/预算/计价） | none |

### 10.3 检索 / 生成 Worker / 存储

| 变量 | 说明 | 默认 |
|---|---|---|
| `KNOWLEDGE_RETRIEVAL_MODE` | keyword / hybrid | keyword |
| `KNOWLEDGE_BASE_ID` / `KNOWLEDGE_DATA_SCOPE` / `KNOWLEDGE_INDEX_KEY` | 知识库定位三元组（须与索引一致） | eduagent-rag-demo / formal / canonical-keyword |
| `EMBEDDING_PROVIDER` / `EMBEDDING_MODEL_PATH` | hybrid 必须为 local_bge + 本地模型路径 | none |
| `GENERATION_WORKER_ENABLED` / `GENERATION_WORKER_EXTERNAL` | worker 开关 / 外部进程模式 | true / false |
| `GENERATION_WORKER_HEALTH_URL` / `GENERATION_WORKER_HEALTH_TOKEN` | 外部 worker 健康探测（Docker 用） | 空 |
| `ARTIFACT_STORAGE_ROOT` | 工件根目录（formal 需绝对路径） | 空（用本地 data 目录） |

### 10.4 TTS（形态 B）

| 变量 | 说明 | 默认 |
|---|---|---|
| `TTS_ENABLED` / `TTS_PROVIDER` | 总开关 / none·mock·local_tts·siliconflow·mimo | false / none |
| `KOKORO_TTS_URL` / `KOKORO_TTS_INTERNAL_TOKEN` | 侧车地址 / HMAC 令牌 | http://tts:8088 / 空 |
| `KOKORO_MODEL_DIR` / `KOKORO_MODEL_REVISION` / `KOKORO_MODEL_MANIFEST_SHA256` | 模型卷与锁定哈希 | Docker 内 /models |
| `SILICONFLOW_TTS_API_KEY` / `MIMO_TTS_API_KEY` | 云 TTS Key（明文 env 形式） | 空 |

### 10.5 演示种子

| 变量 | 说明 |
|---|---|
| `DEMO_STUDENT_PASSWORD` / `DEMO_ADMIN_PASSWORD` | demo_student / demo_admin 密码 |
| `ENABLE_RAG_DEMO_SEED` + `RAG_DEMO_SEED_*_USERNAME` + `RAG_DEMO_SEED_PASSWORD` | 三画像演示账号 |

### 10.6 Compose 专用变量（缺失即无法 `config`）

`EDUAGENT_PUBLIC_HOST`、`EDUAGENT_BUILD_SHA`、`EDUAGENT_SECRETS_DIR`；形态 B 另有 `KOKORO_MODEL_VOLUME`、`KOKORO_MODEL_REVISION`、`KOKORO_MODEL_MANIFEST_SHA256`。

---

## 11. 常见问题与排查

| 现象 | 可能原因 | 处理 |
|---|---|---|
| `config --quiet` 报错 | Compose 强制变量缺失 | 补齐 `EDUAGENT_*` 等变量 |
| 后端不启动，日志见迁移错误 | Alembic 迁移失败（fail-closed） | 查 migrate 服务日志；确认数据库可达与版本兼容 |
| `/health/ready` 503 `migration_not_at_head` | 库版本与代码不一致 | 重跑迁移；确认只有一个 head |
| 明文配置被拒 | 处于保护模式（production/formal/competition） | 按第 5.2 节改为 `_FILE` 挂载 |
| SECRET_KEY 校验失败 | 长度 <32 字节或等于默认值 | 生成 32+ 字节随机串 |
| 生成任务失败：预算/死线 | 达到 48 次调用或 1200s 死线 | 缩小学习目标；检查模型端点时延 |
| 生成结果是 fallback 而非 REAL_LLM | LLM 未配置或调用失败 | 检查 `OPENAI_COMPATIBLE_*` 三项与 Key 有效性；该结果会如实标注 |
| 首次 RAG 请求报知识库/索引错误 | `KNOWLEDGE_*` 三元组与实际索引不一致 | 在管理端知识运营核对索引键与作用域后重建/激活索引 |
| TTS 侧车 503 | 模型卷缺失或 manifest 哈希不符 | 校对 `KOKORO_MODEL_*` 与卷内容；系统不会联网下载 |
| 前端白屏 / 401 循环 | 后端未就绪或 JWT 密钥变更 | 先过 `/health/ready`；更换 SECRET_KEY 后用户需重新登录 |
| 端口被占用（本地形态） | 8002/3000 被占 | `start-project.bat --restart` 或释放端口 |

---

## 12. 安全基线说明

1. **机密管理**：全部密钥走文件挂载（`*_FILE`），不进镜像、不进 Git；公钥类（Ed25519 公钥）可用明文 env；
2. **容器加固**：应用容器 `read_only` rootfs、`cap_drop: ALL`、`no-new-privileges`、tmpfs `/tmp`；仅 nginx 对外暴露 443；
3. **传输**：TLS 1.2/1.3；nginx 附带 `X-Content-Type-Options` 等安全响应头；
4. **审计**：管理员操作 append-only 审计 + 负载 sha256 完整性哈希；Provider 调用计数与成本留痕；
5. **同意制**：TTS 与学习记忆均需用户显式同意，同意记录不可篡改、可撤回；
6. **备份**：形态 B 每日备份保留 7 天；生产环境建议叠加云盘快照与异地备份。

---

## 13. 首版边界说明

- MVP 包不含 TTS 与独立 worker；如需"边学边生成 + 语音朗读"完整体验，使用形态 B；
- 正式发布门禁（formal gate）独立评估，不因部署成功、健康检查通过或离线测试通过而自动变为通过；
- 横向扩容（多 worker、外部队列）为后续迭代方向，当前单机部署已满足比赛演示与中小规模访问。

---

*文档版本：v1.0 ｜ 编制日期：2026-09-05 ｜ 适用分支：feat/plan-v1-handoff ｜ 部署资产：deploy/（Docker）、start-project.bat（本地）*
