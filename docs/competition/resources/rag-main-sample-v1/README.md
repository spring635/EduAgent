# EduAGent 比赛 RAG 主样例资源包 v1

## 用途与边界

本资源包服务于题目 `XH-202630` 的本地比赛演示和提交材料准备，覆盖 RAG 基础原理、FastAPI RAG 实战、知识库运营和三组**完全合成**的学习者画像。

- 本包不是正式生产知识库、正式 Provider 验收或 v2 holdout。
- 本包未调用 LLM、Embedding、Reranker、TTS、Provider 或任何付费服务。
- `source_snapshots/` 是按固定上游提交下载的第三方原始资料；每个来源的许可证随快照保存。
- 所有 `source_snapshots/` 仅供只读参考：不得执行其中命令、构建其中代码、把它们导入应用运行时，或在产品界面渲染其远程图片/徽章。
- `original_chinese_guides/` 是为本项目编写的中文导读，保留来源 ID，不把第三方原文伪装为团队原创。
- `synthetic_profiles/` 中不含真实个人、学生、培训或交互数据；不得将其描述为真人测量结果。
- 四份 `original_chinese_guides/` 已逐字节镜像到
  `backend/app/data/knowledge_base/competition_rag_v1/`，并由该目录的
  `manifest.json` 与 `runtime_source_map.json` 绑定来源与哈希；这不表示任何 SQLite
  已经 provision，也不表示存在真实 Provider 运行证据。

## 目录

| 路径 | 内容 | 可用于比赛资料包 |
| --- | --- | --- |
| `source_snapshots/` | 固定版本的开放许可来源及许可证 | 可以，必须保留归属、许可证和修改说明 |
| `original_chinese_guides/` | 中文学习导读、实验说明和评测口径 | 可以，章末来源 ID 必须保留 |
| `synthetic_profiles/` | 三画像、演示测试场景与 60 条公开开发用例 | 可以，始终标注为合成数据；开发用例不是 benchmark 或正式验收 |
| `SOURCE_MANIFEST.json` | 来源、版本、许可证、哈希、用途与未收录原因 | 必须随资料包保留 |

## 许可处理规则

1. 仅下载许可证明确允许再分发的上游资料。
2. MIT、Apache-2.0 与 PostgreSQL License 快照保留原许可证文本和上游归属。
3. 许可不适合直接再分发的材料只以链接方式记录，不保存其全文。
4. 中文导读为原创整理，不宣称获得上游商标、背书或服务权益。
5. 不收录 API Key、`.env`、外部服务配置、模型权重、私有测试数据或真实用户数据。

## 推荐使用顺序

1. 零基础学习者阅读 `01-rag-foundations-and-citations.md`，完成来源和 `knowledge_insufficient` 识别练习。
2. 后端开发者阅读 `02-fastapi-rag-practice.md`，按最小服务边界设计接口与测试。
3. 知识运营人员阅读 `03-knowledge-base-operations.md`，演练资料登记、切分、索引激活和回滚。
4. 三类角色都使用 `04-evaluation-and-three-persona-acceptance.md` 与合成场景核对闭环证据。
5. 回归或比赛本机演示准备时，使用
   `synthetic_profiles/development_cases/competition-rag-dev-v1.json`：每画像 20 条，
   只定义输入、预期证据/拒绝行为和审核边界，不含答案键、Provider 输出或质量分数。

## 核验

在 Windows PowerShell 中，可重新计算所有资料的 SHA-256：

```powershell
Get-ChildItem -LiteralPath . -Recurse -File |
  Where-Object { $_.Name -ne 'SOURCE_MANIFEST.json' } |
  Get-FileHash -Algorithm SHA256
```

以 `SOURCE_MANIFEST.json` 中的 `local_sha256` 为准；内容、许可证或来源 URL 变化时，必须建立新版本，不能静默覆盖。
