from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "app" / "data" / "retrieval_eval"
V1_DATASET_PATH = DATA_DIR / "retrieval-eval-v1.json"
V2_DATASET_PATH = DATA_DIR / "retrieval-eval-v2.json"
V3_DATASET_PATH = DATA_DIR / "retrieval-eval-v3.json"
V4_DATASET_PATH = DATA_DIR / "retrieval-eval-v4.json"
V4_FREEZE_PATH = DATA_DIR / "retrieval-eval-v4.freeze.json"
V4_STATE_PATH = DATA_DIR / "retrieval-eval-v4.state.json"
V4_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v4-holdout-once.json"
)
V5_DATASET_PATH = DATA_DIR / "retrieval-eval-v5.json"
V5_FREEZE_PATH = DATA_DIR / "retrieval-eval-v5.freeze.json"
V5_BASELINE_PATH = DATA_DIR / "retrieval-eval-v5-keyword-baseline.json"

V4_DATASET_SHA256 = (
    "0be9491be2f2e3cf136c6c6e6cb0fc1f8afa7bbab95dc717ec827cb60405588c"
)
V4_FINAL_FREEZE_SHA256 = (
    "b4412494db71d96e6f2b5f378648670e71826846c231bd62c03514abf8794403"
)
V4_FINAL_STATE_SHA256 = (
    "4d3a1f415d88926978d29d8eb1394c9c83b69fdd9ebec247be98cccec8f7bb8b"
)
V4_HOLDOUT_REPORT_SHA256 = (
    "096f33dc1faa651c85f4a2e079e69c47e9675b9b2660dd6096985b983be4788c"
)
V4_HOLDOUT_REPORT_CANONICAL_SHA256 = (
    "5f3f539b047b2f319e4f45b8163a6a828bb704e5e14f0605930dc9da8796c11e"
)
V4_HOLDOUT_RESERVATION_ID = (
    "2668699eb5b6704eafd981f54a28d9e1dbadb896bc40c685f4ef2ea60ce356d4"
)
V5_INITIAL_DATA_FREEZE_SHA256 = (
    "aa892c07f0ffe1f58f07418dc175ac2f1630e641244c63aa1df9996e3e50d796"
)
V5_INITIAL_FREEZE_ANCHOR_FIELD = "initial_data_freeze_sha256"
V5_APPEND_ONLY_EVIDENCE_FIELDS = frozenset(
    {
        "development_attempts",
        "development_result",
        "holdout_result",
        "version_disposition",
    }
)
V5_ID_NAMESPACE = "retrieval-eval-v5-opaque-case-id-v1"
V5_ORDER_NAMESPACE = "retrieval-eval-v5-case-order-v1"
GROUPS = (
    "exact_term",
    "code_symbol",
    "semantic_paraphrase",
    "cross_chapter",
    "no_answer",
)


# These cases are test-only. The candidate receives only case_id/query/tags;
# required points, relevance, source selectors and expected outcome stay in
# evaluator-only fields and are asserted below before anything is written.
NEW_V5_HOLDOUT_CASES: tuple[dict[str, Any], ...] = (
    {
        "logical_key": "v5-holdout-new-exact-01",
        "group": "exact_term",
        "query": (
            "RAG 的检索增强生成名称所描述的流程中，课程或问答启动前，"
            "知识库应先找出什么，再以何种角色交给模型？"
        ),
        "required_points": ["检索增强生成", "检索相关片段", "上下文"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-exact-02",
        "group": "exact_term",
        "query": (
            "对 Markdown 知识资料执行二级或三级标题切分时，每个 chunk 的"
            "登记记录应含有哪些定位和概览字段？"
        ),
        "required_points": [
            "二级或三级标题",
            "文件路径",
            "片段序号",
            "标题",
            "摘要",
        ],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-exact-03",
        "group": "exact_term",
        "query": (
            "仍处于轻量关键词检索验证期时，Top-K 审计清单要包含哪几项"
            "召回和诊断信息？"
        ),
        "required_points": [
            "关键词检索",
            "Top-K",
            "召回片段",
            "知识标签",
            "缺失点",
        ],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-exact-04",
        "group": "exact_term",
        "query": (
            "给模型拼接 Prompt 前，检索文本依据哪两个教学参照才有资格"
            "进入上下文？"
        ),
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-exact-05",
        "group": "exact_term",
        "query": (
            "一个最小知识库 FastAPI 服务从收到问题到给出答复，应顺序"
            "完成哪四种业务动作？"
        ),
        "required_points": ["用户问题", "知识检索", "上下文", "回答"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-exact-06",
        "group": "exact_term",
        "query": "知识库无法支撑某个问题时，系统应返回的显式状态是什么，并禁止做什么？",
        "required_points": ["knowledge_insufficient", "伪造引用"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-code-01",
        "group": "code_symbol",
        "query": "审计链里的 `chunk_id` 为什么要同时附在课件、试题和审核产物上？",
        "required_points": ["chunk id", "课件", "测评题", "审核报告"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-code-02",
        "group": "code_symbol",
        "query": (
            "将 `source_path`、`sequence_no`、`heading`、`summary` 映射到 "
            "Markdown 切块原文时，四个值分别表达什么？"
        ),
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-code-03",
        "group": "code_symbol",
        "query": (
            "表达式 `Top-K: chunks | tags | gaps` 在轻量检索日志中提示要"
            "保存哪三类结果？"
        ),
        "required_points": ["Top-K", "召回片段", "知识标签", "缺失点"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-code-04",
        "group": "code_symbol",
        "query": "当返回体携带 `knowledge_insufficient=true`，引用字段可以凭空填充吗？",
        "required_points": ["knowledge_insufficient", "伪造引用"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-code-05",
        "group": "code_symbol",
        "query": (
            "接口流程 `question -> retrieval -> context -> reply` 对应 FastAPI "
            "Demo 的哪组处理步骤？"
        ),
        "required_points": ["用户问题", "知识检索", "上下文", "回答"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-code-06",
        "group": "code_symbol",
        "query": (
            "`learning_goal && chapter_knowledge_point` 为真才采用片段的"
            "规则，属于哪一个 Prompt 组装约束？"
        ),
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-semantic-01",
        "group": "semantic_paraphrase",
        "query": "怎样让生成内容不只是看似合理，还能让读者追到材料出处？",
        "required_points": ["检索相关片段", "具体来源", "幻觉风险"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-semantic-02",
        "group": "semantic_paraphrase",
        "query": (
            "一份资料若希望既按层级拆分又可精确回指，应把怎样的结构线索"
            "存随每段？"
        ),
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-semantic-03",
        "group": "semantic_paraphrase",
        "query": "在还没接向量库时，如何让召回过程仍可被复盘并暴露不足？",
        "required_points": ["关键词检索", "召回片段", "知识标签", "缺失点"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-semantic-04",
        "group": "semantic_paraphrase",
        "query": (
            "某段资料即使和提问沾边，只要偏离教学重点就不能塞给模型；"
            "这说明输入材料的筛选原则是什么？"
        ),
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v5-holdout-new-semantic-05",
        "group": "semantic_paraphrase",
        "query": (
            "问答系统确实没有找到可用材料时，面向提问者的诚实反馈和"
            "依据说明各应怎样处理？"
        ),
        "required_points": ["检索为空", "降级提示", "knowledge_insufficient"],
        "canonical_selector_ids": ["embedding-vector", "fastapi-acceptance"],
        "relevance_grades": [3, 2],
    },
    {
        "logical_key": "v5-holdout-new-semantic-06",
        "group": "semantic_paraphrase",
        "query": "把人问的话变成可追溯答复，中间需要经历查找材料和拼装提示的哪些衔接？",
        "required_points": ["检索相关片段", "上下文", "回答依据"],
        "canonical_selector_ids": ["rag-boundary", "fastapi-acceptance"],
        "relevance_grades": [3, 2],
    },
    {
        "logical_key": "v5-holdout-new-cross-01",
        "group": "cross_chapter",
        "query": (
            "请把从知识文件按标题拆片、为片段编号，到课程内容引用同一"
            "片段的证据链串成一条流程。"
        ),
        "required_points": ["二级或三级标题", "片段序号", "chunk id", "课程内容"],
        "canonical_selector_ids": ["markdown-chunking", "prompt-citation"],
        "relevance_grades": [3, 2],
    },
    {
        "logical_key": "v5-holdout-new-cross-02",
        "group": "cross_chapter",
        "query": (
            "若后台先检索再生成回答，接口验收怎样同时检查上下文来源和"
            "空检索提示？"
        ),
        "required_points": ["知识检索", "上下文", "引用片段", "检索为空", "降级提示"],
        "canonical_selector_ids": ["rag-boundary", "fastapi-acceptance"],
        "relevance_grades": [2, 3],
    },
    {
        "logical_key": "v5-holdout-new-cross-03",
        "group": "cross_chapter",
        "query": (
            "面对一项没有材料支持的学习目标，检索层、Prompt 层和审核层"
            "分别需要留下什么处理结果？"
        ),
        "required_points": ["knowledge_insufficient", "学习目标", "缺失点", "审核报告"],
        "canonical_selector_ids": ["embedding-vector", "prompt-citation"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v5-holdout-new-cross-04",
        "group": "cross_chapter",
        "query": (
            "RAG 课程生成开头的资料查找、结构化切片，以及终端 API 返回"
            "引用如何相互配合？"
        ),
        "required_points": ["检索相关片段", "标题", "摘要", "引用片段"],
        "canonical_selector_ids": [
            "rag-boundary",
            "markdown-chunking",
            "fastapi-acceptance",
        ],
        "relevance_grades": [3, 2, 2],
    },
    {
        "logical_key": "v5-holdout-new-cross-05",
        "group": "cross_chapter",
        "query": (
            "为了让测评题和课件可审计，文档切分记录和 Prompt 入选条件"
            "应该联合满足哪些要求？"
        ),
        "required_points": ["chunk id", "测评题", "课件", "学习目标", "章节知识点"],
        "canonical_selector_ids": ["markdown-chunking", "prompt-citation"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v5-holdout-new-cross-06",
        "group": "cross_chapter",
        "query": (
            "回答需要既降低自由发挥，又在失败时明确降级，RAG 边界和"
            "FastAPI 验收合起来约束哪些行为？"
        ),
        "required_points": ["幻觉风险", "具体来源", "检索为空", "降级提示"],
        "canonical_selector_ids": ["rag-boundary", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v5-holdout-new-noanswer-01",
        "group": "no_answer",
        "query": "如何对火星土壤的氯盐含量建立地质年代分层？",
        "required_points": ["火星土壤", "氯盐", "地质年代"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v5-holdout-new-noanswer-02",
        "group": "no_answer",
        "query": "巴洛克大提琴琴弓的马尾张力怎样影响历史演奏？",
        "required_points": ["巴洛克大提琴", "琴弓", "马尾张力"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v5-holdout-new-noanswer-03",
        "group": "no_answer",
        "query": "量子密钥分发的诱骗态协议在卫星链路如何校准？",
        "required_points": ["量子密钥分发", "诱骗态", "卫星链路"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v5-holdout-new-noanswer-04",
        "group": "no_answer",
        "query": "珊瑚礁白化后的浮游生物恢复周期如何预测？",
        "required_points": ["珊瑚礁白化", "浮游生物", "恢复周期"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v5-holdout-new-noanswer-05",
        "group": "no_answer",
        "query": "国际象棋残局中双象对马的胜率评估应看哪些变量？",
        "required_points": ["国际象棋残局", "双象对马", "胜率"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v5-holdout-new-noanswer-06",
        "group": "no_answer",
        "query": "古汉语声调演变中入声韵尾的声学证据如何采样？",
        "required_points": ["古汉语", "入声韵尾", "声学证据"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministically author retrieval-eval-v5 data and freeze "
            "metadata. Candidate development and holdout are never invoked."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify checked-in v5 artifacts without writing them.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    counts = {
        group: sum(
            case.get("group") == group for case in NEW_V5_HOLDOUT_CASES
        )
        for group in GROUPS
    }
    if len(NEW_V5_HOLDOUT_CASES) != 30 or any(
        count != 6 for count in counts.values()
    ):
        raise SystemExit(
            "retrieval-eval-v5 authoring incomplete; refusing to generate "
            f"artifacts (total={len(NEW_V5_HOLDOUT_CASES)}, groups={counts})"
        )
    dataset, freeze = build_artifacts()
    dataset_bytes = _json_bytes(dataset)
    initial_freeze_bytes = _json_bytes(freeze)
    initial_freeze_sha256 = _sha256(initial_freeze_bytes)
    baseline_bound = freeze["keyword_baseline"]["status"] == "FROZEN"

    if args.check:
        if not baseline_bound:
            raise SystemExit("retrieval-eval-v5 baseline is not frozen")
        if V5_INITIAL_DATA_FREEZE_SHA256.startswith("__"):
            raise SystemExit("retrieval-eval-v5 initial freeze hash is not pinned")
        if initial_freeze_sha256 != V5_INITIAL_DATA_FREEZE_SHA256:
            raise SystemExit(
                "retrieval-eval-v5 initial data freeze drift: "
                f"expected {V5_INITIAL_DATA_FREEZE_SHA256}, "
                f"got {initial_freeze_sha256}"
            )
        failures: list[str] = []
        if (
            not V5_DATASET_PATH.exists()
            or V5_DATASET_PATH.read_bytes() != dataset_bytes
        ):
            failures.append(str(V5_DATASET_PATH))
        if not V5_FREEZE_PATH.exists():
            failures.append(str(V5_FREEZE_PATH))
        else:
            try:
                _validate_append_only_freeze(
                    initial_freeze=freeze,
                    current_freeze=_read_json(V5_FREEZE_PATH),
                    current_freeze_bytes=V5_FREEZE_PATH.read_bytes(),
                )
            except (TypeError, ValueError) as exc:
                failures.append(f"{V5_FREEZE_PATH} ({exc})")
        if failures:
            raise SystemExit(
                "retrieval-eval-v5 generated artifact drift: "
                + ", ".join(failures)
            )
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "dataset_sha256": _sha256(dataset_bytes),
                    "initial_data_freeze_sha256": initial_freeze_sha256,
                    "current_freeze_sha256": _sha256(
                        V5_FREEZE_PATH.read_bytes()
                    ),
                    "baseline_sha256": freeze["keyword_baseline"]["sha256"],
                },
                sort_keys=True,
            )
        )
        return 0

    V5_DATASET_PATH.write_bytes(dataset_bytes)
    freeze_status = "WRITTEN_INITIAL_DATA_FREEZE"
    if V5_FREEZE_PATH.exists():
        current_freeze_bytes = V5_FREEZE_PATH.read_bytes()
        current_freeze = _read_json(V5_FREEZE_PATH)
        if current_freeze_bytes == initial_freeze_bytes:
            freeze_status = "UNCHANGED_INITIAL_DATA_FREEZE"
        elif _can_upgrade_pending_baseline(
            current_freeze=current_freeze,
            baseline_bound_freeze=freeze,
        ):
            V5_FREEZE_PATH.write_bytes(initial_freeze_bytes)
            freeze_status = "BOUND_FROZEN_KEYWORD_BASELINE"
        else:
            _validate_append_only_freeze(
                initial_freeze=freeze,
                current_freeze=current_freeze,
                current_freeze_bytes=current_freeze_bytes,
            )
            freeze_status = "PRESERVED_APPEND_ONLY_EVIDENCE"
    else:
        V5_FREEZE_PATH.write_bytes(initial_freeze_bytes)
    if (
        baseline_bound
        and not V5_INITIAL_DATA_FREEZE_SHA256.startswith("__")
        and initial_freeze_sha256 != V5_INITIAL_DATA_FREEZE_SHA256
    ):
        raise SystemExit(
            "retrieval-eval-v5 initial data freeze drift: "
            f"expected {V5_INITIAL_DATA_FREEZE_SHA256}, "
            f"got {initial_freeze_sha256}"
        )
    print(
        json.dumps(
            {
                "status": "WRITTEN",
                "dataset_sha256": _sha256(dataset_bytes),
                "initial_data_freeze_sha256": initial_freeze_sha256,
                "current_freeze_sha256": _sha256(
                    V5_FREEZE_PATH.read_bytes()
                ),
                "freeze_status": freeze_status,
                "baseline_bound": baseline_bound,
            },
            sort_keys=True,
        )
    )
    return 0


def build_artifacts() -> tuple[dict[str, Any], dict[str, Any]]:
    v1 = _read_json(V1_DATASET_PATH)
    v2 = _read_json(V2_DATASET_PATH)
    v3 = _read_json(V3_DATASET_PATH)
    v4 = _read_json(V4_DATASET_PATH)
    v4_freeze = _read_json(V4_FREEZE_PATH)
    v4_state = _read_json(V4_STATE_PATH)
    v4_holdout_report = _read_json(V4_HOLDOUT_REPORT_PATH)
    _validate_v4_source(v4, v4_freeze, v4_state, v4_holdout_report)

    hashes = {
        "v1": _sha256(V1_DATASET_PATH.read_bytes()),
        "v2": _sha256(V2_DATASET_PATH.read_bytes()),
        "v3": _sha256(V3_DATASET_PATH.read_bytes()),
        "v4": _sha256(V4_DATASET_PATH.read_bytes()),
        "v4_freeze": _sha256(V4_FREEZE_PATH.read_bytes()),
        "v4_state": _sha256(V4_STATE_PATH.read_bytes()),
        "v4_holdout_report": _sha256(V4_HOLDOUT_REPORT_PATH.read_bytes()),
    }
    inherited = [
        _inherited_case(case, source_sha256=hashes["v4"])
        for case in v4["cases"]
    ]
    new_holdout = [
        _new_holdout_case(spec) for spec in NEW_V5_HOLDOUT_CASES
    ]
    cases = [*inherited, *new_holdout]
    _assign_opaque_ids_and_order(cases)
    historical_datasets = [
        ("retrieval-eval-v1", hashes["v1"], v1),
        ("retrieval-eval-v2", hashes["v2"], v2),
        ("retrieval-eval-v3", hashes["v3"], v3),
        ("retrieval-eval-v4", hashes["v4"], v4),
    ]

    dataset = copy.deepcopy(v4)
    dataset.update(
        {
            "dataset_id": "retrieval-eval-v5",
            "dataset_version": "5",
            "description": (
                "Synthetic, test-scope retrieval-eval-v5. Development "
                "inherits every v4 development and consumed failed holdout "
                "case without query or truth changes. The newly authored "
                "30-case programmatic holdout is single-use, not "
                "cryptographically sealed or independently blind."
            ),
            "cases": cases,
            "version_history": {
                "source_dataset_id": "retrieval-eval-v4",
                "source_dataset_sha256": hashes["v4"],
                "source_freeze_sha256": hashes["v4_freeze"],
                "source_state_sha256": hashes["v4_state"],
                "source_holdout_report_path": (
                    "evidence/retrieval-eval-v4-holdout-once.json"
                ),
                "source_holdout_report_sha256": hashes[
                    "v4_holdout_report"
                ],
                "source_holdout_report_canonical_json_sha256": (
                    V4_HOLDOUT_REPORT_CANONICAL_SHA256
                ),
                "source_case_count": 150,
                "source_development_case_count": 120,
                "source_holdout_case_count": 30,
                "source_evaluation_version_status": "HOLDOUT_FAIL",
                "source_holdout_disposition": "FAIL",
                "source_holdout_consumed": True,
                "source_holdout_failed_gates": ["five_chunk_index_build"],
                "source_holdout_no_answer_strict_abstention": "6/6",
                "source_holdout_answerable_not_false_insufficient": "24/24",
                "inherited_source_development_case_count": 120,
                "inherited_source_holdout_case_count": 30,
                "new_development_case_count": 0,
                "new_holdout_case_count": 30,
            },
            "version_query_audit": _build_query_audit(
                new_cases=[
                    case
                    for case in cases
                    if case["lineage"].get("source_dataset_id") is None
                ],
                historical_datasets=historical_datasets,
                template_terms=v4["version_query_audit"]["template"][
                    "terms"
                ],
            ),
            "opaque_case_identity_policy": {
                "contract_version": "knowledge.retrieval-eval-case-identity.v1",
                "id_format": "v5-case-<first 16 lowercase hex chars of SHA-256>",
                "id_namespace": V5_ID_NAMESPACE,
                "order_namespace": V5_ORDER_NAMESPACE,
                "candidate_visible_fields": [
                    "case_id",
                    "query",
                    "query_tags",
                ],
                "prohibited_id_dimensions": [
                    "split",
                    "group",
                    "answerability",
                    "source_split",
                ],
            },
        }
    )
    dataset_bytes = _json_bytes(dataset)
    baseline_sha256 = _baseline_sha256_if_current(dataset_bytes)
    freeze = _build_freeze(
        v4_freeze=v4_freeze,
        dataset_bytes=dataset_bytes,
        hashes=hashes,
        baseline_sha256=baseline_sha256,
    )
    return dataset, freeze


def _validate_v4_source(
    v4: Mapping[str, Any],
    v4_freeze: Mapping[str, Any],
    v4_state: Mapping[str, Any],
    v4_holdout_report: Mapping[str, Any],
) -> None:
    disposition = v4_freeze.get("version_disposition")
    holdout_disposition = (
        disposition.get("holdout")
        if isinstance(disposition, Mapping)
        else None
    )
    holdout_result = v4_freeze.get("holdout_result")
    state_holdout = v4_state.get("holdout")
    failed_gates = [
        gate.get("name")
        for gate in v4_holdout_report.get("gates", [])
        if not gate.get("passed")
    ]
    if (
        v4.get("dataset_id") != "retrieval-eval-v4"
        or v4.get("dataset_version") != "4"
        or len(v4.get("cases", [])) != 150
        or _sha256(V4_DATASET_PATH.read_bytes()) != V4_DATASET_SHA256
        or _sha256(V4_FREEZE_PATH.read_bytes()) != V4_FINAL_FREEZE_SHA256
        or _sha256(V4_STATE_PATH.read_bytes()) != V4_FINAL_STATE_SHA256
        or _sha256(V4_HOLDOUT_REPORT_PATH.read_bytes())
        != V4_HOLDOUT_REPORT_SHA256
        or v4_freeze.get("dataset_sha256") != V4_DATASET_SHA256
        or not isinstance(disposition, Mapping)
        or disposition.get("status") != "HOLDOUT_FAIL"
        or not isinstance(holdout_disposition, Mapping)
        or holdout_disposition.get("status") != "FAIL"
        or holdout_disposition.get("consumed") is not True
        or not isinstance(holdout_result, Mapping)
        or holdout_result.get("status") != "FAIL"
        or holdout_result.get("consumed") is not True
        or holdout_result.get("report_sha256") != V4_HOLDOUT_REPORT_SHA256
        or holdout_result.get("state_sha256") != V4_FINAL_STATE_SHA256
        or holdout_result.get("reservation_id") != V4_HOLDOUT_RESERVATION_ID
        or holdout_result.get("failed_gates") != ["five_chunk_index_build"]
        or holdout_result.get("index_build_seconds") != 66.036
        or v4_state.get("holdout_status") != "FAIL"
        or not isinstance(state_holdout, Mapping)
        or state_holdout.get("status") != "FAIL"
        or state_holdout.get("report_raw_sha256")
        != V4_HOLDOUT_REPORT_SHA256
        or state_holdout.get("reservation_id") != V4_HOLDOUT_RESERVATION_ID
        or v4_holdout_report.get("status") != "FAIL"
        or v4_holdout_report.get("split") != "holdout"
        or v4_holdout_report.get("dataset_sha256") != V4_DATASET_SHA256
        or _canonical_sha256(v4_holdout_report)
        != V4_HOLDOUT_REPORT_CANONICAL_SHA256
        or failed_gates != ["five_chunk_index_build"]
    ):
        raise ValueError(
            "v5 requires immutable consumed v4 HOLDOUT_FAIL evidence"
        )


def _inherited_case(
    source_case: Mapping[str, Any],
    *,
    source_sha256: str,
) -> dict[str, Any]:
    result = copy.deepcopy(dict(source_case))
    result["split"] = "development"
    result["lineage"] = {
        "source_dataset_id": "retrieval-eval-v4",
        "source_dataset_sha256": source_sha256,
        "source_split": source_case["split"],
        "source_case_id": source_case["case_id"],
        "query_and_truth_transformation": "none",
        "evaluator_case_key": f"v5-inherited-{source_case['case_id']}",
    }
    return result


def _new_holdout_case(spec: Mapping[str, Any]) -> dict[str, Any]:
    selector_ids = list(spec["canonical_selector_ids"])
    grades = list(spec["relevance_grades"])
    if len(selector_ids) != len(grades):
        raise ValueError(
            f"selector/grade mismatch for {spec.get('logical_key')}"
        )
    return {
        "case_id": "",
        "split": "holdout",
        "group": spec["group"],
        "query": spec["query"],
        "query_tags": [],
        "required_points": list(spec["required_points"]),
        "canonical_selector_ids": selector_ids,
        "relevance_judgments": [
            {
                "canonical_selector_id": selector_id,
                "relevance_grade": grade,
            }
            for selector_id, grade in zip(selector_ids, grades, strict=True)
        ],
        "expected_knowledge_insufficient": spec["group"] == "no_answer",
        "source_authorization_id": "eduagent-rag-demo-derived",
        "data_scope": "test",
        "synthetic": True,
        "lineage": {
            "derivation": (
                "new synthetic v5 holdout authored from the canonical "
                "five-chunk snapshot"
                if spec["group"] != "no_answer"
                else (
                    "new synthetic v5 holdout authored as a clearly "
                    "unsupported-domain control"
                )
            ),
            "prior_dataset_case_id": None,
            "prior_query_reuse": False,
            "evaluator_case_key": spec["logical_key"],
        },
    }


def _assign_opaque_ids_and_order(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        logical_key = case["lineage"]["evaluator_case_key"]
        digest = _sha256(f"{V5_ID_NAMESPACE}\0{logical_key}")
        case["case_id"] = f"v5-case-{digest[:16]}"
    cases.sort(
        key=lambda case: _sha256(
            f"{V5_ORDER_NAMESPACE}\0"
            f"{case['lineage']['evaluator_case_key']}"
        )
    )


def _build_query_audit(
    *,
    new_cases: Sequence[Mapping[str, Any]],
    historical_datasets: Sequence[
        tuple[str, str, Mapping[str, Any]]
    ],
    template_terms: Sequence[str],
) -> dict[str, Any]:
    historical_cases = [
        case
        for _, _, dataset in historical_datasets
        for case in dataset["cases"]
    ]
    if len(historical_cases) != 420:
        raise ValueError(
            "v5 recursive history must contain exactly 420 records"
        )
    template_normalizer = _template_normalizer(template_terms)
    historical_normalized = {
        _sha256(_normalize_query(case["query"]))
        for case in historical_cases
    }
    historical_templates = {
        _sha256(template_normalizer(case["query"]))
        for case in historical_cases
    }
    evidence: list[dict[str, Any]] = []
    normalized_hashes: list[str] = []
    template_hashes: list[str] = []
    historical_pairs: list[tuple[float, str, str]] = []
    internal_pairs: list[tuple[float, str, str]] = []
    for index, case in enumerate(new_cases):
        query = str(case["query"])
        normalized_sha256 = _sha256(_normalize_query(query))
        template_sha256 = _sha256(template_normalizer(query))
        normalized_hashes.append(normalized_sha256)
        template_hashes.append(template_sha256)
        per_historical = [
            (
                _trigram_jaccard(query, str(historical["query"])),
                str(historical["case_id"]),
            )
            for historical in historical_cases
        ]
        maximum_similarity = max(item[0] for item in per_historical)
        maximum_case_id = next(
            historical_case_id
            for similarity, historical_case_id in per_historical
            if similarity == maximum_similarity
        )
        evidence.append(
            {
                "case_id": case["case_id"],
                "split": case["split"],
                "normalized_query_sha256": normalized_sha256,
                "template_sha256": template_sha256,
                "maximum_historical_trigram_jaccard": round(
                    maximum_similarity,
                    6,
                ),
                "maximum_historical_case_id": maximum_case_id,
            }
        )
        historical_pairs.extend(
            (similarity, case["case_id"], historical_case_id)
            for similarity, historical_case_id in per_historical
        )
        internal_pairs.extend(
            (
                _trigram_jaccard(query, str(prior["query"])),
                str(case["case_id"]),
                str(prior["case_id"]),
            )
            for prior in new_cases[:index]
        )

    if (
        len(normalized_hashes) != len(set(normalized_hashes))
        or historical_normalized.intersection(normalized_hashes)
    ):
        raise ValueError("v5 normalized query collision")
    if (
        len(template_hashes) != len(set(template_hashes))
        or historical_templates.intersection(template_hashes)
    ):
        raise ValueError("v5 query template collision")
    historical_maximum = max(historical_pairs)
    internal_maximum = max(internal_pairs)
    if historical_maximum[0] >= 0.55 or internal_maximum[0] >= 0.55:
        raise ValueError(
            "v5 near duplicate rejected: "
            f"historical={historical_maximum}, internal={internal_maximum}"
        )
    terms = list(template_terms)
    return {
        "contract_version": "knowledge.retrieval-eval-query-audit.v1",
        "historical_dataset_id": "retrieval-eval-v4",
        "historical_dataset_sha256": historical_datasets[-1][1],
        "historical_dataset_ids": [
            dataset_id for dataset_id, _, _ in historical_datasets
        ],
        "historical_dataset_sha256_by_id": {
            dataset_id: dataset_sha256
            for dataset_id, dataset_sha256, _ in historical_datasets
        },
        "historical_case_count": len(historical_cases),
        "new_development_case_count": 0,
        "new_holdout_case_count": 30,
        "normalized_query": {
            "normalization": (
                "NFKC, lowercase, remove whitespace and Unicode "
                "punctuation/symbol/separator characters"
            ),
            "digest": "sha256",
            "historical_collision_count": 0,
            "internal_collision_count": 0,
        },
        "template": {
            "normalization": (
                "normalized query with frozen domain terms, ASCII tokens "
                "and numbers replaced by placeholders"
            ),
            "digest": "sha256",
            "terms": terms,
            "term_dictionary_sha256": _sha256(
                json.dumps(terms, ensure_ascii=False, separators=(",", ":"))
            ),
            "historical_collision_count": 0,
            "internal_collision_count": 0,
        },
        "near_duplicate": {
            "algorithm": (
                "character-trigram Jaccard after normalized-query "
                "normalization"
            ),
            "reject_at_or_above": 0.55,
            "maximum_historical_similarity": round(
                historical_maximum[0],
                6,
            ),
            "maximum_historical_pair": list(historical_maximum[1:]),
            "maximum_internal_similarity": round(internal_maximum[0], 6),
            "maximum_internal_pair": list(internal_maximum[1:]),
            "status": "PASS",
        },
        "cases": evidence,
    }


def _build_freeze(
    *,
    v4_freeze: Mapping[str, Any],
    dataset_bytes: bytes,
    hashes: Mapping[str, str],
    baseline_sha256: str,
) -> dict[str, Any]:
    freeze = copy.deepcopy(dict(v4_freeze))
    freeze.pop(V5_INITIAL_FREEZE_ANCHOR_FIELD, None)
    candidate_parameters = copy.deepcopy(
        dict(v4_freeze["candidate_parameters"])
    )
    candidate_parameters["candidate_binding"] = {
        **candidate_parameters["candidate_binding"],
        "status": "PENDING_FIRST_AUTHORITATIVE_V5_DEVELOPMENT",
    }
    candidate_parameters["config_reference_status"] = (
        "PRE_V5_CANDIDATE_FREEZE_REFERENCE_ONLY"
    )
    freeze.update(
        {
            "dataset_id": "retrieval-eval-v5",
            "dataset_version": "5",
            "dataset_path": "retrieval-eval-v5.json",
            "dataset_bytes": len(dataset_bytes),
            "dataset_sha256": _sha256(dataset_bytes),
            "scope": {
                **freeze["scope"],
                "query_case_count": 180,
                "cumulative_public_development_case_count": 150,
                "newly_authored_development_case_count": 0,
                "new_programmatic_holdout_case_count": 30,
            },
            "partition_policy": {
                **freeze["partition_policy"],
                "development_case_count": 150,
                "holdout_case_count": 30,
                "groups_by_split": {
                    "development": {group: 30 for group in GROUPS},
                    "holdout": {group: 6 for group in GROUPS},
                },
                "development_lineage": {
                    "v4_public_development_case_count": 120,
                    "v4_consumed_failed_holdout_case_count": 30,
                    "new_v5_development_case_count": 0,
                    "query_or_truth_transformations": 0,
                },
                "development_use": (
                    "cumulative authoritative candidate calibration; "
                    "inherits all 150 v4 development and consumed failed "
                    "holdout queries and truth records"
                ),
                "holdout_use": (
                    "single candidate execution only after v5 development "
                    "PASS, candidate freeze and full pre-holdout regression"
                ),
                "holdout_novelty_policy": (
                    "all 30 newly authored v5 holdout queries have zero "
                    "normalized-query hash collisions, zero frozen-template "
                    "collisions and character-trigram Jaccard below 0.55 "
                    "against all 420 v1/v2/v3/v4 historical records and one "
                    "another"
                ),
                "post_holdout_change_policy": (
                    "preserve the consumed v5 report and create "
                    "retrieval-eval-v6; never rerun v5 holdout"
                ),
                "case_identity_policy": {
                    "contract_version": "knowledge.retrieval-eval-case-identity.v1",
                    "id_format": "v5-case-<first 16 lowercase hex chars of SHA-256>",
                    "id_namespace": V5_ID_NAMESPACE,
                    "order_namespace": V5_ORDER_NAMESPACE,
                    "label_dimensions_in_candidate_visible_id": [],
                },
            },
            "candidate_parameters": candidate_parameters,
            "prior_version_history": {
                **freeze.get("prior_version_history", {}),
                "retrieval_eval_v4": {
                    "dataset_sha256": hashes["v4"],
                    "freeze_sha256": hashes["v4_freeze"],
                    "development_case_count": 120,
                    "consumed_holdout_case_count": 30,
                    "evaluation_version_status": "HOLDOUT_FAIL",
                    "holdout_status": "FAIL",
                    "holdout_consumed": True,
                    "holdout_report_path": (
                        "evidence/retrieval-eval-v4-holdout-once.json"
                    ),
                    "holdout_report_sha256": hashes["v4_holdout_report"],
                    "holdout_report_canonical_json_sha256": (
                        V4_HOLDOUT_REPORT_CANONICAL_SHA256
                    ),
                    "final_state_path": "retrieval-eval-v4.state.json",
                    "final_state_sha256": hashes["v4_state"],
                    "candidate_signature": v4_freeze["holdout_result"][
                        "candidate_signature_at_execution"
                    ],
                    "evaluation_definition_sha256": v4_freeze[
                        "holdout_result"
                    ]["evaluation_definition_sha256"],
                    "holdout_reservation_id": v4_freeze["holdout_result"][
                        "reservation_id"
                    ],
                    "failed_gates": list(
                        v4_freeze["holdout_result"]["failed_gates"]
                    ),
                    "no_answer_strict_abstention": "6/6",
                    "answerable_not_false_insufficient": "24/24",
                    "index_build_seconds": 66.036,
                },
            },
            "development_attempts": [],
            "development_result": {
                "status": "NOT_RUN",
                "holdout_status": "NOT_RUN",
                "candidate_signature_at_execution": None,
                "report_path": None,
            },
            "holdout_result": {
                "status": "NOT_RUN",
                "consumed": False,
                "candidate_signature_at_execution": None,
                "report_path": None,
            },
            "version_disposition": {
                "status": "OPEN_DEVELOPMENT",
                "holdout": {"status": "NOT_RUN", "consumed": False},
            },
            "keyword_baseline": {
                "strategy": "knowledge.keyword-baseline.v1",
                "path": "retrieval-eval-v5-keyword-baseline.json",
                "sha256": baseline_sha256,
                "status": (
                    "FROZEN"
                    if baseline_sha256 != "0" * 64
                    else "PENDING_BASELINE_RUN"
                ),
            },
        }
    )
    return freeze


def _baseline_sha256_if_current(dataset_bytes: bytes) -> str:
    if not V5_BASELINE_PATH.exists():
        return "0" * 64
    baseline_bytes = V5_BASELINE_PATH.read_bytes()
    try:
        baseline = json.loads(baseline_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("existing v5 baseline is invalid JSON") from exc
    if (
        baseline.get("dataset_id") != "retrieval-eval-v5"
        or baseline.get("dataset_version") != "5"
        or baseline.get("dataset_sha256") != _sha256(dataset_bytes)
        or baseline.get("strategy") != "knowledge.keyword-baseline.v1"
    ):
        raise ValueError("existing v5 baseline does not bind this dataset")
    return _sha256(baseline_bytes)


def _can_upgrade_pending_baseline(
    *,
    current_freeze: Mapping[str, Any],
    baseline_bound_freeze: Mapping[str, Any],
) -> bool:
    current_baseline = current_freeze.get("keyword_baseline")
    new_baseline = baseline_bound_freeze.get("keyword_baseline")
    if (
        not isinstance(current_baseline, Mapping)
        or not isinstance(new_baseline, Mapping)
        or current_baseline.get("status") != "PENDING_BASELINE_RUN"
        or current_baseline.get("sha256") != "0" * 64
        or new_baseline.get("status") != "FROZEN"
        or current_freeze.get("development_result", {}).get("status")
        != "NOT_RUN"
        or current_freeze.get("holdout_result", {}).get("status")
        != "NOT_RUN"
    ):
        return False
    promoted = copy.deepcopy(dict(current_freeze))
    promoted["keyword_baseline"] = copy.deepcopy(dict(new_baseline))
    return promoted == baseline_bound_freeze


def _validate_append_only_freeze(
    *,
    initial_freeze: Mapping[str, Any],
    current_freeze: Mapping[str, Any],
    current_freeze_bytes: bytes,
) -> None:
    if current_freeze_bytes == _json_bytes(initial_freeze):
        return
    expected_keys = set(initial_freeze)
    allowed_keys = expected_keys | {V5_INITIAL_FREEZE_ANCHOR_FIELD}
    current_keys = set(current_freeze)
    if current_keys != allowed_keys:
        raise ValueError("freeze top-level fields changed outside append-only evidence")
    if (
        current_freeze.get(V5_INITIAL_FREEZE_ANCHOR_FIELD)
        != V5_INITIAL_DATA_FREEZE_SHA256
    ):
        raise ValueError("initial data freeze SHA-256 anchor mismatch")
    drifted_fields = [
        key
        for key, expected_value in initial_freeze.items()
        if key not in V5_APPEND_ONLY_EVIDENCE_FIELDS
        and current_freeze.get(key) != expected_value
    ]
    if drifted_fields:
        raise ValueError(
            "pre-evaluation freeze fields changed: "
            + ", ".join(sorted(drifted_fields))
        )


def _normalize_query(query: str) -> str:
    value = unicodedata.normalize("NFKC", query).lower()
    return "".join(
        character
        for character in value
        if not (
            character.isspace()
            or unicodedata.category(character)[0] in {"P", "S", "Z"}
        )
    )


def _template_normalizer(terms: Sequence[str]):
    term_pattern = re.compile(
        "|".join(
            re.escape(term) for term in sorted(terms, key=len, reverse=True)
        ),
        re.IGNORECASE,
    )
    token_pattern = re.compile(r"[a-z][a-z0-9_-]*", re.IGNORECASE)
    number_pattern = re.compile(r"[0-9]+")

    def normalize(query: str) -> str:
        value = unicodedata.normalize("NFKC", query).lower()
        value = term_pattern.sub("<term>", value)
        value = token_pattern.sub("<token>", value)
        value = number_pattern.sub("<number>", value)
        return "".join(
            character
            for character in value
            if not (
                character.isspace()
                or unicodedata.category(character)[0] in {"P", "S", "Z"}
            )
        )

    return normalize


def _trigram_jaccard(left: str, right: str) -> float:
    def trigrams(value: str) -> set[str]:
        normalized = _normalize_query(value)
        if len(normalized) <= 3:
            return {normalized}
        return {
            normalized[index : index + 3]
            for index in range(len(normalized) - 2)
        }

    left_grams = trigrams(left)
    right_grams = trigrams(right)
    return len(left_grams & right_grams) / len(left_grams | right_grams)


def _sha256(value: str | bytes) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def _canonical_sha256(value: Mapping[str, Any]) -> str:
    return _sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def _read_json(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"expected JSON object: {path}")
    return raw


def _json_bytes(value: Mapping[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode(
        "utf-8"
    )


if __name__ == "__main__":
    raise SystemExit(main())
