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
V2_FREEZE_PATH = DATA_DIR / "retrieval-eval-v2.freeze.json"
V3_DATASET_PATH = DATA_DIR / "retrieval-eval-v3.json"
V3_FREEZE_PATH = DATA_DIR / "retrieval-eval-v3.freeze.json"
V3_BASELINE_PATH = DATA_DIR / "retrieval-eval-v3-keyword-baseline.json"

V3_INITIAL_DATA_FREEZE_SHA256 = (
    "0405585d54b19b9ecbd6bf98a703ced81d6cbe6958a00032bc4a91f6804b7a04"
)
V3_APPEND_ONLY_EVIDENCE_FIELDS = frozenset(
    {
        "development_attempts",
        "development_result",
        "holdout_result",
        "version_disposition",
    }
)
V3_INITIAL_FREEZE_ANCHOR_FIELD = "initial_data_freeze_sha256"

V3_ID_NAMESPACE = "retrieval-eval-v3-opaque-case-id-v1"
V3_ORDER_NAMESPACE = "retrieval-eval-v3-case-order-v1"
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


NEW_HOLDOUT_CASES: tuple[dict[str, Any], ...] = (
    {
        "logical_key": "v3-holdout-new-exact-01",
        "group": "exact_term",
        "query": "术语核对：RAG 的全称是什么，查到的相关片段又作为何物交给模型？",
        "required_points": ["检索增强生成", "相关片段", "上下文"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-exact-02",
        "group": "exact_term",
        "query": "结构化 Markdown 知识文件要求保留领域、难度之外的哪些组成？",
        "required_points": ["标题", "领域", "难度", "知识点", "正文结构"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-exact-03",
        "group": "exact_term",
        "query": "成熟版相似度检索与当前轻量验证链路分别采用哪些机制？",
        "required_points": ["Embedding", "向量库", "关键词检索"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-exact-04",
        "group": "exact_term",
        "query": "Prompt 上下文筛选必须同时贴合哪两个教学约束？",
        "required_points": ["学习目标", "章节知识点"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-exact-05",
        "group": "exact_term",
        "query": "知识覆盖率下降时，审核报告还应列出什么并说明何种依据缺失？",
        "required_points": ["知识覆盖率", "审核报告", "缺失点", "检索依据"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-exact-06",
        "group": "exact_term",
        "query": "FastAPI 问答验收要求在检索为空时返回哪类明确反馈？",
        "required_points": ["知识检索", "检索为空", "降级提示"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-code-01",
        "group": "code_symbol",
        "query": "`chunk id` 应怎样随课件产物保存以回指原切片？",
        "required_points": ["chunk id", "课件"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-code-02",
        "group": "code_symbol",
        "query": "`knowledge_insufficient` 表明资料状态时，为什么不得补造 citation？",
        "required_points": ["knowledge_insufficient", "伪造引用"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-code-03",
        "group": "code_symbol",
        "query": "`Top-K` 审计条目要同时包含哪些召回与覆盖信息？",
        "required_points": ["Top-K", "召回片段", "知识标签", "缺失点"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-code-04",
        "group": "code_symbol",
        "query": "`Embedding` 配合向量库执行的核心检索类型是什么？",
        "required_points": ["Embedding", "向量库", "相似度检索"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-code-05",
        "group": "code_symbol",
        "query": "`FastAPI` handler 的最小闭环由 question、retrieval、context、answer 哪些动作组成？",
        "required_points": ["用户问题", "知识检索", "上下文", "回答"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-code-06",
        "group": "code_symbol",
        "query": "`Prompt` 中的 evidence 应依据哪些学习维度进行准入？",
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-semantic-01",
        "group": "semantic_paraphrase",
        "query": "让生成器先阅读查到的材料再开口，主要是在控制哪一种可靠性风险并留下什么线索？",
        "required_points": ["幻觉风险", "具体来源"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-semantic-02",
        "group": "semantic_paraphrase",
        "query": "长文按章节层级拆成小段后，哪些记录能让人准确回到原处？",
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-semantic-03",
        "group": "semantic_paraphrase",
        "query": "用户换了一套说法但含义相近，系统靠什么数值表示和比对方式找回材料？",
        "required_points": ["Embedding", "相似度检索"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-semantic-04",
        "group": "semantic_paraphrase",
        "query": "给一节课挑参考资料时，怎样防止无关章节内容混入生成上下文？",
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-semantic-05",
        "group": "semantic_paraphrase",
        "query": "必讲概念没有任何资料佐证，质检结果应如何暴露这块空白？",
        "required_points": ["审核报告", "知识覆盖率", "缺失点"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-semantic-06",
        "group": "semantic_paraphrase",
        "query": "接口不只交付结论，还要让调用方看出材料出处；验收时该查什么？",
        "required_points": ["引用片段", "回答依据"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v3-holdout-new-cross-01",
        "group": "cross_chapter",
        "query": "为降低自由生成风险，资料查回后还要怎样围绕本节目标筛选再交给模型？",
        "required_points": ["幻觉风险", "相关片段", "学习目标", "检索片段"],
        "canonical_selector_ids": ["rag-boundary", "prompt-citation"],
        "relevance_grades": [2, 3],
    },
    {
        "logical_key": "v3-holdout-new-cross-02",
        "group": "cross_chapter",
        "query": "从章节切片建立身份到相似度召回，怎样同时记录原文定位和检索清单？",
        "required_points": ["文件路径", "片段序号", "Top-K", "召回片段"],
        "canonical_selector_ids": ["markdown-chunking", "embedding-vector"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v3-holdout-new-cross-03",
        "group": "cross_chapter",
        "query": "资料库没有答案时，检索层与 HTTP 服务应怎样共同做到不造来源且明确告知降级？",
        "required_points": ["knowledge_insufficient", "伪造引用", "检索为空", "降级提示"],
        "canonical_selector_ids": ["embedding-vector", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v3-holdout-new-cross-04",
        "group": "cross_chapter",
        "query": "教学产物引用某个切片后，问答接口如何继续把同一证据和回答根据交给用户？",
        "required_points": ["chunk id", "引用片段", "回答依据"],
        "canonical_selector_ids": ["markdown-chunking", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v3-holdout-new-cross-05",
        "group": "cross_chapter",
        "query": "本章证据进入生成上下文后，服务验收如何同时核对筛选条件、引用和回答根据？",
        "required_points": ["学习目标", "检索片段", "引用片段", "回答依据"],
        "canonical_selector_ids": ["prompt-citation", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v3-holdout-new-cross-06",
        "group": "cross_chapter",
        "query": "完整 RAG 闭环如何把知识库检索、Top-K 记录、上下文和可追溯结论串起来？",
        "required_points": ["知识库", "Top-K", "上下文", "具体来源"],
        "canonical_selector_ids": ["rag-boundary", "embedding-vector"],
        "relevance_grades": [3, 2],
    },
    {
        "logical_key": "v3-holdout-new-noanswer-01",
        "group": "no_answer",
        "query": "十二平均律钢琴调律时，纯五度应压窄多少音分？",
        "required_points": ["十二平均律", "纯五度", "音分"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v3-holdout-new-noanswer-02",
        "group": "no_answer",
        "query": "锂电池包液冷板的流道压降应按什么工况计算？",
        "required_points": ["锂电池包", "液冷板", "流道压降"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v3-holdout-new-noanswer-03",
        "group": "no_answer",
        "query": "蝴蝶兰根腐后更换植料的消毒配比是多少？",
        "required_points": ["蝴蝶兰", "根腐", "植料", "消毒配比"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v3-holdout-new-noanswer-04",
        "group": "no_answer",
        "query": "十年期国债到期收益率与久期如何联动？",
        "required_points": ["十年期国债", "到期收益率", "久期"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v3-holdout-new-noanswer-05",
        "group": "no_answer",
        "query": "亚马孙河洪水季支流航道水深通常怎样变化？",
        "required_points": ["亚马孙河", "洪水季", "支流航道", "水深"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v3-holdout-new-noanswer-06",
        "group": "no_answer",
        "query": "钢筋混凝土梁的抗剪箍筋间距怎样验算？",
        "required_points": ["钢筋混凝土梁", "抗剪箍筋", "间距", "验算"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministically author retrieval-eval-v3 data and freeze "
            "metadata. The candidate evaluation is never invoked."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify the checked-in dataset/freeze bytes instead of writing them.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    dataset, freeze = build_artifacts()
    initial_freeze_bytes = _json_bytes(freeze)
    initial_freeze_sha256 = _sha256(initial_freeze_bytes)
    if initial_freeze_sha256 != V3_INITIAL_DATA_FREEZE_SHA256:
        raise SystemExit(
            "retrieval-eval-v3 initial data freeze drift: "
            f"expected {V3_INITIAL_DATA_FREEZE_SHA256}, "
            f"got {initial_freeze_sha256}"
        )
    expected = {
        V3_DATASET_PATH: _json_bytes(dataset),
    }
    if args.check:
        failures = [
            str(path)
            for path, content in expected.items()
            if not path.exists() or path.read_bytes() != content
        ]
        if not V3_FREEZE_PATH.exists():
            failures.append(str(V3_FREEZE_PATH))
        else:
            try:
                current_freeze = _read_json(V3_FREEZE_PATH)
                _validate_append_only_freeze(
                    initial_freeze=freeze,
                    current_freeze=current_freeze,
                    current_freeze_bytes=V3_FREEZE_PATH.read_bytes(),
                )
            except (TypeError, ValueError) as exc:
                failures.append(f"{V3_FREEZE_PATH} ({exc})")
        if failures:
            raise SystemExit(
                "retrieval-eval-v3 generated artifact drift: "
                + ", ".join(failures)
            )
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "dataset_sha256": _sha256(expected[V3_DATASET_PATH]),
                    "initial_data_freeze_sha256": initial_freeze_sha256,
                    "current_freeze_sha256": _sha256(
                        V3_FREEZE_PATH.read_bytes()
                    ),
                }
            )
        )
        return 0
    for path, content in expected.items():
        path.write_bytes(content)
    freeze_status = "WRITTEN_INITIAL_DATA_FREEZE"
    if V3_FREEZE_PATH.exists():
        current_freeze_bytes = V3_FREEZE_PATH.read_bytes()
        if current_freeze_bytes != initial_freeze_bytes:
            _validate_append_only_freeze(
                initial_freeze=freeze,
                current_freeze=_read_json(V3_FREEZE_PATH),
                current_freeze_bytes=current_freeze_bytes,
            )
            freeze_status = "PRESERVED_APPEND_ONLY_EVIDENCE"
        else:
            V3_FREEZE_PATH.write_bytes(initial_freeze_bytes)
    else:
        V3_FREEZE_PATH.write_bytes(initial_freeze_bytes)
    print(
        json.dumps(
            {
                "status": "WRITTEN",
                "dataset_sha256": _sha256(expected[V3_DATASET_PATH]),
                "initial_data_freeze_sha256": initial_freeze_sha256,
                "current_freeze_sha256": _sha256(
                    V3_FREEZE_PATH.read_bytes()
                ),
                "freeze_status": freeze_status,
                "baseline_bound": V3_BASELINE_PATH.exists(),
            }
        )
    )
    return 0


def _validate_append_only_freeze(
    *,
    initial_freeze: Mapping[str, Any],
    current_freeze: Mapping[str, Any],
    current_freeze_bytes: bytes,
) -> None:
    if current_freeze_bytes == _json_bytes(initial_freeze):
        return

    expected_keys = set(initial_freeze)
    allowed_keys = expected_keys | {V3_INITIAL_FREEZE_ANCHOR_FIELD}
    current_keys = set(current_freeze)
    if current_keys != allowed_keys:
        missing = sorted(allowed_keys - current_keys)
        unexpected = sorted(current_keys - allowed_keys)
        raise ValueError(
            "freeze top-level fields changed outside append-only evidence "
            f"(missing={missing}, unexpected={unexpected})"
        )
    if (
        current_freeze.get(V3_INITIAL_FREEZE_ANCHOR_FIELD)
        != V3_INITIAL_DATA_FREEZE_SHA256
    ):
        raise ValueError("initial data freeze SHA-256 anchor mismatch")

    drifted_fields = [
        key
        for key, expected_value in initial_freeze.items()
        if key not in V3_APPEND_ONLY_EVIDENCE_FIELDS
        and current_freeze.get(key) != expected_value
    ]
    if drifted_fields:
        raise ValueError(
            "pre-evaluation freeze fields changed: "
            + ", ".join(sorted(drifted_fields))
        )


def build_artifacts() -> tuple[dict[str, Any], dict[str, Any]]:
    v1 = _read_json(V1_DATASET_PATH)
    v2 = _read_json(V2_DATASET_PATH)
    v2_freeze = _read_json(V2_FREEZE_PATH)
    _validate_source(v2, v2_freeze)
    v1_sha256 = _sha256(V1_DATASET_PATH.read_bytes())
    v2_sha256 = _sha256(V2_DATASET_PATH.read_bytes())
    v2_freeze_sha256 = _sha256(V2_FREEZE_PATH.read_bytes())

    inherited = [
        _inherited_case(case, source_sha256=v2_sha256)
        for case in v2["cases"]
    ]
    new_holdout = [_new_holdout_case(spec) for spec in NEW_HOLDOUT_CASES]
    cases = [*inherited, *new_holdout]
    _assign_opaque_ids_and_order(cases)
    historical_datasets = [
        ("retrieval-eval-v1", v1_sha256, v1),
        ("retrieval-eval-v2", v2_sha256, v2),
    ]

    dataset = copy.deepcopy(v2)
    dataset.update(
        {
            "dataset_id": "retrieval-eval-v3",
            "dataset_version": "3",
            "description": (
                "Synthetic, test-scope retrieval-eval-v3. Development "
                "inherits every v2 development and consumed holdout case "
                "without query or truth changes. The new 30-case holdout is "
                "programmatic and single-use, not cryptographically sealed "
                "or independently blind."
            ),
            "cases": cases,
            "version_history": {
                "source_dataset_id": "retrieval-eval-v2",
                "source_dataset_sha256": v2_sha256,
                "source_freeze_sha256": v2_freeze_sha256,
                "source_case_count": 90,
                "source_development_case_count": 60,
                "source_holdout_case_count": 30,
                "source_evaluation_version_status": "HOLDOUT_FAIL",
                "source_holdout_disposition": "FAIL",
                "source_holdout_consumed": True,
                "inherited_source_development_case_count": 60,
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
                template_terms=v2["version_query_audit"]["template"]["terms"],
            ),
            "opaque_case_identity_policy": {
                "contract_version": (
                    "knowledge.retrieval-eval-case-identity.v1"
                ),
                "id_format": (
                    "v3-case-<first 16 lowercase hex chars of SHA-256>"
                ),
                "id_namespace": V3_ID_NAMESPACE,
                "order_namespace": V3_ORDER_NAMESPACE,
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
        v2_freeze=v2_freeze,
        dataset_bytes=dataset_bytes,
        v1_sha256=v1_sha256,
        v2_sha256=v2_sha256,
        v2_freeze_sha256=v2_freeze_sha256,
        baseline_sha256=baseline_sha256,
    )
    return dataset, freeze


def _validate_source(
    v2: Mapping[str, Any],
    v2_freeze: Mapping[str, Any],
) -> None:
    disposition = v2_freeze.get("version_disposition")
    holdout = (
        disposition.get("holdout")
        if isinstance(disposition, Mapping)
        else None
    )
    if (
        v2.get("dataset_id") != "retrieval-eval-v2"
        or v2.get("dataset_version") != "2"
        or len(v2.get("cases", [])) != 90
        or v2_freeze.get("dataset_sha256")
        != _sha256(V2_DATASET_PATH.read_bytes())
        or not isinstance(holdout, Mapping)
        or disposition.get("status") != "HOLDOUT_FAIL"
        or holdout.get("status") != "FAIL"
        or holdout.get("consumed") is not True
    ):
        raise ValueError("v3 requires the immutable consumed v2 HOLDOUT_FAIL")


def _inherited_case(
    source_case: Mapping[str, Any],
    *,
    source_sha256: str,
) -> dict[str, Any]:
    result = copy.deepcopy(dict(source_case))
    result["split"] = "development"
    result["lineage"] = {
        "source_dataset_id": "retrieval-eval-v2",
        "source_dataset_sha256": source_sha256,
        "source_split": source_case["split"],
        "source_case_id": source_case["case_id"],
        "query_and_truth_transformation": "none",
        "evaluator_case_key": (
            f"v3-inherited-{source_case['case_id']}"
        ),
    }
    return result


def _new_holdout_case(spec: Mapping[str, Any]) -> dict[str, Any]:
    selector_ids = list(spec["canonical_selector_ids"])
    grades = list(spec["relevance_grades"])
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
                "new synthetic v3 holdout authored from the canonical "
                "five-chunk snapshot"
                if spec["group"] != "no_answer"
                else (
                    "new synthetic v3 holdout authored as a clearly "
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
        digest = _sha256(f"{V3_ID_NAMESPACE}\0{logical_key}")
        case["case_id"] = f"v3-case-{digest[:16]}"
    cases.sort(
        key=lambda case: _sha256(
            f"{V3_ORDER_NAMESPACE}\0"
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
            case_id
            for similarity, case_id in per_historical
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
        raise ValueError("v3 normalized query collision")
    if (
        len(template_hashes) != len(set(template_hashes))
        or historical_templates.intersection(template_hashes)
    ):
        raise ValueError("v3 query template collision")
    historical_maximum = max(historical_pairs)
    internal_maximum = max(internal_pairs)
    if historical_maximum[0] >= 0.55 or internal_maximum[0] >= 0.55:
        raise ValueError(
            "v3 near duplicate rejected: "
            f"historical={historical_maximum}, internal={internal_maximum}"
        )
    terms = list(template_terms)
    return {
        "contract_version": "knowledge.retrieval-eval-query-audit.v1",
        "historical_dataset_id": "retrieval-eval-v2",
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
    v2_freeze: Mapping[str, Any],
    dataset_bytes: bytes,
    v1_sha256: str,
    v2_sha256: str,
    v2_freeze_sha256: str,
    baseline_sha256: str,
) -> dict[str, Any]:
    freeze = copy.deepcopy(dict(v2_freeze))
    freeze.update(
        {
            "dataset_id": "retrieval-eval-v3",
            "dataset_version": "3",
            "dataset_path": "retrieval-eval-v3.json",
            "dataset_bytes": len(dataset_bytes),
            "dataset_sha256": _sha256(dataset_bytes),
            "scope": {
                **freeze["scope"],
                "query_case_count": 120,
                "cumulative_public_development_case_count": 90,
                "newly_authored_development_case_count": 0,
                "new_programmatic_holdout_case_count": 30,
            },
            "partition_policy": {
                **freeze["partition_policy"],
                "development_case_count": 90,
                "holdout_case_count": 30,
                "groups_by_split": {
                    "development": {group: 18 for group in GROUPS},
                    "holdout": {group: 6 for group in GROUPS},
                },
                "development_lineage": {
                    "v2_public_development_case_count": 60,
                    "v2_consumed_failed_holdout_case_count": 30,
                    "new_v3_development_case_count": 0,
                    "query_or_truth_transformations": 0,
                },
                "development_use": (
                    "cumulative authoritative candidate calibration; "
                    "inherits all 90 v2 development and consumed holdout "
                    "queries and truth records"
                ),
                "holdout_use": (
                    "single candidate execution only after v3 development "
                    "PASS and full pre-holdout regression"
                ),
                "holdout_novelty_policy": (
                    "all 30 newly authored v3 holdout queries have zero "
                    "normalized-query hash collisions, zero frozen-template "
                    "collisions and character-trigram Jaccard below 0.55 "
                    "against all 150 v1/v2 historical records and one another"
                ),
                "post_holdout_change_policy": (
                    "preserve the consumed v3 report and create "
                    "retrieval-eval-v4; never rerun v3 holdout"
                ),
                "case_identity_policy": {
                    "contract_version": (
                        "knowledge.retrieval-eval-case-identity.v1"
                    ),
                    "id_format": (
                        "v3-case-<first 16 lowercase hex chars of SHA-256>"
                    ),
                    "id_namespace": V3_ID_NAMESPACE,
                    "order_namespace": V3_ORDER_NAMESPACE,
                    "label_dimensions_in_candidate_visible_id": [],
                },
            },
            "prior_version_history": {
                **freeze.get("prior_version_history", {}),
                "retrieval_eval_v2": {
                    "dataset_sha256": v2_sha256,
                    "freeze_sha256": v2_freeze_sha256,
                    "development_case_count": 60,
                    "consumed_holdout_case_count": 30,
                    "evaluation_version_status": "HOLDOUT_FAIL",
                    "holdout_status": "FAIL",
                    "holdout_consumed": True,
                    "holdout_report_path": (
                        "evidence/retrieval-eval-v2-holdout-once.json"
                    ),
                    "holdout_report_sha256": v2_freeze[
                        "holdout_result"
                    ]["report_sha256"],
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
                "path": "retrieval-eval-v3-keyword-baseline.json",
                "sha256": baseline_sha256,
                "status": (
                    "FROZEN"
                    if baseline_sha256 != "0" * 64
                    else "PENDING_BASELINE_RUN"
                ),
            },
        }
    )
    freeze["candidate_parameters"]["candidate_binding"] = {
        **freeze["candidate_parameters"]["candidate_binding"],
        "status": "PENDING_FIRST_AUTHORITATIVE_V3_DEVELOPMENT",
    }
    # The v1 record is historical metadata; keep its dataset hash explicit.
    freeze["prior_version_history"]["retrieval_eval_v1"][
        "dataset_sha256"
    ] = v1_sha256
    return freeze


def _baseline_sha256_if_current(dataset_bytes: bytes) -> str:
    if not V3_BASELINE_PATH.exists():
        return "0" * 64
    baseline_bytes = V3_BASELINE_PATH.read_bytes()
    try:
        baseline = json.loads(baseline_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("existing v3 baseline is invalid JSON") from exc
    if (
        baseline.get("dataset_id") != "retrieval-eval-v3"
        or baseline.get("dataset_version") != "3"
        or baseline.get("dataset_sha256") != _sha256(dataset_bytes)
        or baseline.get("strategy") != "knowledge.keyword-baseline.v1"
    ):
        raise ValueError("existing v3 baseline does not bind this dataset")
    return _sha256(baseline_bytes)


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


def _read_json(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"expected JSON object: {path}")
    return raw


def _json_bytes(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")


def _sha256(value: str | bytes) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
