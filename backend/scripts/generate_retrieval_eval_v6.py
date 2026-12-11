from __future__ import annotations

import argparse
import copy
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

try:
    from scripts import generate_retrieval_eval_v5 as v5
except ModuleNotFoundError:  # Direct ``python scripts/...`` invocation.
    import generate_retrieval_eval_v5 as v5


BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "app" / "data" / "retrieval_eval"
V1_DATASET_PATH = DATA_DIR / "retrieval-eval-v1.json"
V2_DATASET_PATH = DATA_DIR / "retrieval-eval-v2.json"
V3_DATASET_PATH = DATA_DIR / "retrieval-eval-v3.json"
V4_DATASET_PATH = DATA_DIR / "retrieval-eval-v4.json"
V5_DATASET_PATH = DATA_DIR / "retrieval-eval-v5.json"
V5_FREEZE_PATH = DATA_DIR / "retrieval-eval-v5.freeze.json"
V5_STATE_PATH = DATA_DIR / "retrieval-eval-v5.state.json"
V5_HOLDOUT_REPORT_PATH = (
    DATA_DIR / "evidence" / "retrieval-eval-v5-holdout-once.json"
)
V6_DATASET_PATH = DATA_DIR / "retrieval-eval-v6.json"
V6_FREEZE_PATH = DATA_DIR / "retrieval-eval-v6.freeze.json"
V6_BASELINE_PATH = DATA_DIR / "retrieval-eval-v6-keyword-baseline.json"

V5_DATASET_SHA256 = (
    "e5dd439224b4a650b1f6ea5dc90f62ac90179f99ceb998a5231f5c3dad0ad19c"
)
V5_FINAL_FREEZE_SHA256 = (
    "59b275c12b195cb19f9c78f848a9b9fb99cdc510ba2797424017b420aceb696e"
)
V5_FINAL_STATE_SHA256 = (
    "c6fe132ca508af1364782fd59913305a3ed5e4dc6ea394f24a234ab0ffa810f6"
)
V5_HOLDOUT_REPORT_SHA256 = (
    "8847c0bdc6f216cd1399a2ff8c95969dabc62f2a3b2f53c4d3122d372577edca"
)
V5_HOLDOUT_REPORT_CANONICAL_SHA256 = (
    "ab4604e3d3c2aae722976881a1c4ea329aae124914e4000be0ec4228507e9dbb"
)
V5_HOLDOUT_RESERVATION_ID = (
    "9de9217fdb0798fc94a3c5c77c4864f013230f2d735491b9d6dbccfba07fd159"
)
V6_INITIAL_DATA_FREEZE_SHA256 = (
    "9c4e1e4680af7ad42948d1cbec6461c03cf765e9320fe7def3ae42f72f782477"
)
V6_INITIAL_FREEZE_ANCHOR_FIELD = "initial_data_freeze_sha256"
V6_APPEND_ONLY_EVIDENCE_FIELDS = frozenset(
    {
        "development_attempts",
        "development_result",
        "holdout_result",
        "version_disposition",
    }
)
V6_ID_NAMESPACE = "retrieval-eval-v6-opaque-case-id-v1"
V6_ORDER_NAMESPACE = "retrieval-eval-v6-case-order-v1"
GROUPS = (
    "exact_term",
    "code_symbol",
    "semantic_paraphrase",
    "cross_chapter",
    "no_answer",
)


# These are synthetic/test-only holdout queries. The candidate receives only
# case_id, query and query_tags; truth fields below remain evaluator-only.
NEW_V6_HOLDOUT_CASES: tuple[dict[str, Any], ...] = (
    {
        "logical_key": "v6-holdout-new-exact-01",
        "group": "exact_term",
        "query": "检索增强生成这一定义中，模型作答之前为何要先取出有关段落，并以什么身份提供给模型？",
        "required_points": ["检索增强生成", "检索相关片段", "上下文"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-exact-02",
        "group": "exact_term",
        "query": "一份 Markdown 资料切成独立单元以后，哪四类说明能让人确定单元来自哪个文件、处在何处并理解其概览？",
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-exact-03",
        "group": "exact_term",
        "query": "当前未接入向量库的验证方案，检索记录除命中片段外还必须列出哪些两个诊断维度？",
        "required_points": ["关键词检索", "Top-K", "知识标签", "缺失点"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-exact-04",
        "group": "exact_term",
        "query": "把证据塞入 Prompt 前，课程设计者应以什么目标与章节依据判定它是否可用？",
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-exact-05",
        "group": "exact_term",
        "query": "知识库问答的 FastAPI 服务收到提问以后，从搜集依据到响应共要走过哪四步？",
        "required_points": ["用户问题", "知识检索", "上下文", "回答"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-exact-06",
        "group": "exact_term",
        "query": "若库内材料不能证明一个结论，knowledge_insufficient 这一状态和引用处理各有什么硬性要求？",
        "required_points": ["knowledge_insufficient", "伪造引用"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-code-01",
        "group": "code_symbol",
        "query": "chunk_id 被写进课件、测评题和审核报告时，是为了让这些产物共享哪种回溯能力？",
        "required_points": ["chunk id", "课件", "测评题", "审核报告"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-code-02",
        "group": "code_symbol",
        "query": "切块条目 source_path / sequence_no / heading / summary 的每个键分别描述原文的哪项坐标或概况？",
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-code-03",
        "group": "code_symbol",
        "query": "对于 Top-K 审计，chunks、knowledge_tags 与 missing_points 不是同义字段：它们各保留什么？",
        "required_points": ["Top-K", "召回片段", "知识标签", "缺失点"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-code-04",
        "group": "code_symbol",
        "query": "返回字段 knowledge_insufficient 为真时，为什么 citations 不得伪装成已有证据？",
        "required_points": ["knowledge_insufficient", "伪造引用"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-code-05",
        "group": "code_symbol",
        "query": "将 Embedding 与向量库组合时，查询和资料片段之间完成的是哪一类相似性查找？",
        "required_points": ["Embedding", "向量库", "相似度检索"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-code-06",
        "group": "code_symbol",
        "query": "Prompt 的上下文白名单用 learning_goal 和 chapter_knowledge_point 排除什么样的内容？",
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-semantic-01",
        "group": "semantic_paraphrase",
        "query": "一段生成的教学说明要既不脱离资料又能核对出处，需要先怎样取证并留下怎样的可追溯信息？",
        "required_points": ["检索相关片段", "具体来源", "幻觉风险"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-semantic-02",
        "group": "semantic_paraphrase",
        "query": "不看标题正文，怎样让后来的人知道小段来自哪个文档、排第几段、题名和概要是什么？",
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-semantic-03",
        "group": "semantic_paraphrase",
        "query": "在轻量原型尚未使用语义库时，怎样把命中内容和内容缺口暴露给质量检查者？",
        "required_points": ["关键词检索", "召回片段", "知识标签", "缺失点"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-semantic-04",
        "group": "semantic_paraphrase",
        "query": "有材料与提问沾边却不服务当前课时，为什么不能成为模型输入？应依照哪些课程参照过滤？",
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-semantic-05",
        "group": "semantic_paraphrase",
        "query": "想让调用者审查答复是否可靠，接口除答复外需要展示哪两项东西，并在什么情况下给退路？",
        "required_points": ["引用片段", "回答依据", "检索为空", "降级提示"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-semantic-06",
        "group": "semantic_paraphrase",
        "query": "读者换一套表达方式问同一个 RAG 主题，成熟检索为什么需要先把文本转成数值表征？",
        "required_points": ["Embedding", "向量库", "相似度检索"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v6-holdout-new-cross-01",
        "group": "cross_chapter",
        "query": "把 Markdown 文件按照二三级标题拆为 chunk 后，课程内容引用它之前还必须由 Prompt 按哪两类教学条件筛选？",
        "required_points": ["二级或三级标题", "片段序号", "课程内容", "学习目标", "章节知识点"],
        "canonical_selector_ids": ["markdown-chunking", "prompt-citation"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v6-holdout-new-cross-02",
        "group": "cross_chapter",
        "query": "RAG 先从知识库取片段再作为上下文交给模型，FastAPI 返回时怎样把材料出处和回答依据一起呈现？",
        "required_points": ["检索相关片段", "上下文", "具体来源", "回答依据"],
        "canonical_selector_ids": ["rag-boundary", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v6-holdout-new-cross-03",
        "group": "cross_chapter",
        "query": "轻量检索的 Top-K 审计怎样与 FastAPI 的空结果降级配合，让内部缺失和用户可见提示一致？",
        "required_points": ["Top-K", "知识标签", "缺失点", "检索为空", "降级提示"],
        "canonical_selector_ids": ["embedding-vector", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v6-holdout-new-cross-04",
        "group": "cross_chapter",
        "query": "为了减少幻觉，资料检索得到片段后还要按学习目标选择才能拼入 Prompt；这两个环节怎样互相约束？",
        "required_points": ["幻觉风险", "检索相关片段", "学习目标", "章节知识点"],
        "canonical_selector_ids": ["rag-boundary", "prompt-citation"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v6-holdout-new-cross-05",
        "group": "cross_chapter",
        "query": "一面保存标题、路径与片段序号，一面记录 Top-K、知识标签和缺失点，分别支撑来源定位与什么诊断？",
        "required_points": ["文件路径", "片段序号", "标题", "Top-K", "知识标签", "缺失点"],
        "canonical_selector_ids": ["markdown-chunking", "embedding-vector"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v6-holdout-new-cross-06",
        "group": "cross_chapter",
        "query": "当关键知识点没有检索依据时，Prompt 审核报告怎样记录缺失；同一问答服务在检索空时又如何返回可理解的降级？",
        "required_points": ["关键知识点", "审核报告", "缺失点", "检索为空", "降级提示"],
        "canonical_selector_ids": ["prompt-citation", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v6-holdout-new-noanswer-01",
        "group": "no_answer",
        "query": "明代漕运仓储的平码制度如何核算损耗？",
        "required_points": ["明代漕运", "平码制度", "损耗"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v6-holdout-new-noanswer-02",
        "group": "no_answer",
        "query": "苔藓孢子囊在干湿交替时怎样释放孢子？",
        "required_points": ["苔藓孢子囊", "干湿交替", "孢子"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v6-holdout-new-noanswer-03",
        "group": "no_answer",
        "query": "婆罗多舞的手势序列如何标注一段节拍？",
        "required_points": ["婆罗多舞", "手势序列", "节拍"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v6-holdout-new-noanswer-04",
        "group": "no_answer",
        "query": "青铜器范铸时陶范的透气孔应怎样布置？",
        "required_points": ["青铜器范铸", "陶范", "透气孔"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v6-holdout-new-noanswer-05",
        "group": "no_answer",
        "query": "高山雪雀迁徙前的体脂积累通常受何种日照影响？",
        "required_points": ["高山雪雀", "体脂积累", "日照"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v6-holdout-new-noanswer-06",
        "group": "no_answer",
        "query": "提花织机的综线穿法怎样决定纹样的重复单元？",
        "required_points": ["提花织机", "综线", "纹样"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministically author retrieval-eval-v6 data and freeze "
            "metadata. Candidate development and holdout are never invoked."
        )
    )
    parser.add_argument("--check", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    counts = {
        group: sum(case.get("group") == group for case in NEW_V6_HOLDOUT_CASES)
        for group in GROUPS
    }
    if len(NEW_V6_HOLDOUT_CASES) != 30 or any(
        count != 6 for count in counts.values()
    ):
        raise SystemExit(
            "retrieval-eval-v6 authoring incomplete; refusing to generate "
            f"artifacts (total={len(NEW_V6_HOLDOUT_CASES)}, groups={counts})"
        )
    dataset, freeze = build_artifacts()
    dataset_bytes = _json_bytes(dataset)
    initial_freeze_bytes = _json_bytes(freeze)
    initial_freeze_sha256 = _sha256(initial_freeze_bytes)
    baseline_bound = freeze["keyword_baseline"]["status"] == "FROZEN"

    if args.check:
        if not baseline_bound:
            raise SystemExit("retrieval-eval-v6 baseline is not frozen")
        if V6_INITIAL_DATA_FREEZE_SHA256.startswith("__"):
            raise SystemExit("retrieval-eval-v6 initial freeze hash is not pinned")
        if initial_freeze_sha256 != V6_INITIAL_DATA_FREEZE_SHA256:
            raise SystemExit(
                "retrieval-eval-v6 initial data freeze drift: "
                f"expected {V6_INITIAL_DATA_FREEZE_SHA256}, "
                f"got {initial_freeze_sha256}"
            )
        failures: list[str] = []
        if not V6_DATASET_PATH.exists() or V6_DATASET_PATH.read_bytes() != dataset_bytes:
            failures.append(str(V6_DATASET_PATH))
        if not V6_FREEZE_PATH.exists():
            failures.append(str(V6_FREEZE_PATH))
        else:
            try:
                _validate_append_only_freeze(
                    initial_freeze=freeze,
                    current_freeze=_read_json(V6_FREEZE_PATH),
                    current_freeze_bytes=V6_FREEZE_PATH.read_bytes(),
                )
            except (TypeError, ValueError) as exc:
                failures.append(f"{V6_FREEZE_PATH} ({exc})")
        if failures:
            raise SystemExit(
                "retrieval-eval-v6 generated artifact drift: "
                + ", ".join(failures)
            )
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "dataset_sha256": _sha256(dataset_bytes),
                    "initial_data_freeze_sha256": initial_freeze_sha256,
                    "current_freeze_sha256": _sha256(V6_FREEZE_PATH.read_bytes()),
                    "baseline_sha256": freeze["keyword_baseline"]["sha256"],
                },
                sort_keys=True,
            )
        )
        return 0

    V6_DATASET_PATH.write_bytes(dataset_bytes)
    freeze_status = "WRITTEN_INITIAL_DATA_FREEZE"
    if V6_FREEZE_PATH.exists():
        current_freeze_bytes = V6_FREEZE_PATH.read_bytes()
        current_freeze = _read_json(V6_FREEZE_PATH)
        if current_freeze_bytes == initial_freeze_bytes:
            freeze_status = "UNCHANGED_INITIAL_DATA_FREEZE"
        elif _can_upgrade_pending_baseline(
            current_freeze=current_freeze,
            baseline_bound_freeze=freeze,
        ):
            V6_FREEZE_PATH.write_bytes(initial_freeze_bytes)
            freeze_status = "BOUND_FROZEN_KEYWORD_BASELINE"
        else:
            _validate_append_only_freeze(
                initial_freeze=freeze,
                current_freeze=current_freeze,
                current_freeze_bytes=current_freeze_bytes,
            )
            freeze_status = "PRESERVED_APPEND_ONLY_EVIDENCE"
    else:
        V6_FREEZE_PATH.write_bytes(initial_freeze_bytes)
    if (
        baseline_bound
        and not V6_INITIAL_DATA_FREEZE_SHA256.startswith("__")
        and initial_freeze_sha256 != V6_INITIAL_DATA_FREEZE_SHA256
    ):
        raise SystemExit(
            "retrieval-eval-v6 initial data freeze drift: "
            f"expected {V6_INITIAL_DATA_FREEZE_SHA256}, got {initial_freeze_sha256}"
        )
    print(
        json.dumps(
            {
                "status": "WRITTEN",
                "dataset_sha256": _sha256(dataset_bytes),
                "initial_data_freeze_sha256": initial_freeze_sha256,
                "current_freeze_sha256": _sha256(V6_FREEZE_PATH.read_bytes()),
                "freeze_status": freeze_status,
                "baseline_bound": baseline_bound,
            },
            sort_keys=True,
        )
    )
    return 0


def build_artifacts() -> tuple[dict[str, Any], dict[str, Any]]:
    datasets = {
        version: _read_json(DATA_DIR / f"retrieval-eval-v{version}.json")
        for version in range(1, 6)
    }
    v5_dataset = datasets[5]
    v5_freeze = _read_json(V5_FREEZE_PATH)
    v5_state = _read_json(V5_STATE_PATH)
    v5_report = _read_json(V5_HOLDOUT_REPORT_PATH)
    _validate_v5_source(v5_dataset, v5_freeze, v5_state, v5_report)
    hashes = {
        f"v{version}": _sha256(
            (DATA_DIR / f"retrieval-eval-v{version}.json").read_bytes()
        )
        for version in range(1, 6)
    }
    hashes["v5_freeze"] = _sha256(V5_FREEZE_PATH.read_bytes())
    hashes["v5_state"] = _sha256(V5_STATE_PATH.read_bytes())
    hashes["v5_holdout_report"] = _sha256(V5_HOLDOUT_REPORT_PATH.read_bytes())

    inherited = [
        _inherited_case(case, source_sha256=hashes["v5"])
        for case in v5_dataset["cases"]
    ]
    new_holdout = [_new_holdout_case(spec) for spec in NEW_V6_HOLDOUT_CASES]
    cases = [*inherited, *new_holdout]
    _assign_opaque_ids_and_order(cases)
    historical_datasets = [
        (f"retrieval-eval-v{version}", hashes[f"v{version}"], datasets[version])
        for version in range(1, 6)
    ]

    dataset = copy.deepcopy(v5_dataset)
    dataset.update(
        {
            "dataset_id": "retrieval-eval-v6",
            "dataset_version": "6",
            "description": (
                "Synthetic, test-scope retrieval-eval-v6. Development "
                "inherits every v5 development and consumed failed holdout "
                "case without query or truth changes. The newly authored "
                "30-case programmatic holdout is single-use, not "
                "cryptographically sealed or independently blind."
            ),
            "cases": cases,
            "version_history": {
                "source_dataset_id": "retrieval-eval-v5",
                "source_dataset_sha256": hashes["v5"],
                "source_freeze_sha256": hashes["v5_freeze"],
                "source_state_sha256": hashes["v5_state"],
                "source_holdout_report_path": "evidence/retrieval-eval-v5-holdout-once.json",
                "source_holdout_report_sha256": hashes["v5_holdout_report"],
                "source_holdout_report_canonical_json_sha256": V5_HOLDOUT_REPORT_CANONICAL_SHA256,
                "source_case_count": 180,
                "source_development_case_count": 150,
                "source_holdout_case_count": 30,
                "source_evaluation_version_status": "HOLDOUT_FAIL",
                "source_holdout_disposition": "FAIL",
                "source_holdout_consumed": True,
                "source_holdout_failed_gates": [
                    "cross_chapter_recall_at_3_delta",
                    "exact_term_mrr_at_5_non_regression",
                    "exact_term_citation_accuracy_non_regression",
                    "no_answer_strict_abstention",
                ],
                "source_holdout_no_answer_strict_abstention": "5/6",
                "source_holdout_answerable_not_false_insufficient": "24/24",
                "inherited_source_development_case_count": 150,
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
                template_terms=v5_dataset["version_query_audit"]["template"]["terms"],
            ),
            "opaque_case_identity_policy": {
                "contract_version": "knowledge.retrieval-eval-case-identity.v1",
                "id_format": "v6-case-<first 16 lowercase hex chars of SHA-256>",
                "id_namespace": V6_ID_NAMESPACE,
                "order_namespace": V6_ORDER_NAMESPACE,
                "candidate_visible_fields": ["case_id", "query", "query_tags"],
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
    return dataset, _build_freeze(
        v5_freeze=v5_freeze,
        dataset_bytes=dataset_bytes,
        hashes=hashes,
        baseline_sha256=baseline_sha256,
    )


def _validate_v5_source(
    dataset: Mapping[str, Any],
    freeze: Mapping[str, Any],
    state: Mapping[str, Any],
    report: Mapping[str, Any],
) -> None:
    disposition = freeze.get("version_disposition")
    holdout = freeze.get("holdout_result")
    failed_gates = [
        gate.get("name") for gate in report.get("gates", []) if not gate.get("passed")
    ]
    if (
        dataset.get("dataset_id") != "retrieval-eval-v5"
        or dataset.get("dataset_version") != "5"
        or len(dataset.get("cases", [])) != 180
        or _sha256(V5_DATASET_PATH.read_bytes()) != V5_DATASET_SHA256
        or _sha256(V5_FREEZE_PATH.read_bytes()) != V5_FINAL_FREEZE_SHA256
        or _sha256(V5_STATE_PATH.read_bytes()) != V5_FINAL_STATE_SHA256
        or _sha256(V5_HOLDOUT_REPORT_PATH.read_bytes()) != V5_HOLDOUT_REPORT_SHA256
        or not isinstance(disposition, Mapping)
        or disposition.get("status") != "HOLDOUT_FAIL"
        or not isinstance(holdout, Mapping)
        or holdout.get("status") != "FAIL"
        or holdout.get("consumed") is not True
        or holdout.get("reservation_id") != V5_HOLDOUT_RESERVATION_ID
        or holdout.get("report_sha256") != V5_HOLDOUT_REPORT_SHA256
        or holdout.get("state_sha256") != V5_FINAL_STATE_SHA256
        or holdout.get("failed_gates") != [
            "cross_chapter_recall_at_3_delta",
            "exact_term_mrr_at_5_non_regression",
            "exact_term_citation_accuracy_non_regression",
            "no_answer_strict_abstention",
        ]
        or state.get("holdout_status") != "FAIL"
        or state.get("holdout_reservation") != V5_HOLDOUT_RESERVATION_ID
        or report.get("status") != "FAIL"
        or report.get("split") != "holdout"
        or _canonical_sha256(report) != V5_HOLDOUT_REPORT_CANONICAL_SHA256
        or failed_gates != list(holdout.get("failed_gates", []))
    ):
        raise ValueError("v6 requires immutable consumed v5 HOLDOUT_FAIL evidence")


def _inherited_case(
    source_case: Mapping[str, Any], *, source_sha256: str
) -> dict[str, Any]:
    result = copy.deepcopy(dict(source_case))
    result["split"] = "development"
    result["lineage"] = {
        "source_dataset_id": "retrieval-eval-v5",
        "source_dataset_sha256": source_sha256,
        "source_split": source_case["split"],
        "source_case_id": source_case["case_id"],
        "query_and_truth_transformation": "none",
        "evaluator_case_key": f"v6-inherited-{source_case['case_id']}",
    }
    return result


def _new_holdout_case(spec: Mapping[str, Any]) -> dict[str, Any]:
    selectors = list(spec["canonical_selector_ids"])
    grades = list(spec["relevance_grades"])
    if len(selectors) != len(grades):
        raise ValueError(f"selector/grade mismatch for {spec.get('logical_key')}")
    group = str(spec["group"])
    return {
        "case_id": "",
        "split": "holdout",
        "group": group,
        "query": str(spec["query"]),
        "query_tags": [],
        "required_points": list(spec["required_points"]),
        "canonical_selector_ids": selectors,
        "relevance_judgments": [
            {"canonical_selector_id": selector, "relevance_grade": grade}
            for selector, grade in zip(selectors, grades, strict=True)
        ],
        "expected_knowledge_insufficient": group == "no_answer",
        "source_authorization_id": "eduagent-rag-demo-derived",
        "data_scope": "test",
        "synthetic": True,
        "lineage": {
            "derivation": (
                "new synthetic v6 holdout authored from the canonical five-chunk snapshot"
                if group != "no_answer"
                else "new synthetic v6 holdout authored as a clearly unsupported-domain control"
            ),
            "prior_dataset_case_id": None,
            "prior_query_reuse": False,
            "evaluator_case_key": str(spec["logical_key"]),
        },
    }


def _assign_opaque_ids_and_order(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        logical_key = case["lineage"]["evaluator_case_key"]
        digest = _sha256(f"{V6_ID_NAMESPACE}\0{logical_key}")
        case["case_id"] = f"v6-case-{digest[:16]}"
    cases.sort(
        key=lambda case: _sha256(
            f"{V6_ORDER_NAMESPACE}\0{case['lineage']['evaluator_case_key']}"
        )
    )


def _build_query_audit(
    *,
    new_cases: Sequence[Mapping[str, Any]],
    historical_datasets: Sequence[tuple[str, str, Mapping[str, Any]]],
    template_terms: Sequence[str],
) -> dict[str, Any]:
    historical_cases = [
        case for _, _, dataset in historical_datasets for case in dataset["cases"]
    ]
    if len(historical_cases) != 600:
        raise ValueError("v6 recursive history must contain exactly 600 records")
    template_normalizer = v5._template_normalizer(template_terms)
    historical_normalized = {
        _sha256(v5._normalize_query(str(case["query"])))
        for case in historical_cases
    }
    historical_templates = {
        _sha256(template_normalizer(str(case["query"])))
        for case in historical_cases
    }
    evidence: list[dict[str, Any]] = []
    normalized_hashes: list[str] = []
    template_hashes: list[str] = []
    historical_pairs: list[tuple[float, str, str]] = []
    internal_pairs: list[tuple[float, str, str]] = []
    for index, case in enumerate(new_cases):
        query = str(case["query"])
        normalized_sha256 = _sha256(v5._normalize_query(query))
        template_sha256 = _sha256(template_normalizer(query))
        normalized_hashes.append(normalized_sha256)
        template_hashes.append(template_sha256)
        per_historical = [
            (v5._trigram_jaccard(query, str(item["query"])), str(item["case_id"]))
            for item in historical_cases
        ]
        maximum_similarity = max(item[0] for item in per_historical)
        maximum_case_id = next(
            case_id for similarity, case_id in per_historical if similarity == maximum_similarity
        )
        evidence.append(
            {
                "case_id": case["case_id"],
                "split": case["split"],
                "normalized_query_sha256": normalized_sha256,
                "template_sha256": template_sha256,
                "maximum_historical_trigram_jaccard": round(maximum_similarity, 6),
                "maximum_historical_case_id": maximum_case_id,
            }
        )
        historical_pairs.extend(
            (similarity, case["case_id"], case_id)
            for similarity, case_id in per_historical
        )
        internal_pairs.extend(
            (v5._trigram_jaccard(query, str(prior["query"])), case["case_id"], str(prior["case_id"]))
            for prior in new_cases[:index]
        )
    if len(normalized_hashes) != len(set(normalized_hashes)) or historical_normalized.intersection(normalized_hashes):
        raise ValueError("v6 normalized query collision")
    if len(template_hashes) != len(set(template_hashes)) or historical_templates.intersection(template_hashes):
        raise ValueError("v6 query template collision")
    historical_maximum = max(historical_pairs)
    internal_maximum = max(internal_pairs)
    if historical_maximum[0] >= 0.55 or internal_maximum[0] >= 0.55:
        raise ValueError(
            "v6 near duplicate rejected: "
            f"historical={historical_maximum}, internal={internal_maximum}"
        )
    terms = list(template_terms)
    return {
        "contract_version": "knowledge.retrieval-eval-query-audit.v1",
        "historical_dataset_id": "retrieval-eval-v5",
        "historical_dataset_sha256": historical_datasets[-1][1],
        "historical_dataset_ids": [item[0] for item in historical_datasets],
        "historical_dataset_sha256_by_id": {
            dataset_id: dataset_sha256
            for dataset_id, dataset_sha256, _ in historical_datasets
        },
        "historical_case_count": len(historical_cases),
        "new_development_case_count": 0,
        "new_holdout_case_count": 30,
        "normalized_query": {
            "normalization": "NFKC, lowercase, remove whitespace and Unicode punctuation/symbol/separator characters",
            "digest": "sha256",
            "historical_collision_count": 0,
            "internal_collision_count": 0,
        },
        "template": {
            "normalization": "normalized query with frozen domain terms, ASCII tokens and numbers replaced by placeholders",
            "digest": "sha256",
            "terms": terms,
            "term_dictionary_sha256": _sha256(
                json.dumps(terms, ensure_ascii=False, separators=(",", ":"))
            ),
            "historical_collision_count": 0,
            "internal_collision_count": 0,
        },
        "near_duplicate": {
            "algorithm": "character-trigram Jaccard after normalized-query normalization",
            "reject_at_or_above": 0.55,
            "maximum_historical_similarity": round(historical_maximum[0], 6),
            "maximum_historical_pair": list(historical_maximum[1:]),
            "maximum_internal_similarity": round(internal_maximum[0], 6),
            "maximum_internal_pair": list(internal_maximum[1:]),
            "status": "PASS",
        },
        "cases": evidence,
    }


def _build_freeze(
    *,
    v5_freeze: Mapping[str, Any],
    dataset_bytes: bytes,
    hashes: Mapping[str, str],
    baseline_sha256: str,
) -> dict[str, Any]:
    freeze = copy.deepcopy(dict(v5_freeze))
    freeze.pop(V6_INITIAL_FREEZE_ANCHOR_FIELD, None)
    candidate_parameters = copy.deepcopy(dict(v5_freeze["candidate_parameters"]))
    candidate_parameters["candidate_binding"] = {
        **candidate_parameters["candidate_binding"],
        "status": "PENDING_FIRST_AUTHORITATIVE_V6_DEVELOPMENT",
    }
    candidate_parameters["config_reference_status"] = "PRE_V6_CANDIDATE_FREEZE_REFERENCE_ONLY"
    freeze.update(
        {
            "dataset_id": "retrieval-eval-v6",
            "dataset_version": "6",
            "dataset_path": "retrieval-eval-v6.json",
            "dataset_bytes": len(dataset_bytes),
            "dataset_sha256": _sha256(dataset_bytes),
            "scope": {
                **freeze["scope"],
                "query_case_count": 210,
                "cumulative_public_development_case_count": 180,
                "newly_authored_development_case_count": 0,
                "new_programmatic_holdout_case_count": 30,
            },
            "partition_policy": {
                **freeze["partition_policy"],
                "development_case_count": 180,
                "holdout_case_count": 30,
                "groups_by_split": {
                    "development": {group: 36 for group in GROUPS},
                    "holdout": {group: 6 for group in GROUPS},
                },
                "development_lineage": {
                    "v5_public_development_case_count": 150,
                    "v5_consumed_failed_holdout_case_count": 30,
                    "new_v6_development_case_count": 0,
                    "query_or_truth_transformations": 0,
                },
                "development_use": "cumulative authoritative candidate calibration; inherits all 180 v5 development and consumed failed holdout queries and truth records",
                "holdout_use": "single candidate execution only after v6 development PASS, candidate freeze and full pre-holdout regression",
                "holdout_novelty_policy": "all 30 newly authored v6 holdout queries have zero normalized-query hash collisions, zero frozen-template collisions and character-trigram Jaccard below 0.55 against all 600 v1/v2/v3/v4/v5 historical records and one another",
                "post_holdout_change_policy": "preserve the consumed v6 report and create retrieval-eval-v7; never rerun v6 holdout",
                "case_identity_policy": {
                    "contract_version": "knowledge.retrieval-eval-case-identity.v1",
                    "id_format": "v6-case-<first 16 lowercase hex chars of SHA-256>",
                    "id_namespace": V6_ID_NAMESPACE,
                    "order_namespace": V6_ORDER_NAMESPACE,
                    "label_dimensions_in_candidate_visible_id": [],
                },
            },
            "candidate_parameters": candidate_parameters,
            "prior_version_history": {
                **freeze.get("prior_version_history", {}),
                "retrieval_eval_v5": {
                    "dataset_sha256": hashes["v5"],
                    "freeze_sha256": hashes["v5_freeze"],
                    "development_case_count": 150,
                    "consumed_holdout_case_count": 30,
                    "evaluation_version_status": "HOLDOUT_FAIL",
                    "holdout_status": "FAIL",
                    "holdout_consumed": True,
                    "holdout_report_path": "evidence/retrieval-eval-v5-holdout-once.json",
                    "holdout_report_sha256": hashes["v5_holdout_report"],
                    "holdout_report_canonical_json_sha256": V5_HOLDOUT_REPORT_CANONICAL_SHA256,
                    "final_state_path": "retrieval-eval-v5.state.json",
                    "final_state_sha256": hashes["v5_state"],
                    "candidate_signature": v5_freeze["holdout_result"]["candidate_signature_at_execution"],
                    "evaluation_definition_sha256": v5_freeze["holdout_result"]["evaluation_definition_sha256"],
                    "holdout_reservation_id": v5_freeze["holdout_result"]["reservation_id"],
                    "failed_gates": list(v5_freeze["holdout_result"]["failed_gates"]),
                    "no_answer_strict_abstention": "5/6",
                    "answerable_not_false_insufficient": "24/24",
                    "index_build_seconds": 23.858,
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
                "path": "retrieval-eval-v6-keyword-baseline.json",
                "sha256": baseline_sha256,
                "status": "FROZEN" if baseline_sha256 != "0" * 64 else "PENDING_BASELINE_RUN",
            },
        }
    )
    return freeze


def _baseline_sha256_if_current(dataset_bytes: bytes) -> str:
    if not V6_BASELINE_PATH.exists():
        return "0" * 64
    baseline_bytes = V6_BASELINE_PATH.read_bytes()
    try:
        baseline = json.loads(baseline_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("existing v6 baseline is invalid JSON") from exc
    if (
        baseline.get("dataset_id") != "retrieval-eval-v6"
        or baseline.get("dataset_version") != "6"
        or baseline.get("dataset_sha256") != _sha256(dataset_bytes)
        or baseline.get("strategy") != "knowledge.keyword-baseline.v1"
    ):
        raise ValueError("existing v6 baseline does not bind this dataset")
    return _sha256(baseline_bytes)


def _can_upgrade_pending_baseline(
    *, current_freeze: Mapping[str, Any], baseline_bound_freeze: Mapping[str, Any]
) -> bool:
    current_baseline = current_freeze.get("keyword_baseline")
    bound_baseline = baseline_bound_freeze.get("keyword_baseline")
    if (
        not isinstance(current_baseline, Mapping)
        or not isinstance(bound_baseline, Mapping)
        or current_baseline.get("status") != "PENDING_BASELINE_RUN"
        or current_baseline.get("sha256") != "0" * 64
        or bound_baseline.get("status") != "FROZEN"
        or current_freeze.get("development_result", {}).get("status") != "NOT_RUN"
        or current_freeze.get("holdout_result", {}).get("status") != "NOT_RUN"
    ):
        return False
    promoted = copy.deepcopy(dict(current_freeze))
    promoted["keyword_baseline"] = copy.deepcopy(dict(bound_baseline))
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
    if set(current_freeze) != expected_keys | {V6_INITIAL_FREEZE_ANCHOR_FIELD}:
        raise ValueError("freeze top-level fields changed outside append-only evidence")
    if current_freeze.get(V6_INITIAL_FREEZE_ANCHOR_FIELD) != V6_INITIAL_DATA_FREEZE_SHA256:
        raise ValueError("initial data freeze SHA-256 anchor mismatch")
    drifted = [
        key
        for key, expected in initial_freeze.items()
        if key not in V6_APPEND_ONLY_EVIDENCE_FIELDS
        and current_freeze.get(key) != expected
    ]
    if drifted:
        raise ValueError("pre-evaluation freeze fields changed: " + ", ".join(sorted(drifted)))


def _sha256(value: str | bytes) -> str:
    return v5._sha256(value)


def _canonical_sha256(value: Mapping[str, Any]) -> str:
    return v5._canonical_sha256(value)


def _read_json(path: Path) -> dict[str, Any]:
    return v5._read_json(path)


def _json_bytes(value: Mapping[str, Any]) -> bytes:
    return v5._json_bytes(value)


if __name__ == "__main__":
    raise SystemExit(main())
