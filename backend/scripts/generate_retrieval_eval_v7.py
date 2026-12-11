from __future__ import annotations

"""Author and verify the v7 retrieval-evaluation data protocol.

This script intentionally creates data only.  It does not run a candidate,
reserve a holdout, or change v6 evidence.  v7 inherits the 180 public v6
development records only; the unconsumed v6 holdout remains excluded.
"""

import argparse
import copy
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

try:
    from scripts import generate_retrieval_eval_v5 as v5
except ModuleNotFoundError:  # Direct ``python scripts/...`` invocation.
    import generate_retrieval_eval_v5 as v5


BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "app" / "data" / "retrieval_eval"
V6_DATASET_PATH = DATA_DIR / "retrieval-eval-v6.json"
V6_FREEZE_PATH = DATA_DIR / "retrieval-eval-v6.freeze.json"
V7_DATASET_PATH = DATA_DIR / "retrieval-eval-v7.json"
V7_FREEZE_PATH = DATA_DIR / "retrieval-eval-v7.freeze.json"
V7_BASELINE_PATH = DATA_DIR / "retrieval-eval-v7-keyword-baseline.json"

# SHA-256 of the initial data/protocol freeze after the frozen v7 keyword
# baseline was bound. ``--check`` verifies this immutable starting point.
V7_INITIAL_DATA_FREEZE_SHA256 = (
    "d2f85a7994b1ca0d42f1a3eff8e7794ab1c44a92b45942e424719857a09a4ac1"
)
V7_INITIAL_FREEZE_ANCHOR_FIELD = "initial_data_freeze_sha256"
V7_APPEND_ONLY_EVIDENCE_FIELDS = frozenset(
    {
        "development_attempts",
        "development_result",
        "holdout_result",
        "version_disposition",
    }
)
V7_ID_NAMESPACE = "retrieval-eval-v7-opaque-case-id-v1"
V7_ORDER_NAMESPACE = "retrieval-eval-v7-case-order-v1"
GROUPS = (
    "exact_term",
    "code_symbol",
    "semantic_paraphrase",
    "cross_chapter",
    "no_answer",
)


# Synthetic/test-only.  Candidate adapters receive only case_id/query/
# query_tags; evaluator-only selectors, relevance and expected outcomes never
# form part of the candidate input contract.
NEW_V7_HOLDOUT_CASES: tuple[dict[str, Any], ...] = (
    {
        "logical_key": "v7-holdout-exact-01",
        "group": "exact_term",
        "query": "在 RAG 工作流中，为什么回答前要先从资料库找证据片段，再把它们放进上下文？",
        "required_points": ["检索增强生成", "检索相关片段", "上下文"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-exact-02",
        "group": "exact_term",
        "query": "Markdown 被分成可引用的小段时，怎样用路径、序号、标题和摘要说明每段的来历？",
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-exact-03",
        "group": "exact_term",
        "query": "没有接入向量库的原型怎样保留关键词命中、Top-K、知识标签与缺失点这组审计信息？",
        "required_points": ["关键词检索", "Top-K", "知识标签", "缺失点"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-exact-04",
        "group": "exact_term",
        "query": "设计课程 Prompt 时，应依据哪两项教学约束挑选允许作为上下文的检索片段？",
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-exact-05",
        "group": "exact_term",
        "query": "RAG 问答 FastAPI 接口把提问处理成响应时，用户问题、知识检索、上下文和回答的顺序是什么？",
        "required_points": ["用户问题", "知识检索", "上下文", "回答"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-exact-06",
        "group": "exact_term",
        "query": "资料不能支持回答时，knowledge_insufficient 和引用来源分别必须遵守什么限制？",
        "required_points": ["knowledge_insufficient", "伪造引用"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-code-01",
        "group": "code_symbol",
        "query": "让课件、练习和审核材料都能定位同一证据时，chunk_id 起到什么作用？",
        "required_points": ["chunk id", "课件", "测评题", "审核报告"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-code-02",
        "group": "code_symbol",
        "query": "source_path、sequence_no、heading、summary 四个元数据键如何共同描述一个 chunk？",
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-code-03",
        "group": "code_symbol",
        "query": "审计 Top-K 时，chunks、knowledge_tags 和 missing_points 各自记录哪一类结果？",
        "required_points": ["Top-K", "召回片段", "知识标签", "缺失点"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-code-04",
        "group": "code_symbol",
        "query": "API 结果中的 knowledge_insufficient=true 时，citations 字段为何不能被当作已验证证据？",
        "required_points": ["knowledge_insufficient", "伪造引用"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-code-05",
        "group": "code_symbol",
        "query": "Embedding 和向量库配合后，用哪种相似度检索把问题映射到资料片段？",
        "required_points": ["Embedding", "向量库", "相似度检索"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-code-06",
        "group": "code_symbol",
        "query": "learning_goal 与 chapter_knowledge_point 组成的 Prompt 白名单会过滤掉什么内容？",
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-semantic-01",
        "group": "semantic_paraphrase",
        "query": "若要让教学文本既有可核查依据又降低编造风险，检索和来源记录应该怎样配合？",
        "required_points": ["检索相关片段", "具体来源", "幻觉风险"],
        "canonical_selector_ids": ["rag-boundary"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-semantic-02",
        "group": "semantic_paraphrase",
        "query": "不打开原 Markdown 内容，后来者如何从元数据追溯一条切片的文件位置和概要？",
        "required_points": ["文件路径", "片段序号", "标题", "摘要"],
        "canonical_selector_ids": ["markdown-chunking"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-semantic-03",
        "group": "semantic_paraphrase",
        "query": "轻量知识库没有语义索引时，质量检查怎样看见召回内容、标签和尚未覆盖的主题？",
        "required_points": ["关键词检索", "召回片段", "知识标签", "缺失点"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-semantic-04",
        "group": "semantic_paraphrase",
        "query": "某段材料虽然相关，却与当前教学安排无关时，为什么不能直接写进模型输入？",
        "required_points": ["学习目标", "章节知识点", "检索片段"],
        "canonical_selector_ids": ["prompt-citation"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-semantic-05",
        "group": "semantic_paraphrase",
        "query": "调用者要判断问答结果可信，响应应展示哪些依据；检索没有结果又该给出什么提醒？",
        "required_points": ["引用片段", "回答依据", "检索为空", "降级提示"],
        "canonical_selector_ids": ["fastapi-acceptance"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-semantic-06",
        "group": "semantic_paraphrase",
        "query": "同一主题换一种说法仍要查到资料，为什么系统会把问题和段落编码成向量？",
        "required_points": ["Embedding", "向量库", "相似度检索"],
        "canonical_selector_ids": ["embedding-vector"],
        "relevance_grades": [3],
    },
    {
        "logical_key": "v7-holdout-cross-01",
        "group": "cross_chapter",
        "query": "把 Markdown 按标题拆片后，引用进课程前怎样同时利用片段序号与学习目标做筛选？",
        "required_points": ["二级或三级标题", "片段序号", "课程内容", "学习目标", "章节知识点"],
        "canonical_selector_ids": ["markdown-chunking", "prompt-citation"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v7-holdout-cross-02",
        "group": "cross_chapter",
        "query": "RAG 在模型作答前取出上下文，接口响应又怎样同时呈现来源和作答依据？",
        "required_points": ["检索相关片段", "上下文", "具体来源", "回答依据"],
        "canonical_selector_ids": ["rag-boundary", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v7-holdout-cross-03",
        "group": "cross_chapter",
        "query": "内部 Top-K 缺失诊断与用户接口的空结果提示，如何共同表达知识库没有证据？",
        "required_points": ["Top-K", "知识标签", "缺失点", "检索为空", "降级提示"],
        "canonical_selector_ids": ["embedding-vector", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v7-holdout-cross-04",
        "group": "cross_chapter",
        "query": "为避免课程文本越过资料边界，证据检索与按学习目标过滤 Prompt 分别承担什么约束？",
        "required_points": ["幻觉风险", "检索相关片段", "学习目标", "章节知识点"],
        "canonical_selector_ids": ["rag-boundary", "prompt-citation"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v7-holdout-cross-05",
        "group": "cross_chapter",
        "query": "切片的路径和标题解决来源定位，Top-K、标签、缺失点又怎样补足检索诊断？",
        "required_points": ["文件路径", "片段序号", "标题", "Top-K", "知识标签", "缺失点"],
        "canonical_selector_ids": ["markdown-chunking", "embedding-vector"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v7-holdout-cross-06",
        "group": "cross_chapter",
        "query": "审核发现课程关键点缺少材料时如何记录，而问答 API 在无命中时又如何向用户降级？",
        "required_points": ["关键知识点", "审核报告", "缺失点", "检索为空", "降级提示"],
        "canonical_selector_ids": ["prompt-citation", "fastapi-acceptance"],
        "relevance_grades": [3, 3],
    },
    {
        "logical_key": "v7-holdout-noanswer-01",
        "group": "no_answer",
        "query": "火星风化层的高氯酸盐会怎样影响载人基地的土壤处理？",
        "required_points": ["火星风化层", "高氯酸盐", "土壤处理"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v7-holdout-noanswer-02",
        "group": "no_answer",
        "query": "青花瓷釉料的钴料发色为何会随窑温出现灰蓝变化？",
        "required_points": ["青花瓷", "钴料", "窑温"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v7-holdout-noanswer-03",
        "group": "no_answer",
        "query": "珊瑚虫在夜间释放配子时怎样同步海水中的月相节律？",
        "required_points": ["珊瑚虫", "配子", "月相节律"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v7-holdout-noanswer-04",
        "group": "no_answer",
        "query": "古代驿站如何按马匹草料消耗结算跨州传递的费用？",
        "required_points": ["古代驿站", "马匹草料", "跨州传递"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v7-holdout-noanswer-05",
        "group": "no_answer",
        "query": "深海热泉附近的管虫怎样获得共生细菌提供的能量？",
        "required_points": ["深海热泉", "管虫", "共生细菌"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
    {
        "logical_key": "v7-holdout-noanswer-06",
        "group": "no_answer",
        "query": "木版水印在多色套印中怎样控制每一版的对位误差？",
        "required_points": ["木版水印", "多色套印", "对位误差"],
        "canonical_selector_ids": [],
        "relevance_grades": [],
    },
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministically author retrieval-eval-v7 data and freeze "
            "metadata. Candidate development and holdout are never invoked."
        )
    )
    parser.add_argument("--check", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    counts = Counter(str(case["group"]) for case in NEW_V7_HOLDOUT_CASES)
    if len(NEW_V7_HOLDOUT_CASES) != 30 or any(
        counts[group] != 6 for group in GROUPS
    ):
        raise SystemExit(
            "retrieval-eval-v7 authoring incomplete; refusing to generate "
            f"artifacts (total={len(NEW_V7_HOLDOUT_CASES)}, groups={dict(counts)})"
        )

    dataset, freeze = build_artifacts()
    dataset_bytes = _json_bytes(dataset)
    initial_freeze_bytes = _json_bytes(freeze)
    initial_freeze_sha256 = _sha256(initial_freeze_bytes)
    baseline_bound = freeze["keyword_baseline"]["status"] == "FROZEN"

    if args.check:
        if not baseline_bound:
            raise SystemExit("retrieval-eval-v7 baseline is not frozen")
        if V7_INITIAL_DATA_FREEZE_SHA256.startswith("__"):
            raise SystemExit("retrieval-eval-v7 initial freeze hash is not pinned")
        if initial_freeze_sha256 != V7_INITIAL_DATA_FREEZE_SHA256:
            raise SystemExit(
                "retrieval-eval-v7 initial data freeze drift: "
                f"expected {V7_INITIAL_DATA_FREEZE_SHA256}, "
                f"got {initial_freeze_sha256}"
            )
        failures: list[str] = []
        if not V7_DATASET_PATH.exists() or V7_DATASET_PATH.read_bytes() != dataset_bytes:
            failures.append(str(V7_DATASET_PATH))
        if not V7_FREEZE_PATH.exists():
            failures.append(str(V7_FREEZE_PATH))
        else:
            try:
                _validate_append_only_freeze(
                    initial_freeze=freeze,
                    current_freeze=_read_json(V7_FREEZE_PATH),
                    current_freeze_bytes=V7_FREEZE_PATH.read_bytes(),
                )
            except (TypeError, ValueError) as exc:
                failures.append(f"{V7_FREEZE_PATH} ({exc})")
        if failures:
            raise SystemExit(
                "retrieval-eval-v7 generated artifact drift: " + ", ".join(failures)
            )
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "dataset_sha256": _sha256(dataset_bytes),
                    "initial_data_freeze_sha256": initial_freeze_sha256,
                    "current_freeze_sha256": _sha256(V7_FREEZE_PATH.read_bytes()),
                    "baseline_sha256": freeze["keyword_baseline"]["sha256"],
                },
                sort_keys=True,
            )
        )
        return 0

    V7_DATASET_PATH.write_bytes(dataset_bytes)
    freeze_status = "WRITTEN_INITIAL_DATA_FREEZE"
    if V7_FREEZE_PATH.exists():
        current_freeze_bytes = V7_FREEZE_PATH.read_bytes()
        current_freeze = _read_json(V7_FREEZE_PATH)
        if current_freeze_bytes == initial_freeze_bytes:
            freeze_status = "UNCHANGED_INITIAL_DATA_FREEZE"
        elif _can_upgrade_pending_baseline(
            current_freeze=current_freeze,
            baseline_bound_freeze=freeze,
        ):
            V7_FREEZE_PATH.write_bytes(initial_freeze_bytes)
            freeze_status = "BOUND_FROZEN_KEYWORD_BASELINE"
        elif _can_replace_unbound_initial_freeze(current_freeze=current_freeze):
            # Before a keyword baseline is bound, no candidate may have run
            # and the data draft can be deterministically regenerated after
            # fixing an authoring-only invariant such as audit order.
            V7_FREEZE_PATH.write_bytes(initial_freeze_bytes)
            freeze_status = "REPLACED_UNBOUND_INITIAL_DATA_FREEZE"
        else:
            _validate_append_only_freeze(
                initial_freeze=freeze,
                current_freeze=current_freeze,
                current_freeze_bytes=current_freeze_bytes,
            )
            freeze_status = "PRESERVED_APPEND_ONLY_EVIDENCE"
    else:
        V7_FREEZE_PATH.write_bytes(initial_freeze_bytes)

    print(
        json.dumps(
            {
                "status": "WRITTEN",
                "dataset_sha256": _sha256(dataset_bytes),
                "initial_data_freeze_sha256": initial_freeze_sha256,
                "current_freeze_sha256": _sha256(V7_FREEZE_PATH.read_bytes()),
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
        for version in range(1, 7)
    }
    v6_dataset = datasets[6]
    v6_freeze = _read_json(V6_FREEZE_PATH)
    _validate_v6_source(v6_dataset, v6_freeze)
    hashes = {
        f"v{version}": _sha256(
            (DATA_DIR / f"retrieval-eval-v{version}.json").read_bytes()
        )
        for version in range(1, 7)
    }
    hashes["v6_freeze"] = _sha256(V6_FREEZE_PATH.read_bytes())

    public_development = [
        case for case in v6_dataset["cases"] if case["split"] == "development"
    ]
    inherited = [
        _inherited_public_development_case(case, source_sha256=hashes["v6"])
        for case in public_development
    ]
    new_holdout = [_new_holdout_case(spec) for spec in NEW_V7_HOLDOUT_CASES]
    cases = [*inherited, *new_holdout]
    _assign_opaque_ids_and_order(cases)
    emitted_new_holdout = [
        case
        for case in cases
        if case["lineage"].get("source_dataset_id") is None
    ]
    historical_datasets = [
        (f"retrieval-eval-v{version}", hashes[f"v{version}"], datasets[version])
        for version in range(1, 7)
    ]

    dataset = copy.deepcopy(v6_dataset)
    dataset.update(
        {
            "dataset_id": "retrieval-eval-v7",
            "dataset_version": "7",
            "description": (
                "Synthetic, test-scope retrieval-eval-v7. Development inherits "
                "only the 180 public v6 development records without query or truth "
                "changes. The unconsumed v6 holdout remains excluded. The newly "
                "authored 30-case v7 holdout is single-use, not cryptographically "
                "sealed or independently blind."
            ),
            "cases": cases,
            "version_history": {
                "source_dataset_id": "retrieval-eval-v6",
                "source_dataset_sha256": hashes["v6"],
                "source_freeze_sha256": hashes["v6_freeze"],
                "source_initial_data_freeze_sha256": v6_freeze[
                    V7_INITIAL_FREEZE_ANCHOR_FIELD
                ],
                "source_case_count": 210,
                "source_public_development_case_count": 180,
                "source_unconsumed_holdout_case_count": 30,
                "source_holdout_disposition": "NOT_RUN",
                "source_holdout_consumed": False,
                "source_programmatic_development_status": "PASS",
                "source_strict_development_answerable_not_false_insufficient": "143/144",
                "source_required_development_answerable_not_false_insufficient": "144/144",
                "inherited_source_development_case_count": 180,
                "inherited_source_holdout_case_count": 0,
                "new_development_case_count": 0,
                "new_holdout_case_count": 30,
            },
            "version_query_audit": _build_query_audit(
                # Audit evidence must follow the emitted case order.  The
                # loader binds each evidence record to the sorted dataset
                # holdout sequence rather than to authoring-list order.
                new_cases=emitted_new_holdout,
                historical_datasets=historical_datasets,
                template_terms=v6_dataset["version_query_audit"]["template"]["terms"],
            ),
            "opaque_case_identity_policy": {
                "contract_version": "knowledge.retrieval-eval-case-identity.v1",
                "id_format": "v7-case-<first 16 lowercase hex chars of SHA-256>",
                "id_namespace": V7_ID_NAMESPACE,
                "order_namespace": V7_ORDER_NAMESPACE,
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
        v6_freeze=v6_freeze,
        dataset_bytes=dataset_bytes,
        hashes=hashes,
        baseline_sha256=baseline_sha256,
    )


def _validate_v6_source(
    dataset: Mapping[str, Any], freeze: Mapping[str, Any]
) -> None:
    cases = dataset.get("cases")
    holdout = freeze.get("holdout_result")
    development = freeze.get("development_result")
    if (
        dataset.get("dataset_id") != "retrieval-eval-v6"
        or dataset.get("dataset_version") != "6"
        or not isinstance(cases, list)
        or len(cases) != 210
        or sum(case.get("split") == "development" for case in cases) != 180
        or sum(case.get("split") == "holdout" for case in cases) != 30
        or not isinstance(holdout, Mapping)
        or holdout.get("status") != "NOT_RUN"
        or holdout.get("consumed") is not False
        or not isinstance(development, Mapping)
        or development.get("status") != "PASS"
        or development.get("answerable_not_false_insufficient") != "143/144"
        or freeze.get(V7_INITIAL_FREEZE_ANCHOR_FIELD) in {None, ""}
    ):
        raise ValueError(
            "v7 requires v6's public development PASS evidence with its "
            "unconsumed holdout still excluded"
        )


def _inherited_public_development_case(
    source_case: Mapping[str, Any], *, source_sha256: str
) -> dict[str, Any]:
    result = copy.deepcopy(dict(source_case))
    result["split"] = "development"
    result["lineage"] = {
        "source_dataset_id": "retrieval-eval-v6",
        "source_dataset_sha256": source_sha256,
        "source_split": "development",
        "source_case_id": source_case["case_id"],
        "query_and_truth_transformation": "none",
        "evaluator_case_key": f"v7-inherited-{source_case['case_id']}",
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
                "new synthetic v7 holdout authored from the canonical five-chunk snapshot"
                if group != "no_answer"
                else "new synthetic v7 holdout authored as a clearly unsupported-domain control"
            ),
            "prior_dataset_case_id": None,
            "prior_query_reuse": False,
            "evaluator_case_key": str(spec["logical_key"]),
        },
    }


def _assign_opaque_ids_and_order(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        logical_key = case["lineage"]["evaluator_case_key"]
        digest = _sha256(f"{V7_ID_NAMESPACE}\0{logical_key}")
        case["case_id"] = f"v7-case-{digest[:16]}"
    cases.sort(
        key=lambda case: _sha256(
            f"{V7_ORDER_NAMESPACE}\0{case['lineage']['evaluator_case_key']}"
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
    if len(historical_cases) != 810:
        raise ValueError("v7 recursive history must contain exactly 810 records")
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
                "maximum_historical_trigram_jaccard": round(maximum_similarity, 6),
                "maximum_historical_case_id": maximum_case_id,
            }
        )
        historical_pairs.extend(
            (similarity, case["case_id"], case_id)
            for similarity, case_id in per_historical
        )
        internal_pairs.extend(
            (
                v5._trigram_jaccard(query, str(prior["query"])),
                case["case_id"],
                str(prior["case_id"]),
            )
            for prior in new_cases[:index]
        )
    if (
        len(normalized_hashes) != len(set(normalized_hashes))
        or historical_normalized.intersection(normalized_hashes)
    ):
        raise ValueError("v7 normalized query collision")
    if (
        len(template_hashes) != len(set(template_hashes))
        or historical_templates.intersection(template_hashes)
    ):
        raise ValueError("v7 query template collision")
    historical_maximum = max(historical_pairs)
    internal_maximum = max(internal_pairs)
    if historical_maximum[0] >= 0.55 or internal_maximum[0] >= 0.55:
        raise ValueError(
            "v7 near duplicate rejected: "
            f"historical={historical_maximum}, internal={internal_maximum}"
        )
    terms = list(template_terms)
    return {
        "contract_version": "knowledge.retrieval-eval-query-audit.v1",
        "historical_dataset_id": "retrieval-eval-v6",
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
    v6_freeze: Mapping[str, Any],
    dataset_bytes: bytes,
    hashes: Mapping[str, str],
    baseline_sha256: str,
) -> dict[str, Any]:
    freeze = copy.deepcopy(dict(v6_freeze))
    for key in (
        V7_INITIAL_FREEZE_ANCHOR_FIELD,
        "gate_policy_version",
        "development_gate_policy",
    ):
        freeze.pop(key, None)
    candidate_parameters = copy.deepcopy(dict(v6_freeze["candidate_parameters"]))
    candidate_parameters["candidate_binding"] = {
        **candidate_parameters["candidate_binding"],
        "status": "PENDING_FIRST_AUTHORITATIVE_V7_DEVELOPMENT",
    }
    candidate_parameters["config_reference_status"] = (
        "PRE_V7_CANDIDATE_FREEZE_REFERENCE_ONLY"
    )
    freeze.update(
        {
            "dataset_id": "retrieval-eval-v7",
            "dataset_version": "7",
            "dataset_path": "retrieval-eval-v7.json",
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
                    "v6_public_development_case_count": 180,
                    "v6_unconsumed_holdout_case_count": 30,
                    "inherited_v6_development_case_count": 180,
                    "inherited_v6_holdout_case_count": 0,
                    "new_v7_development_case_count": 0,
                    "query_or_truth_transformations": 0,
                },
                "development_use": "cumulative authoritative candidate calibration; inherits only public v6 development records and never promotes the unconsumed v6 holdout",
                "holdout_use": "single candidate execution only after v7 development PASS, candidate freeze and full pre-holdout regression",
                "holdout_novelty_policy": "all 30 newly authored v7 holdout queries have zero normalized-query hash collisions, zero frozen-template collisions and character-trigram Jaccard below 0.55 against all 810 v1/v2/v3/v4/v5/v6 historical records and one another",
                "post_holdout_change_policy": "preserve the consumed v7 report and create retrieval-eval-v8; never rerun v7 holdout",
                "case_identity_policy": {
                    "contract_version": "knowledge.retrieval-eval-case-identity.v1",
                    "id_format": "v7-case-<first 16 lowercase hex chars of SHA-256>",
                    "id_namespace": V7_ID_NAMESPACE,
                    "order_namespace": V7_ORDER_NAMESPACE,
                    "label_dimensions_in_candidate_visible_id": [],
                },
            },
            # This top-level v2 policy is intentionally separate from legacy
            # ``gates``.  The current runner remains backward compatible with
            # v1-v6; the v7-aware runner binds this policy into its definition.
            "gate_policy_version": "knowledge.retrieval-eval-gate-policy.v2",
            "development_gate_policy": {
                "strict_answerable_acceptance": "all",
                "answerable_not_false_insufficient": "144/144",
                "allowed_false_insufficient_count": 0,
                "expected_case_count": 180,
                "expected_answerable_case_count": 144,
                "expected_no_answer_case_count": 36,
                "groups": {group: 36 for group in GROUPS},
                "v6_unconsumed_holdout_promoted": False,
                "policy_reason": "v6 did not consume its holdout; v7 may not convert private holdout truth into development calibration",
            },
            "candidate_parameters": candidate_parameters,
            "prior_version_history": {
                **freeze.get("prior_version_history", {}),
                "retrieval_eval_v6": {
                    "dataset_sha256": hashes["v6"],
                    "freeze_sha256": hashes["v6_freeze"],
                    "initial_data_freeze_sha256": v6_freeze[
                        V7_INITIAL_FREEZE_ANCHOR_FIELD
                    ],
                    "development_case_count": 180,
                    "unconsumed_holdout_case_count": 30,
                    "evaluation_version_status": "DEVELOPMENT_PROTOCOL_FAIL_PRE_HOLDOUT",
                    "programmatic_development_status": "PASS",
                    "strict_development_answerable_not_false_insufficient": "143/144",
                    "required_development_answerable_not_false_insufficient": "144/144",
                    "holdout_status": "NOT_RUN",
                    "holdout_consumed": False,
                    "holdout_execution_claim": "NOT_EXECUTED_AS_V6_CANDIDATE_HOLDOUT",
                    "inherited_public_development_case_count": 180,
                    "inherited_holdout_case_count": 0,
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
                "path": "retrieval-eval-v7-keyword-baseline.json",
                "sha256": baseline_sha256,
                "status": "FROZEN" if baseline_sha256 != "0" * 64 else "PENDING_BASELINE_RUN",
            },
        }
    )
    return freeze


def _baseline_sha256_if_current(dataset_bytes: bytes) -> str:
    if not V7_BASELINE_PATH.exists():
        return "0" * 64
    baseline_bytes = V7_BASELINE_PATH.read_bytes()
    try:
        baseline = json.loads(baseline_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("existing v7 baseline is invalid JSON") from exc
    if (
        baseline.get("dataset_id") != "retrieval-eval-v7"
        or baseline.get("dataset_version") != "7"
        or baseline.get("dataset_sha256") != _sha256(dataset_bytes)
        or baseline.get("strategy") != "knowledge.keyword-baseline.v1"
    ):
        raise ValueError("existing v7 baseline does not bind this dataset")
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


def _can_replace_unbound_initial_freeze(*, current_freeze: Mapping[str, Any]) -> bool:
    baseline = current_freeze.get("keyword_baseline")
    return (
        current_freeze.get("dataset_id") == "retrieval-eval-v7"
        and isinstance(baseline, Mapping)
        and baseline.get("status") == "PENDING_BASELINE_RUN"
        and baseline.get("sha256") == "0" * 64
        and current_freeze.get("development_result", {}).get("status") == "NOT_RUN"
        and current_freeze.get("holdout_result", {}).get("status") == "NOT_RUN"
        and V7_INITIAL_FREEZE_ANCHOR_FIELD not in current_freeze
    )


def _validate_append_only_freeze(
    *,
    initial_freeze: Mapping[str, Any],
    current_freeze: Mapping[str, Any],
    current_freeze_bytes: bytes,
) -> None:
    if current_freeze_bytes == _json_bytes(initial_freeze):
        return
    expected_keys = set(initial_freeze)
    if set(current_freeze) != expected_keys | {V7_INITIAL_FREEZE_ANCHOR_FIELD}:
        raise ValueError("freeze top-level fields changed outside append-only evidence")
    if current_freeze.get(V7_INITIAL_FREEZE_ANCHOR_FIELD) != V7_INITIAL_DATA_FREEZE_SHA256:
        raise ValueError("initial data freeze SHA-256 anchor mismatch")
    drifted = [
        key
        for key, expected in initial_freeze.items()
        if key not in V7_APPEND_ONLY_EVIDENCE_FIELDS
        and current_freeze.get(key) != expected
    ]
    if drifted:
        raise ValueError("pre-evaluation freeze fields changed: " + ", ".join(sorted(drifted)))


def _sha256(value: str | bytes) -> str:
    return v5._sha256(value)


def _read_json(path: Path) -> dict[str, Any]:
    return v5._read_json(path)


def _json_bytes(value: Mapping[str, Any]) -> bytes:
    return v5._json_bytes(value)


if __name__ == "__main__":
    raise SystemExit(main())
