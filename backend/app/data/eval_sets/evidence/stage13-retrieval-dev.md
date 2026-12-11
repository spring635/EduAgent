# Stage 13 评测报告（run s13-development-retrieval-9f642390c09a）

- 数据集：`eval-set-v1` v1
- 数据集 SHA-256：`408a0f95dbc2c13c766fb69d1bded2055f364a2f2571cba4fba944df1bab3e68`
- split：`development`；维度：`retrieval`
- 真值四维：execution_mode=`offline_rule`，provider_role=`none`，participant_authenticity=`fixed_sample`，data_scope=`test`
- 生成时间：`2026-08-05T04:56:07Z`

## 结果统计

| outcome | 数量 |
|---|---|
| aborted | 0 |
| failed | 0 |
| fallback | 0 |
| passed | 60 |
| skipped | 0 |
| timeout | 0 |
| **denominator** | **60** |

## 指标

| 指标 | 值 | 分母 | 门禁 | 说明 |
|---|---|---|---|---|
| citation_accuracy | 1.0000 | 53 | 未测量/NA | no numeric gate (informational) |
| citation_coverage | 1.0000 | 53 | PASS | pass |
| invalid_citation_rate | 0.0000 | 57 | PASS | pass |
| knowledge_insufficient_accuracy | 1.0000 | 60 | PASS | pass |
| mrr_at_5 | 1.0000 | 53 | 未测量/NA | no numeric gate (informational) |
| recall_at_3 | 1.0000 | 53 | 未测量/NA | no numeric gate (informational) |

## 失败案例

- （无失败案例或本运行不输出案例明细）

## 不可宣称说明

Metrics reported as 'unmeasured' lack the required evidence (real provider / human learner / formal chain) and MUST NOT be claimed as passed.