---
title: FastAPI RAG 实战：最小服务、异步边界与测试
audience: Python/后端开发者
document_type: 原创中文导读
source_ids:
  - SRC-FASTAPI-FIRST-STEPS-ZH
  - SRC-FASTAPI-ASYNC-ZH
  - SRC-FASTAPI-SQL-DATABASES-ZH
  - SRC-PGVECTOR-PYTHON-RAG
  - SRC-PGVECTOR-PYTHON-HYBRID-RRF
---

# FastAPI RAG 实战：最小服务、异步边界与测试

## 1. 先定义服务边界

RAG 服务最小可演示边界不是“一个聊天接口”，而是可检查的输入、检索、引用和错误状态。建议拆成以下逻辑接口：

| 能力 | 输入 | 成功输出 | 失败输出 |
| --- | --- | --- | --- |
| 提问 | 问题、课程/画像上下文 | 回答、引用摘要、审核状态 | 参数校验错误 |
| 检索 | 问题、作用域、Top-K | 候选片段与检索元数据 | `knowledge_insufficient` |
| 生成任务 | 已验证输入与目标 | 任务 ID、进度、最终资源 | 明确失败原因，不发布半成品 |
| 学习反馈 | 题目结果、学习动作 | 画像/推荐的受控投影 | 仅 observation，证据不足不更新 |

FastAPI 的路径操作、请求模型与自动生成的 OpenAPI 文档适合把上述边界展示给评审。[SRC-FASTAPI-FIRST-STEPS-ZH]

## 2. 一个最小的 RAG 处理过程

以下是教学用伪代码，刻意省略任何 Provider Key、模型调用和数据库密码：

```python
def answer_question(request):
    candidates = retrieve(request.question, scope=request.course_scope, top_k=5)
    evidence = select_supported_chunks(candidates, request.learning_goal)
    if not evidence:
        return {
            "status": "knowledge_insufficient",
            "answer": None,
            "citations": [],
        }

    draft = generate_from_evidence(evidence, request.learning_goal)
    review = review_claims(draft, evidence)
    return publish_only_if_supported(draft, evidence, review)
```

这里的重点不是函数名，而是顺序：先确定证据，再生成，再审核；审核不通过不发布成品。

## 3. 同步与异步的选择

网络、数据库、文件系统和外部 API 都是 I/O 边界。FastAPI 可以让异步函数等待支持 `await` 的库；对于不支持异步的数据库或 CPU 密集型任务，不能仅把函数改成 `async def` 就假定性能问题消失。[SRC-FASTAPI-ASYNC-ZH]

在比赛演示中，生成任务应采用可轮询的状态而不是长时间占住浏览器请求：

```text
创建任务 -> 返回 task_id -> 查询进度 -> 终态展示资源或失败原因
```

这也使多 Agent 的诊断、生成、审核与仲裁阶段能被清楚展示。

## 4. 数据与检索设计

开发者应为资料、切片、索引和课程资源保留独立标识；不要只把一段文字存进一个大字段。可选的向量检索实现需要明确存储向量、查询距离、过滤元数据和索引策略。`pgvector-python` 的 RAG 与 RRF 示例可作为后续实验参考，但不是当前比赛演示的必选依赖。[SRC-PGVECTOR-PYTHON-RAG] [SRC-PGVECTOR-PYTHON-HYBRID-RRF]

当前本地演示可以把关键词检索作为稳定基线，并用同一测试集比较它与后续增强方案；不要因为接口返回 200 就把结果称为“检索质量合格”。

## 5. 开发者验收清单

- 请求 DTO 不包含答案键、私有文档全文、密钥或内部审计哈希。
- 每个生成任务都可看到来源状态、是否降级、是否使用 fallback。
- 检索为空、引用不足、审核拒绝、任务超时分别有不同状态码或状态字段。
- 单元测试覆盖：正常命中、无依据、跨作用域资料、重复请求、审核拒绝。
- 真实 Provider 与 seed/mock/fallback 的来源状态分开显示；本地测试通过不等于现场真实生成已验证。

## 参考来源

- `SRC-FASTAPI-FIRST-STEPS-ZH`：FastAPI 路径操作、开发服务器和 OpenAPI 的官方中文资料。
- `SRC-FASTAPI-ASYNC-ZH`：FastAPI 异步、并发与 I/O 边界的官方中文资料。
- `SRC-FASTAPI-SQL-DATABASES-ZH`：数据库会话、模型和测试的官方中文资料。
- `SRC-PGVECTOR-PYTHON-RAG`、`SRC-PGVECTOR-PYTHON-HYBRID-RRF`：开放许可的 Python 实验样例，仅作学习参考。
