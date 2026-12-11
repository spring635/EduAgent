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
V3_FREEZE_PATH = DATA_DIR / "retrieval-eval-v3.freeze.json"
V3_STATE_PATH = DATA_DIR / "retrieval-eval-v3.state.json"
V3_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v3-holdout-once.json"
)
V4_DATASET_PATH = DATA_DIR / "retrieval-eval-v4.json"
V4_FREEZE_PATH = DATA_DIR / "retrieval-eval-v4.freeze.json"
V4_BASELINE_PATH = DATA_DIR / "retrieval-eval-v4-keyword-baseline.json"

V3_DATASET_SHA256 = (
    "53a35bad532fdf12bdf3fc9f3d215612748d1d7b0e08cae2937cc8a2bded941b"
)
V3_FINAL_FREEZE_SHA256 = (
    "28383bcf18953fa323500fe03c81360cc8e19729e39ac45c03bb00021d7e852f"
)
V3_FINAL_STATE_SHA256 = (
    "bda8776c5784d0614eae027baa6947d71b37e230a33ad867ced67f26ed5e7f80"
)
V3_HOLDOUT_REPORT_SHA256 = (
    "bd5257b97f8c346d9a2d8f31a57f0eb33d09ddf1b2f4d51ed41c2b33cee3204f"
)
V4_PRE_REMEDIATION_CONFIG_SHA256 = (
    "66946722d5bf21a29a07547ddf71fa14160c5b447005920e3683b6e14436e5fe"
)

# Replaced with the final baseline-bound freeze hash after the data-only
# baseline is generated.  --check refuses to accept this bootstrap marker.
V4_INITIAL_DATA_FREEZE_SHA256 = (
    "8bba6a25dd0674f73ac88ce8a904e109596c7841e440b8acc8e3fd781ba9c15f"
)
V4_INITIAL_FREEZE_ANCHOR_FIELD = "initial_data_freeze_sha256"
V4_APPEND_ONLY_EVIDENCE_FIELDS = frozenset(
    {
        "development_attempts",
        "development_result",
        "holdout_result",
        "version_disposition",
    }
)
V4_ID_NAMESPACE = "retrieval-eval-v4-opaque-case-id-v1"
V4_ORDER_NAMESPACE = "retrieval-eval-v4-case-order-v1"
GROUPS = (
    "exact_term",
    "code_symbol",
    "semantic_paraphrase",
    "cross_chapter",
    "no_answer",
)
TRUTH_FIELDS = (
    "group",
    "query",
    "query_tags",
    "required_points",
    "canonical_selector_ids",
    "relevance_judgments",
    "expected_knowledge_insufficient",
    "source_authorization_id",
    "data_scope",
    "synthetic",
)


# Every case is newly authored for v4.  Query novelty is enforced against all
# 270 records in v1/v2/v3 and within this tuple before any artifact is written.
NEW_V4_HOLDOUT_CASES: tuple[dict[str, Any], ...] = (
    {
        "logical_key": "v4-holdout-new-exact-01",
        "group": "exact_term",
        "query": (
            "以降低模型自由发挥造成的幻觉风险为目标时，RAG 在模型"
            "之前需执行什么动作，并把什么内容交给模型？"
        ),
        "required_points": ["检索相关片段", "上下文", "幻觉风险"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-exact-02",
        "group": "exact_term",
        "query": (
            "二级或三级标题生成 chunk 后，知识库要为每段登记哪四项"
            "定位与描述字段？"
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
        "logical_key": "v4-holdout-new-exact-03",
        "group": "exact_term",
        "query": (
            "轻量关键词检索链路即使尚未使用向量库，也必须记录哪四类"
            "检索审计信息？"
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
        "logical_key": "v4-holdout-new-exact-04",
        "group": "exact_term",
        "query": (
            "课程内容、实操任务和测评题围绕检索片段展开之前，Prompt 对"
            "片段相关性有哪些限定？"
        ),
        "required_points": [
            "课程内容",
            "实操任务",
            "测评题",
            "学习目标",
            "章节知识点",
            "检索片段",
        ],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-exact-05",
        "group": "exact_term",
        "query": (
            "知识库问答 Demo 后端的输入、检索、上下文与输出四个环节"
            "各是什么？"
        ),
        "required_points": ["用户问题", "知识检索", "上下文", "回答"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-exact-06",
        "group": "exact_term",
        "query": "验收知识库问答接口时，对引用、依据及空检索反馈分别检查什么？",
        "required_points": ["引用片段", "回答依据", "检索为空", "降级提示"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-code-01",
        "group": "code_symbol",
        "query": (
            "`chunk_id` 在 courseware、quiz 与 review artifact 中承担什么"
            "审计用途？"
        ),
        "required_points": ["chunk id", "课件", "测评题", "审核报告"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-code-02",
        "group": "code_symbol",
        "query": (
            "`source_path + sequence_no + heading + summary` 这组元数据在 Markdown "
            "chunk 建立时分别对应哪些原文记录？"
        ),
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-code-03",
        "group": "code_symbol",
        "query": (
            "`Top-K = {chunks, knowledge_tags, missing_points}` 为什么即使采用"
            "轻量 keyword retrieval 也要写入审计？"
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
        "logical_key": "v4-holdout-new-code-04",
        "group": "code_symbol",
        "query": (
            "`knowledge_insufficient` 分支对 citation fabrication 的硬约束"
            "是什么？"
        ),
        "required_points": ["knowledge_insufficient", "伪造引用"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-code-05",
        "group": "code_symbol",
        "query": (
            "`request(question) -> search -> build_context -> response(answer)` 作为"
            " FastAPI RAG handler 的验收序列，对应语料中的哪些动作？"
        ),
        "required_points": ["用户问题", "知识检索", "上下文", "回答"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-code-06",
        "group": "code_symbol",
        "query": (
            "`Prompt.context` 的 admission predicate 为什么要同时检查"
            " learning_goal 与 chapter_knowledge_point？"
        ),
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-semantic-01",
        "group": "semantic_paraphrase",
        "query": (
            "先从资料堆里找出与提问有关的段落，再让生成器依此作答，"
            "会同时改善哪两方面的可信度？"
        ),
        "required_points": ["检索相关片段", "上下文", "幻觉风险", "具体来源"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-semantic-02",
        "group": "semantic_paraphrase",
        "query": "将带层次目录的资料拆成小单元后，想从答案一路倒查到原文，需要给单元留下哪些路标？",
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-semantic-03",
        "group": "semantic_paraphrase",
        "query": (
            "提问者没有复述原文词汇，却希望命中意思接近的内容；"
            "成熟方案会怎样表示文本并完成匹配？"
        ),
        "required_points": ["Embedding", "向量库", "相似度检索"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-semantic-04",
        "group": "semantic_paraphrase",
        "query": (
            "备课时只让本课目标范围内的材料进入模型输入，并把必要概念"
            "缺证写进质检，这一规则如何落实？"
        ),
        "required_points": [
            "学习目标",
            "章节知识点",
            "检索片段",
            "关键知识点",
            "审核报告",
            "知识覆盖率",
            "缺失点",
        ],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-semantic-05",
        "group": "semantic_paraphrase",
        "query": "资料确实答不了问题时，系统应该采取什么诚实响应，而不是看起来有根据地编造？",
        "required_points": ["知识库不足", "knowledge_insufficient", "伪造引用"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-semantic-06",
        "group": "semantic_paraphrase",
        "query": "评测资料问答服务时，怎样证明它既展示所用材料，也会在没找到材料时明确退让？",
        "required_points": ["引用片段", "回答依据", "检索为空", "降级提示"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v4-holdout-new-cross-01",
        "group": "cross_chapter",
        "query": (
            "查询命中相关段落之后，怎样先以课程目标筛选，再把选中"
            "内容交给模型，使关键结论可追溯？"
        ),
        "required_points": [
            "检索相关片段",
            "上下文",
            "具体来源",
            "学习目标",
            "章节知识点",
            "检索片段",
        ],
        "canonical_selector_ids": ["rag-boundary", "prompt-citation"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v4-holdout-new-cross-02",
        "group": "cross_chapter",
        "query": (
            "从标题层级切出可定位片段，到成熟版做语义召回，原文坐标和"
            "检索运行分别要保留哪些信息？"
        ),
        "required_points": [
            "文件路径",
            "片段序号",
            "标题",
            "摘要",
            "Embedding",
            "向量库",
            "相似度检索",
            "Top-K",
            "召回片段",
        ],
        "canonical_selector_ids": ["markdown-chunking", "embedding-vector"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v4-holdout-new-cross-03",
        "group": "cross_chapter",
        "query": "当检索找不到支撑时，内部不足标记与接口对用户的降级说明各承担什么责任？",
        "required_points": ["knowledge_insufficient", "伪造引用", "检索为空", "降级提示"],
        "canonical_selector_ids": ["embedding-vector", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v4-holdout-new-cross-04",
        "group": "cross_chapter",
        "query": (
            "同一 chunk 被课件、实操任务和测评题使用时，怎样既保存原文"
            "身份，又确保内容只围绕本章检索证据？"
        ),
        "required_points": [
            "chunk id",
            "课件",
            "测评题",
            "学习目标",
            "章节知识点",
            "检索片段",
        ],
        "canonical_selector_ids": ["markdown-chunking", "prompt-citation"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v4-holdout-new-cross-05",
        "group": "cross_chapter",
        "query": "从按教学目标挑选 evidence 到 API 返回引用依据，生成侧和验收侧分别检查哪些约束？",
        "required_points": ["学习目标", "章节知识点", "检索片段", "引用片段", "回答依据"],
        "canonical_selector_ids": ["prompt-citation", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v4-holdout-new-cross-06",
        "group": "cross_chapter",
        "query": (
            "一次可审计问答从问题进入、先检索、装配上下文直至返回"
            "来源说明，基础边界和接口验收如何衔接？"
        ),
        "required_points": [
            "用户问题",
            "检索相关片段",
            "知识检索",
            "上下文",
            "回答",
            "引用片段",
            "回答依据",
            "具体来源",
        ],
        "canonical_selector_ids": ["rag-boundary", "fastapi-acceptance"],
        "relevance_grades": [2, 3],
    },
    {
        "logical_key": "v4-holdout-new-noanswer-01",
        "group": "no_answer",
        "query": "古法蓝染中靛泥还原液的碱度如何判定？",
        "required_points": ["古法蓝染", "靛泥", "还原液", "碱度"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v4-holdout-new-noanswer-02",
        "group": "no_answer",
        "query": "深海热液喷口的黑烟囱矿物如何取样保存？",
        "required_points": ["深海热液喷口", "黑烟囱矿物", "取样", "保存"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v4-holdout-new-noanswer-03",
        "group": "no_answer",
        "query": "中古汉语入声韵尾在方言比较中怎样重建？",
        "required_points": ["中古汉语", "入声韵尾", "方言比较", "重建"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v4-holdout-new-noanswer-04",
        "group": "no_answer",
        "query": "冰壶比赛中旋转圈数会怎样改变弯曲轨迹？",
        "required_points": ["冰壶", "旋转圈数", "弯曲轨迹"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v4-holdout-new-noanswer-05",
        "group": "no_answer",
        "query": "光伏逆变器的孤岛保护阈值应怎样整定？",
        "required_points": ["光伏逆变器", "孤岛保护", "阈值", "整定"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v4-holdout-new-noanswer-06",
        "group": "no_answer",
        "query": "珊瑚礁白化监测应采用哪些水下样方指标？",
        "required_points": ["珊瑚礁白化", "监测", "水下样方", "指标"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministically author retrieval-eval-v4 data and freeze "
            "metadata. Candidate development and holdout are never invoked."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify checked-in v4 artifacts without writing them.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    counts = {
        group: sum(
            case.get("group") == group for case in NEW_V4_HOLDOUT_CASES
        )
        for group in GROUPS
    }
    if len(NEW_V4_HOLDOUT_CASES) != 30 or any(
        count != 6 for count in counts.values()
    ):
        raise SystemExit(
            "retrieval-eval-v4 authoring incomplete; refusing to generate "
            f"artifacts (total={len(NEW_V4_HOLDOUT_CASES)}, groups={counts})"
        )
    dataset, freeze = build_artifacts()
    dataset_bytes = _json_bytes(dataset)
    initial_freeze_bytes = _json_bytes(freeze)
    initial_freeze_sha256 = _sha256(initial_freeze_bytes)
    baseline_bound = freeze["keyword_baseline"]["status"] == "FROZEN"

    if args.check:
        if not baseline_bound:
            raise SystemExit("retrieval-eval-v4 baseline is not frozen")
        if V4_INITIAL_DATA_FREEZE_SHA256.startswith("__"):
            raise SystemExit(
                "retrieval-eval-v4 initial freeze hash is not pinned"
            )
        if initial_freeze_sha256 != V4_INITIAL_DATA_FREEZE_SHA256:
            raise SystemExit(
                "retrieval-eval-v4 initial data freeze drift: "
                f"expected {V4_INITIAL_DATA_FREEZE_SHA256}, "
                f"got {initial_freeze_sha256}"
            )
        failures: list[str] = []
        if (
            not V4_DATASET_PATH.exists()
            or V4_DATASET_PATH.read_bytes() != dataset_bytes
        ):
            failures.append(str(V4_DATASET_PATH))
        if not V4_FREEZE_PATH.exists():
            failures.append(str(V4_FREEZE_PATH))
        else:
            try:
                _validate_append_only_freeze(
                    initial_freeze=freeze,
                    current_freeze=_read_json(V4_FREEZE_PATH),
                    current_freeze_bytes=V4_FREEZE_PATH.read_bytes(),
                )
            except (TypeError, ValueError) as exc:
                failures.append(f"{V4_FREEZE_PATH} ({exc})")
        if failures:
            raise SystemExit(
                "retrieval-eval-v4 generated artifact drift: "
                + ", ".join(failures)
            )
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "dataset_sha256": _sha256(dataset_bytes),
                    "initial_data_freeze_sha256": initial_freeze_sha256,
                    "current_freeze_sha256": _sha256(
                        V4_FREEZE_PATH.read_bytes()
                    ),
                    "baseline_sha256": freeze["keyword_baseline"][
                        "sha256"
                    ],
                },
                sort_keys=True,
            )
        )
        return 0

    V4_DATASET_PATH.write_bytes(dataset_bytes)
    freeze_status = "WRITTEN_INITIAL_DATA_FREEZE"
    if V4_FREEZE_PATH.exists():
        current_freeze_bytes = V4_FREEZE_PATH.read_bytes()
        current_freeze = _read_json(V4_FREEZE_PATH)
        if current_freeze_bytes == initial_freeze_bytes:
            freeze_status = "UNCHANGED_INITIAL_DATA_FREEZE"
        elif _can_upgrade_pending_baseline(
            current_freeze=current_freeze,
            baseline_bound_freeze=freeze,
        ):
            V4_FREEZE_PATH.write_bytes(initial_freeze_bytes)
            freeze_status = "BOUND_FROZEN_KEYWORD_BASELINE"
        else:
            _validate_append_only_freeze(
                initial_freeze=freeze,
                current_freeze=current_freeze,
                current_freeze_bytes=current_freeze_bytes,
            )
            freeze_status = "PRESERVED_APPEND_ONLY_EVIDENCE"
    else:
        V4_FREEZE_PATH.write_bytes(initial_freeze_bytes)
    if (
        baseline_bound
        and not V4_INITIAL_DATA_FREEZE_SHA256.startswith("__")
        and initial_freeze_sha256 != V4_INITIAL_DATA_FREEZE_SHA256
    ):
        raise SystemExit(
            "retrieval-eval-v4 initial data freeze drift: "
            f"expected {V4_INITIAL_DATA_FREEZE_SHA256}, "
            f"got {initial_freeze_sha256}"
        )
    print(
        json.dumps(
            {
                "status": "WRITTEN",
                "dataset_sha256": _sha256(dataset_bytes),
                "initial_data_freeze_sha256": initial_freeze_sha256,
                "current_freeze_sha256": _sha256(
                    V4_FREEZE_PATH.read_bytes()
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
    v3_freeze = _read_json(V3_FREEZE_PATH)
    v3_state = _read_json(V3_STATE_PATH)
    v3_holdout_report = _read_json(V3_HOLDOUT_REPORT_PATH)
    _validate_source(v3, v3_freeze, v3_state, v3_holdout_report)

    hashes = {
        "v1": _sha256(V1_DATASET_PATH.read_bytes()),
        "v2": _sha256(V2_DATASET_PATH.read_bytes()),
        "v3": _sha256(V3_DATASET_PATH.read_bytes()),
        "v3_freeze": _sha256(V3_FREEZE_PATH.read_bytes()),
        "v3_state": _sha256(V3_STATE_PATH.read_bytes()),
        "v3_holdout_report": _sha256(V3_HOLDOUT_REPORT_PATH.read_bytes()),
    }
    inherited = [
        _inherited_case(case, source_sha256=hashes["v3"])
        for case in v3["cases"]
    ]
    new_holdout = [
        _new_holdout_case(spec) for spec in NEW_V4_HOLDOUT_CASES
    ]
    cases = [*inherited, *new_holdout]
    _assign_opaque_ids_and_order(cases)
    historical_datasets = [
        ("retrieval-eval-v1", hashes["v1"], v1),
        ("retrieval-eval-v2", hashes["v2"], v2),
        ("retrieval-eval-v3", hashes["v3"], v3),
    ]

    dataset = copy.deepcopy(v3)
    dataset.update(
        {
            "dataset_id": "retrieval-eval-v4",
            "dataset_version": "4",
            "description": (
                "Synthetic, test-scope retrieval-eval-v4. Development "
                "inherits every v3 development and consumed failed holdout "
                "case without query or truth changes. The newly authored "
                "30-case programmatic holdout is single-use, not "
                "cryptographically sealed or independently blind."
            ),
            "cases": cases,
            "version_history": {
                "source_dataset_id": "retrieval-eval-v3",
                "source_dataset_sha256": hashes["v3"],
                "source_freeze_sha256": hashes["v3_freeze"],
                "source_state_sha256": hashes["v3_state"],
                "source_holdout_report_path": (
                    "evidence/retrieval-eval-v3-holdout-once.json"
                ),
                "source_holdout_report_sha256": hashes[
                    "v3_holdout_report"
                ],
                "source_holdout_report_canonical_json_sha256": (
                    v3_freeze["holdout_result"][
                        "report_canonical_json_sha256"
                    ]
                ),
                "source_case_count": 120,
                "source_development_case_count": 90,
                "source_holdout_case_count": 30,
                "source_evaluation_version_status": "HOLDOUT_FAIL",
                "source_holdout_disposition": "FAIL",
                "source_holdout_consumed": True,
                "source_holdout_failed_gates": list(
                    v3_freeze["holdout_result"]["failed_gates"]
                ),
                "source_holdout_no_answer_strict_abstention": "6/6",
                "source_holdout_answerable_not_false_insufficient": "22/24",
                "inherited_source_development_case_count": 90,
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
                template_terms=v3["version_query_audit"]["template"][
                    "terms"
                ],
            ),
            "opaque_case_identity_policy": {
                "contract_version": (
                    "knowledge.retrieval-eval-case-identity.v1"
                ),
                "id_format": (
                    "v4-case-<first 16 lowercase hex chars of SHA-256>"
                ),
                "id_namespace": V4_ID_NAMESPACE,
                "order_namespace": V4_ORDER_NAMESPACE,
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
        v3_freeze=v3_freeze,
        dataset_bytes=dataset_bytes,
        hashes=hashes,
        baseline_sha256=baseline_sha256,
    )
    return dataset, freeze


def _validate_source(
    v3: Mapping[str, Any],
    v3_freeze: Mapping[str, Any],
    v3_state: Mapping[str, Any],
    v3_holdout_report: Mapping[str, Any],
) -> None:
    disposition = v3_freeze.get("version_disposition")
    holdout_disposition = (
        disposition.get("holdout")
        if isinstance(disposition, Mapping)
        else None
    )
    holdout_result = v3_freeze.get("holdout_result")
    state_holdout = v3_state.get("holdout")
    if (
        v3.get("dataset_id") != "retrieval-eval-v3"
        or v3.get("dataset_version") != "3"
        or len(v3.get("cases", [])) != 120
        or _sha256(V3_DATASET_PATH.read_bytes()) != V3_DATASET_SHA256
        or _sha256(V3_FREEZE_PATH.read_bytes())
        != V3_FINAL_FREEZE_SHA256
        or _sha256(V3_STATE_PATH.read_bytes()) != V3_FINAL_STATE_SHA256
        or _sha256(V3_HOLDOUT_REPORT_PATH.read_bytes())
        != V3_HOLDOUT_REPORT_SHA256
        or v3_freeze.get("dataset_sha256") != V3_DATASET_SHA256
        or disposition.get("status") != "HOLDOUT_FAIL"
        or not isinstance(holdout_disposition, Mapping)
        or holdout_disposition.get("status") != "FAIL"
        or holdout_disposition.get("consumed") is not True
        or not isinstance(holdout_result, Mapping)
        or holdout_result.get("status") != "FAIL"
        or holdout_result.get("consumed") is not True
        or holdout_result.get("report_sha256")
        != V3_HOLDOUT_REPORT_SHA256
        or holdout_result.get("state_sha256") != V3_FINAL_STATE_SHA256
        or v3_state.get("holdout_status") != "FAIL"
        or not isinstance(state_holdout, Mapping)
        or state_holdout.get("status") != "FAIL"
        or state_holdout.get("report_raw_sha256")
        != V3_HOLDOUT_REPORT_SHA256
        or state_holdout.get("reservation_id")
        != v3_state.get("holdout_reservation")
        or v3_holdout_report.get("status") != "FAIL"
        or v3_holdout_report.get("split") != "holdout"
        or v3_holdout_report.get("dataset_sha256") != V3_DATASET_SHA256
    ):
        raise ValueError(
            "v4 requires the immutable consumed v3 HOLDOUT_FAIL evidence"
        )


def _inherited_case(
    source_case: Mapping[str, Any],
    *,
    source_sha256: str,
) -> dict[str, Any]:
    result = copy.deepcopy(dict(source_case))
    result["split"] = "development"
    result["lineage"] = {
        "source_dataset_id": "retrieval-eval-v3",
        "source_dataset_sha256": source_sha256,
        "source_split": source_case["split"],
        "source_case_id": source_case["case_id"],
        "query_and_truth_transformation": "none",
        "evaluator_case_key": f"v4-inherited-{source_case['case_id']}",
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
            for selector_id, grade in zip(
                selector_ids,
                grades,
                strict=True,
            )
        ],
        "expected_knowledge_insufficient": spec["group"] == "no_answer",
        "source_authorization_id": "eduagent-rag-demo-derived",
        "data_scope": "test",
        "synthetic": True,
        "lineage": {
            "derivation": (
                "new synthetic v4 holdout authored from the canonical "
                "five-chunk snapshot"
                if spec["group"] != "no_answer"
                else (
                    "new synthetic v4 holdout authored as a clearly "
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
        digest = _sha256(f"{V4_ID_NAMESPACE}\0{logical_key}")
        case["case_id"] = f"v4-case-{digest[:16]}"
    cases.sort(
        key=lambda case: _sha256(
            f"{V4_ORDER_NAMESPACE}\0"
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
    if len(historical_cases) != 270:
        raise ValueError(
            "v4 recursive history must contain exactly 270 records"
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
        query = case["query"]
        normalized_sha256 = _sha256(_normalize_query(query))
        template_sha256 = _sha256(template_normalizer(query))
        normalized_hashes.append(normalized_sha256)
        template_hashes.append(template_sha256)
        per_historical = [
            (
                _trigram_jaccard(query, historical["query"]),
                historical["case_id"],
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
                _trigram_jaccard(query, prior["query"]),
                case["case_id"],
                prior["case_id"],
            )
            for prior in new_cases[:index]
        )

    if (
        len(normalized_hashes) != len(set(normalized_hashes))
        or historical_normalized.intersection(normalized_hashes)
    ):
        raise ValueError("v4 normalized query collision")
    if (
        len(template_hashes) != len(set(template_hashes))
        or historical_templates.intersection(template_hashes)
    ):
        raise ValueError("v4 query template collision")
    historical_maximum = max(historical_pairs)
    internal_maximum = max(internal_pairs)
    if historical_maximum[0] >= 0.55 or internal_maximum[0] >= 0.55:
        raise ValueError(
            "v4 near duplicate rejected: "
            f"historical={historical_maximum}, internal={internal_maximum}"
        )
    terms = list(template_terms)
    return {
        "contract_version": "knowledge.retrieval-eval-query-audit.v1",
        "historical_dataset_id": "retrieval-eval-v3",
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
                json.dumps(
                    terms,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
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
            "maximum_internal_similarity": round(
                internal_maximum[0],
                6,
            ),
            "maximum_internal_pair": list(internal_maximum[1:]),
            "status": "PASS",
        },
        "cases": evidence,
    }


def _build_freeze(
    *,
    v3_freeze: Mapping[str, Any],
    dataset_bytes: bytes,
    hashes: Mapping[str, str],
    baseline_sha256: str,
) -> dict[str, Any]:
    freeze = copy.deepcopy(dict(v3_freeze))
    freeze.pop(V4_INITIAL_FREEZE_ANCHOR_FIELD, None)
    candidate_parameters = copy.deepcopy(
        dict(v3_freeze["candidate_parameters"])
    )
    candidate_parameters.update(
        {
            "config_canonical_sha256": (
                V4_PRE_REMEDIATION_CONFIG_SHA256
            ),
            "config_reference_status": (
                "PRE_REMEDIATION_ONLY_NOT_V4_CANDIDATE_FREEZE"
            ),
            "semantic_only_ambiguity": {
                "mode": "fail_closed",
                "applies_when": (
                    "no_required_points_and_no_positive_bm25_candidate"
                ),
                "metric": "raw_top1_minus_top2_vector_cosine",
                "raw_max_cosine_lower_inclusive": 0.475,
                "raw_max_cosine_upper_exclusive": 0.5,
                "minimum_margin": 0.002,
                "comparison": "reject_below",
            },
        }
    )
    candidate_parameters["candidate_binding"] = {
        **candidate_parameters["candidate_binding"],
        "status": "PENDING_FIRST_AUTHORITATIVE_V4_DEVELOPMENT",
    }
    freeze.update(
        {
            "dataset_id": "retrieval-eval-v4",
            "dataset_version": "4",
            "dataset_path": "retrieval-eval-v4.json",
            "dataset_bytes": len(dataset_bytes),
            "dataset_sha256": _sha256(dataset_bytes),
            "scope": {
                **freeze["scope"],
                "query_case_count": 150,
                "cumulative_public_development_case_count": 120,
                "newly_authored_development_case_count": 0,
                "new_programmatic_holdout_case_count": 30,
            },
            "partition_policy": {
                **freeze["partition_policy"],
                "development_case_count": 120,
                "holdout_case_count": 30,
                "groups_by_split": {
                    "development": {group: 24 for group in GROUPS},
                    "holdout": {group: 6 for group in GROUPS},
                },
                "development_lineage": {
                    "v3_public_development_case_count": 90,
                    "v3_consumed_failed_holdout_case_count": 30,
                    "new_v4_development_case_count": 0,
                    "query_or_truth_transformations": 0,
                },
                "development_use": (
                    "cumulative authoritative candidate calibration; "
                    "inherits all 120 v3 development and consumed failed "
                    "holdout queries and truth records"
                ),
                "holdout_use": (
                    "single candidate execution only after v4 development "
                    "PASS, candidate freeze and full pre-holdout regression"
                ),
                "holdout_novelty_policy": (
                    "all 30 newly authored v4 holdout queries have zero "
                    "normalized-query hash collisions, zero frozen-template "
                    "collisions and character-trigram Jaccard below 0.55 "
                    "against all 270 v1/v2/v3 historical records and one "
                    "another"
                ),
                "post_holdout_change_policy": (
                    "preserve the consumed v4 report and create "
                    "retrieval-eval-v5; never rerun v4 holdout"
                ),
                "case_identity_policy": {
                    "contract_version": (
                        "knowledge.retrieval-eval-case-identity.v1"
                    ),
                    "id_format": (
                        "v4-case-<first 16 lowercase hex chars of SHA-256>"
                    ),
                    "id_namespace": V4_ID_NAMESPACE,
                    "order_namespace": V4_ORDER_NAMESPACE,
                    "label_dimensions_in_candidate_visible_id": [],
                },
            },
            "candidate_parameters": candidate_parameters,
            "prior_version_history": {
                **freeze.get("prior_version_history", {}),
                "retrieval_eval_v3": {
                    "dataset_sha256": hashes["v3"],
                    "freeze_sha256": hashes["v3_freeze"],
                    "development_case_count": 90,
                    "consumed_holdout_case_count": 30,
                    "evaluation_version_status": "HOLDOUT_FAIL",
                    "holdout_status": "FAIL",
                    "holdout_consumed": True,
                    "holdout_report_path": (
                        "evidence/retrieval-eval-v3-holdout-once.json"
                    ),
                    "holdout_report_sha256": hashes[
                        "v3_holdout_report"
                    ],
                    "holdout_report_canonical_json_sha256": (
                        v3_freeze["holdout_result"][
                            "report_canonical_json_sha256"
                        ]
                    ),
                    "final_state_path": "retrieval-eval-v3.state.json",
                    "final_state_sha256": hashes["v3_state"],
                    "candidate_signature": v3_freeze[
                        "holdout_result"
                    ]["candidate_signature_at_execution"],
                    "evaluation_definition_sha256": v3_freeze[
                        "holdout_result"
                    ]["evaluation_definition_sha256"],
                    "holdout_reservation_id": v3_freeze[
                        "holdout_result"
                    ]["reservation_id"],
                    "failed_gates": list(
                        v3_freeze["holdout_result"]["failed_gates"]
                    ),
                    "no_answer_strict_abstention": "6/6",
                    "answerable_not_false_insufficient": "22/24",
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
                "holdout": {
                    "status": "NOT_RUN",
                    "consumed": False,
                },
            },
            "keyword_baseline": {
                "strategy": "knowledge.keyword-baseline.v1",
                "path": "retrieval-eval-v4-keyword-baseline.json",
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
    if not V4_BASELINE_PATH.exists():
        return "0" * 64
    baseline_bytes = V4_BASELINE_PATH.read_bytes()
    try:
        baseline = json.loads(baseline_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("existing v4 baseline is invalid JSON") from exc
    if (
        baseline.get("dataset_id") != "retrieval-eval-v4"
        or baseline.get("dataset_version") != "4"
        or baseline.get("dataset_sha256") != _sha256(dataset_bytes)
        or baseline.get("strategy") != "knowledge.keyword-baseline.v1"
    ):
        raise ValueError("existing v4 baseline does not bind this dataset")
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
    allowed_keys = expected_keys | {V4_INITIAL_FREEZE_ANCHOR_FIELD}
    current_keys = set(current_freeze)
    if current_keys != allowed_keys:
        raise ValueError(
            "freeze top-level fields changed outside append-only evidence"
        )
    if (
        current_freeze.get(V4_INITIAL_FREEZE_ANCHOR_FIELD)
        != V4_INITIAL_DATA_FREEZE_SHA256
    ):
        raise ValueError("initial data freeze SHA-256 anchor mismatch")
    drifted_fields = [
        key
        for key, expected_value in initial_freeze.items()
        if key not in V4_APPEND_ONLY_EVIDENCE_FIELDS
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
            re.escape(term)
            for term in sorted(terms, key=len, reverse=True)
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
