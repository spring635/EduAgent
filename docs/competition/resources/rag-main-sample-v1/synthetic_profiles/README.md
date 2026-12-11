# 合成画像与测试场景

本目录内的所有人物、学习记录、答题结果、偏好和任务数据均由项目团队合成，用于比赛演示、单元测试设计和录屏脚本准备。

- 不包含真实姓名、联系方式、学校、雇主、成绩单或行为日志。
- 不代表真实学习效果、真实用户研究或统计样本。
- 三类画像分别对应比赛主样例：零基础学生、Python/后端开发者、企业知识运营人员。
- 每个场景都要求诊断、检索/引用、生成、审核/仲裁和反馈投影的可观察证据。

`profiles.json` 是角色先验和目标；`test-scenarios.json` 是比赛演示和后续 E2E 使用的输入/预期证据矩阵。

`development_cases/competition-rag-dev-v1.json` 是公开开发用例集：三类画像各 20 条，
只定义输入、所需 canonical 证据或 `knowledge_insufficient`/审核拒绝行为，以及资源和
审核约束。它明确标为 `synthetic_only`、`public_development_only`、`not_benchmark`、
`not_formal` 和 `not_measured`，不含答案键、真实 Provider 输出、私钥或正式指标。
