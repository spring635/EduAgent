# EduAgent 云端 MVP 部署

此部署包面向首个小规模公开版本，只运行 PostgreSQL、数据库迁移、单进程
FastAPI（内嵌生成 worker）和前端 Nginx。它明确关闭 TTS、语音 Provider、
Embedding/Reranker 和独立任务队列。

## 1. 服务器前提

- 64 位 Linux，已安装 Docker Engine 与 Docker Compose 插件。
- 公网域名已解析到服务器。
- 443 端口可访问。
- 持久化 Docker volume 有磁盘快照或云盘备份策略。

## 2. 准备非秘密配置

复制 `deploy/compose/mvp.env.example` 到 Git 仓库之外的运维目录，填写实际域名、
冻结提交 SHA、Provider 地址/模型和经过复核的计价快照。示例中的零价格不能用于
真实上线计费记录。

## 3. 准备 Secret 文件

在 `EDUAGENT_SECRETS_DIR` 指向的绝对目录中创建以下文件，并限制为部署用户可读：

- `database_url`
- `postgres_password`
- `jwt_secret`
- `formal_v2_receipt_signing_key`
- `formal_v2_execution_ticket_secret`
- `formal_provider_session_ticket_secret`
- `provider_api_key`
- `tls_certificate.pem`
- `tls_private_key.pem`

`database_url` 必须使用 PostgreSQL，例如
`postgresql+psycopg://eduagent:<URL编码密码>@postgres:5432/eduagent`，其中密码与
`postgres_password` 对应。不要把任何 Secret 或实际 `.env` 提交到 Git。

## 4. 静态预检与启动

从仓库根目录执行，`/opt/eduagent/mvp.env` 替换为实际的运维配置路径：

```bash
docker compose --env-file /opt/eduagent/mvp.env \
  -f deploy/compose/mvp.compose.yml config --quiet

docker compose --env-file /opt/eduagent/mvp.env \
  -f deploy/compose/mvp.compose.yml build

docker compose --env-file /opt/eduagent/mvp.env \
  -f deploy/compose/mvp.compose.yml up -d
```

数据库迁移失败会阻止后端启动；后端 readiness 未通过会阻止前端变为健康依赖。

## 5. 上线核验

```bash
docker compose --env-file /opt/eduagent/mvp.env \
  -f deploy/compose/mvp.compose.yml ps

curl --fail --show-error https://learn.example.com/api/v1/health/live
curl --fail --show-error https://learn.example.com/api/v1/health/ready
```

随后在浏览器按“注册/登录 → 输入学习目标 → 生成完整个人课程 → 打开课件 →
完成练习 → 返回学习中心”的顺序做一次真实用户验收。真实 LLM 验收必须单独授权，
并检查最终任务状态、fallback、课程持久化和 Provider 证据，不能只看 HTTP 200。

## 6. 首版边界

- TTS 和所有朗读入口不属于上线功能。
- `generation_mode=full`、`course_variant=personal` 是普通学习者主路径。
- 正式发布与既有 Formal gate 保持独立，不因本部署包、离线测试或健康检查而变为 GO。
- 本 Compose 不包含应用内备份、artifact reaper 或横向扩容；公开流量进入前至少启用
  云盘快照，后续再按容量与恢复目标补齐备份和多进程 worker。
