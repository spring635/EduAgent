"""Stage 14D 关系型缺口确认实验（docs/designs/stage14-14d-graphrag-rfc.md §3.1）。

方法（冻结）：
- 关系型子集 `retrieval-eval-relational-v1`（20 跨章节多跳 + 2 无答案负例）；
- 关键词基线：复用既有 `tokenize_retrieval_query/text`（knowledge_retrieval_service），
  按章节构造 canonical chunk（对齐 v7 canonical_selectors 的 chunk_id），打分 =
  词项命中数 + 标题命中加权（2 分）——轻量关键词检索（keyword 模式），不冒充 hybrid；
- 指标：MRR@5 / Recall@3 / 无答案误命中率；
- 判定：Recall@3 < 0.7 且 ≥3 个多跳用例 top-3 零命中 => 关系型缺口成立（GO 继续）；
  否则缺口不成立（14D=DEFERRED）。

用法：python scripts/stage14d_gap_experiment.py
输出：app/data/retrieval_eval/evidence/stage14d-relational-gap.json + 报告文档
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.services.knowledge_retrieval_service import (  # noqa: E402
    tokenize_retrieval_query,
    tokenize_retrieval_text,
)

DATASET_PATH = Path(__file__).resolve().parents[1] / "app" / "data" / "retrieval_eval" / "retrieval-eval-relational-v1.json"
KB_PATH = Path(__file__).resolve().parents[1] / "app" / "data" / "knowledge_base" / "rag_knowledge_base_demo.md"
EVIDENCE_DIR = Path(__file__).resolve().parents[1] / "app" / "data" / "retrieval_eval" / "evidence"

# v7 冻结的 canonical selector -> chunk_id（真实 chunk 身份）
SELECTOR_CHUNK_IDS = {
    "rag-boundary": "knowledge://rag_knowledge_base_demo.md#40574a270df5b1a6c80a5022",
    "markdown-chunking": "knowledge://rag_knowledge_base_demo.md#30b004e67d5270dc158929dd",
    "embedding-vector": "knowledge://rag_knowledge_base_demo.md#bb5688f2538634a2762706f8",
    "prompt-citation": "knowledge://rag_knowledge_base_demo.md#8a3693b8983acfd8acf38248",
    "fastapi-acceptance": "knowledge://rag_knowledge_base_demo.md#a74d06f9e95f3ffb07e54bf7",
}


def _load_kb_chunks() -> list[dict]:
    """按二级标题切分知识库，构造 canonical chunk（对齐 v7 selector 章节）。"""
    text = KB_PATH.read_text(encoding="utf-8")
    lines = text.splitlines()
    sections: list[dict] = []
    current: dict | None = None
    for line in lines:
        m = re.match(r"^## (.+)$", line.strip())
        if m:
            current = {"heading": m.group(1).strip(), "content": []}
            sections.append(current)
        elif current is not None:
            current["content"].append(line)
    chunks = []
    for sec in sections:
        heading = sec["heading"]
        selector = {
            "RAG 基础边界": "rag-boundary",
            "Markdown 文档切分": "markdown-chunking",
            "Embedding 与向量检索": "embedding-vector",
            "Prompt 组装与引用": "prompt-citation",
            "FastAPI 问答接口验收": "fastapi-acceptance",
        }.get(heading)
        if selector is None:
            continue
        chunks.append(
            {
                "chunk_id": SELECTOR_CHUNK_IDS[selector],
                "heading_path": ["RAG 知识库问答 Demo 基础", heading],
                "content": "\n".join(sec["content"]).strip(),
            }
        )
    return chunks


def _score(query_tokens: frozenset[str], chunk: dict) -> int:
    text = f"{chunk['content']} {' '.join(chunk['heading_path'])}"
    chunk_tokens = set(tokenize_retrieval_text(text))
    hits = len(query_tokens & chunk_tokens)
    heading = " ".join(chunk["heading_path"])
    heading_hits = len(query_tokens & set(tokenize_retrieval_text(heading)))
    return hits + heading_hits * 2


def _retrieve_top_k(chunks: list[dict], query: str, top_k: int = 5) -> list[str]:
    query_tokens = frozenset(tokenize_retrieval_query(query))
    if not query_tokens:
        return []
    scored = sorted(
        ((_score(query_tokens, c), c["chunk_id"]) for c in chunks),
        key=lambda item: item[0],
        reverse=True,
    )
    return [chunk_id for score, chunk_id in scored if score > 0][:top_k]


def run_experiment() -> dict:
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    chunks = _load_kb_chunks()
    if len(chunks) != 5:
        raise RuntimeError(f"expected 5 kb chunks, got {len(chunks)}")

    cases = dataset["cases"]
    multi_hop = [c for c in cases if not c["expected_knowledge_insufficient"]]
    no_answer = [c for c in cases if c["expected_knowledge_insufficient"]]

    results = []
    recall3_hits = 0
    missing_cases = 0
    no_answer_false_hits = 0

    for case in multi_hop:
        top = _retrieve_top_k(chunks, case["query"], top_k=5)
        expected = [dataset["canonical_selectors"][s]["chunk_id"] for s in case["canonical_selector_ids"]]
        hits_at_3 = [c for c in top[:3] if c in expected]
        rank_of_first = next((i + 1 for i, c in enumerate(top) if c in expected), None)
        if hits_at_3:
            recall3_hits += 1
        if not hits_at_3:
            missing_cases += 1
        results.append(
            {
                "case_id": case["case_id"],
                "query": case["query"],
                "expected": case["canonical_selector_ids"],
                "top5": top,
                "hits_at_3": [c for c in top[:3] if c in expected],
                "rank_of_first_hit": rank_of_first,
            }
        )

    for case in no_answer:
        top = _retrieve_top_k(chunks, case["query"], top_k=5)
        if top:
            no_answer_false_hits += 1
        results.append(
            {
                "case_id": case["case_id"],
                "query": case["query"],
                "expected": [],
                "top5": top,
                "false_hit": bool(top),
            }
        )

    n = len(multi_hop)
    recall3 = recall3_hits / n if n else 0.0
    # MRR@5（首命中倒数的平均；未命中记 0）
    mrr = sum(
        1.0 / r["rank_of_first_hit"]
        for r in results
        if r["case_id"] in {c["case_id"] for c in multi_hop}
        and r.get("rank_of_first_hit") is not None
    ) / n if n else 0.0

    threshold = dataset["freeze"]["threshold"]
    gap_confirmed = recall3 < threshold["recall_at_3"] and missing_cases >= threshold["min_missing_cases"]

    evidence = {
        "contract_version": dataset["contract_version"],
        "dataset_id": dataset["dataset_id"],
        "dataset_version": dataset["dataset_version"],
        "execution_mode": "offline_rule",
        "retriever": "keyword_tokenize_baseline_v1",
        "case_total": len(cases),
        "multi_hop_total": n,
        "no_answer_total": len(no_answer),
        "recall_at_3": round(recall3, 4),
        "mrr_at_5": round(mrr, 4),
        "missing_cases_top3_zero": missing_cases,
        "no_answer_false_hits": no_answer_false_hits,
        "threshold": threshold,
        "gap_confirmed": gap_confirmed,
        "conclusion": (
            "RELATIONAL_GAP_CONFIRMED: keyword baseline Recall@3 < threshold "
            "with >=3 zero-hit multi-hop cases -> GraphRAG pilot may proceed"
            if gap_confirmed
            else "RELATIONAL_GAP_NOT_CONFIRMED: keyword baseline covers relational queries -> 14D=DEFERRED"
        ),
        "per_case": results,
        "frozen_date": dataset["freeze"]["frozen_date"],
    }
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    out = EVIDENCE_DIR / "stage14d-relational-gap.json"
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(
        {
            "recall_at_3": evidence["recall_at_3"],
            "mrr_at_5": evidence["mrr_at_5"],
            "missing_cases_top3_zero": missing_cases,
            "no_answer_false_hits": no_answer_false_hits,
            "gap_confirmed": gap_confirmed,
            "evidence_file": str(out),
        },
        ensure_ascii=False,
        indent=2,
    ))
    return evidence


if __name__ == "__main__":
    run_experiment()
