# 二维证据矩阵（执行方式 × Provider 角色 × 参与者真实性）

说明：`real_provider` 与 `human_learner` 证据需独立授权/新 Session/真人研究设计；无证据单元格一律显示 `unmeasured`，不得伪装为通过。

| 执行方式 | Provider 角色 | 参与者真实性 | 样本 | 通过 | 失败 | 超时 | fallback | 中止 | 状态 | 证据路径 |
|---|---|---|---|---|---|---|---|---|---|---|
| fallback | embedding | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | embedding | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| fallback | embedding | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | generation | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | generation | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| fallback | generation | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | media | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | media | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| fallback | media | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | none | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | none | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| fallback | none | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | parser | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | parser | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| fallback | parser | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | reranker | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| fallback | reranker | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| fallback | reranker | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | embedding | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | embedding | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| human_authored | embedding | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | generation | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | generation | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| human_authored | generation | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | media | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | media | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| human_authored | media | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | none | fixed_sample | 90 | 90 | 0 | 0 | 0 | 0 | PASS | backend/app/data/eval_sets/eval-set-v1.json |
| human_authored | none | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| human_authored | none | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | parser | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | parser | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| human_authored | parser | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | reranker | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| human_authored | reranker | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| human_authored | reranker | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | embedding | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | embedding | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| mock | embedding | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | generation | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | generation | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| mock | generation | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | media | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | media | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| mock | media | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | none | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | none | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| mock | none | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | parser | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | parser | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| mock | parser | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | reranker | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| mock | reranker | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| mock | reranker | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| offline_rule | embedding | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| offline_rule | embedding | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | embedding | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | generation | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| offline_rule | generation | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | generation | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | media | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| offline_rule | media | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | media | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | none | fixed_sample | 60 | 60 | 0 | 0 | 0 | 0 | PASS | app/data/eval_sets/evidence/stage13-retrieval-dev.json |
| offline_rule | none | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | none | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | parser | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| offline_rule | parser | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | parser | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | reranker | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| offline_rule | reranker | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| offline_rule | reranker | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | embedding | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | embedding | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | embedding | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | generation | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | generation | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | generation | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | media | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | media | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | media | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | none | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | none | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | none | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | parser | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | parser | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | parser | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | reranker | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | reranker | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| real_provider | reranker | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| seed | embedding | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | embedding | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| seed | embedding | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | generation | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | generation | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| seed | generation | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | media | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | media | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| seed | media | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | none | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | none | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| seed | none | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | parser | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | parser | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| seed | parser | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | reranker | fixed_sample | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |
| seed | reranker | human_learner | 0 | 0 | 0 | 0 | 0 | 0 | unmeasured |  |
| seed | reranker | simulated_student | 0 | 0 | 0 | 0 | 0 | 0 | not_applicable |  |

## 门禁引用

- FORMAL_PROVIDER_GATE=FORMAL_BLOCKED