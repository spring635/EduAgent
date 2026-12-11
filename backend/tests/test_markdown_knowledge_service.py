import hashlib
import json
from decimal import Decimal
from fractions import Fraction

import pytest

from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.markdown_knowledge_service import KnowledgeSearchResult
from app.services.markdown_knowledge_service import PARSER_VERSION


def test_markdown_knowledge_base_parses_sections_and_returns_traceable_chunks(tmp_path):
    knowledge_file = tmp_path / "rag-demo.md"
    knowledge_file.write_text(
        """---
title: RAG 知识库问答 Demo
domain: AI 应用开发
difficulty: 中级
knowledge_points: RAG, 文档切分, 向量检索
---

# RAG 知识库问答 Demo

## 文档切分

RAG 文档切分需要保留标题、来源路径和片段序号，避免生成内容无法回到原始 Markdown。

## 向量检索

向量检索阶段需要记录 Top-K、召回片段和引用依据，方便审核知识覆盖率。
""",
        encoding="utf-8",
    )

    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(
        query="RAG 文档切分 向量检索",
        tags=["RAG", "文档切分"],
        top_k=3,
    )

    assert result.retrieved_chunks
    first = result.retrieved_chunks[0]
    assert first.chunk_id.startswith("knowledge://rag-demo.md#")
    assert len(first.chunk_version) == 64
    assert first.chunk_version != first.chunk_id
    assert first.document_title == "RAG 知识库问答 Demo"
    assert first.source_path == "rag-demo.md"
    assert first.heading in {"文档切分", "向量检索"}
    assert {"RAG", "文档切分"} <= set(first.knowledge_tags)
    assert first.score > 0
    assert "Markdown" in first.excerpt or "Top-K" in first.excerpt
    assert result.knowledge_insufficient is False
    output = result.to_output()
    assert output["used_chunk_ids"] == []
    assert output["retrieved_chunk_ids"] == [
        chunk.chunk_id for chunk in result.retrieved_chunks
    ]


def test_markdown_knowledge_base_reports_insufficient_when_no_chunk_matches(tmp_path):
    (tmp_path / "python.md").write_text(
        "# Python 基础\n\n## 函数\n\n函数用于组织代码。",
        encoding="utf-8",
    )

    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(query="量子力学 波函数", tags=["量子力学"], top_k=2)

    assert result.retrieved_chunks == []
    assert result.knowledge_insufficient is True
    assert "no_retrieved_chunks" in result.insufficiency_reasons
    assert "量子力学" in result.missing_points


def test_markdown_knowledge_base_reports_insufficient_for_same_domain_missing_knowledge(
    tmp_path,
):
    (tmp_path / "rag.md").write_text(
        "# RAG\n\n## 检索\n\nRAG 系统通过检索文档片段回答问题。",
        encoding="utf-8",
    )
    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(
        query="RAG 系统如何使用量子纠错编码",
        tags=["量子纠错"],
        top_k=3,
    )

    assert result.retrieved_chunks == []
    assert result.knowledge_insufficient is True
    assert "量子纠错" in result.missing_points
    assert {
        "no_retrieved_chunks",
        "low_query_coverage",
        "missing_required_tags",
    } & set(result.insufficiency_reasons)


def test_markdown_knowledge_base_keeps_known_rag_query_sufficient(tmp_path):
    (tmp_path / "rag.md").write_text(
        "# RAG\n\n## 引用展示\n\nFastAPI RAG 问答接口返回 chunk 引用和来源路径。",
        encoding="utf-8",
    )
    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(
        query="FastAPI RAG 问答接口如何展示引用",
        tags=["RAG", "FastAPI", "引用"],
        top_k=3,
    )

    assert result.retrieved_chunks
    assert result.knowledge_insufficient is False
    assert result.insufficiency_reasons == []
    assert result.supported_required_points == ["RAG", "FastAPI", "引用"]
    assert result.missing_required_points == []
    assert set(result.supporting_chunk_ids_by_required_point) == {
        "RAG",
        "FastAPI",
        "引用",
    }
    output = result.to_output()
    assert output["supported_required_points"] == result.supported_required_points
    assert output["missing_required_points"] == result.missing_required_points
    assert output["missing_points"] == output["missing_required_points"]
    assert output["supporting_chunk_ids_by_required_point"] == (
        result.supporting_chunk_ids_by_required_point
    )


def test_markdown_knowledge_base_marks_any_missing_required_point_insufficient(
    tmp_path,
):
    (tmp_path / "rag.md").write_text(
        "# RAG\n\n## 检索\n\nRAG 系统通过检索文档片段回答问题。",
        encoding="utf-8",
    )
    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(
        query="RAG 量子纠错",
        tags=["RAG", "量子纠错"],
        top_k=3,
    )

    assert result.knowledge_insufficient is True
    assert result.missing_points == ["量子纠错"]
    assert "missing_required_points" in result.insufficiency_reasons


def test_markdown_knowledge_base_classifies_separate_required_points_with_mapping(
    tmp_path,
):
    (tmp_path / "rag.md").write_text(
        """---
title: RAG 量子纠错
knowledge_points: RAG, 量子纠错
---

# RAG 量子纠错

## 检索

RAG 系统通过检索文档片段回答问题。
""",
        encoding="utf-8",
    )
    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(
        query="RAG 量子纠错",
        tags=["RAG", "量子纠错"],
        top_k=3,
    )

    assert result.supported_required_points == ["RAG"]
    assert result.missing_required_points == ["量子纠错"]
    assert result.missing_points == result.missing_required_points
    assert result.supporting_chunk_ids_by_required_point == {
        "RAG": [result.retrieved_chunks[0].chunk_id]
    }


def test_markdown_knowledge_base_rejects_composite_point_with_only_generic_hit(
    tmp_path,
):
    (tmp_path / "rag.md").write_text(
        "# RAG 量子纠错\n\n## 概览\n\nRAG 系统通过检索增强生成。",
        encoding="utf-8",
    )
    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(
        query="RAG 量子纠错",
        tags=["RAG 量子纠错"],
        top_k=3,
    )

    assert result.retrieved_chunks == []
    assert result.supported_required_points == []
    assert result.missing_required_points == ["RAG 量子纠错"]
    assert result.knowledge_insufficient is True
    assert "missing_required_points" in result.insufficiency_reasons


def test_markdown_knowledge_base_rejects_required_point_found_only_in_metadata(
    tmp_path,
):
    (tmp_path / "recipe.md").write_text(
        """---
title: 番茄炒蛋
knowledge_points: 番茄炒蛋
---

# 番茄炒蛋

## 做法

RAG 系统通过检索增强生成。
""",
        encoding="utf-8",
    )
    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(query="番茄炒蛋", tags=["番茄炒蛋"], top_k=3)

    assert result.retrieved_chunks == []
    assert result.missing_required_points == ["番茄炒蛋"]
    assert result.knowledge_insufficient is True
    assert "missing_required_points" in result.insufficiency_reasons


def test_markdown_knowledge_base_supports_standalone_generic_point_by_exact_token(
    tmp_path,
):
    (tmp_path / "rag.md").write_text(
        "# 检索增强生成\n\n## 概览\n\nRAG 将检索结果交给生成模型。",
        encoding="utf-8",
    )
    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(query="RAG", tags=["RAG"], top_k=3)

    assert result.knowledge_insufficient is False
    assert result.supported_required_points == ["RAG"]
    assert result.missing_required_points == []
    assert result.supporting_chunk_ids_by_required_point == {
        "RAG": [result.retrieved_chunks[0].chunk_id]
    }


def test_knowledge_search_result_old_constructor_uses_new_field_defaults():
    result = KnowledgeSearchResult(
        query="legacy",
        tags=[],
        retrieved_chunks=[],
        missing_points=[],
        knowledge_insufficient=True,
        insufficiency_reasons=["no_retrieved_chunks"],
        coverage=0.0,
        root_path="legacy",
        knowledge_base_id="legacy-kb",
        knowledge_base_version="legacy-v1",
        manifest_status="absent",
        manifest_reasons=[],
    )

    assert result.supported_required_points == []
    assert result.missing_required_points == []
    assert result.supporting_chunk_ids_by_required_point == {}


def test_chunk_selector_survives_duplicate_headings_and_normalizes_paths(tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()
    knowledge_file = nested / "rag.md"
    knowledge_file.write_text(
        "# RAG\n\n## Evaluation\n\nFirst evaluation chunk.\n\n"
        "## Evaluation\n\nSecond evaluation chunk.\n",
        encoding="utf-8",
    )
    kb = MarkdownKnowledgeBase(root_path=tmp_path)

    result = kb.search(query="evaluation chunk", tags=["Evaluation"], top_k=5)
    matches = [chunk for chunk in result.retrieved_chunks if chunk.heading == "Evaluation"]

    assert len(matches) == 2
    assert {chunk.occurrence_index for chunk in matches} == {1, 2}
    assert all(chunk.heading_path == ["RAG", "Evaluation"] for chunk in matches)
    assert all(chunk.source_path == "nested/rag.md" for chunk in matches)
    assert len({chunk.chunk_id for chunk in matches}) == 2
    assert all(chunk.parser_version == "markdown-heading-v2" for chunk in matches)
    assert all(len(chunk.content_sha256) == 64 for chunk in matches)
    assert all(len(chunk.chunk_version) == 64 for chunk in matches)
    windows_selector = matches[0].selector()
    windows_selector["source_path"] = "nested\\rag.md"
    assert kb.resolve_selector(windows_selector).chunk_id == matches[0].chunk_id


@pytest.mark.parametrize(
    "occurrence_index",
    [True, 1.5, Decimal("1.5"), Fraction(3, 2), Decimal("Infinity")],
)
def test_locator_and_selector_reject_nonintegral_occurrence_index(
    tmp_path,
    occurrence_index,
):
    (tmp_path / "rag.md").write_text(
        "# RAG\n\n## Grounding\n\nAlways cite retrieved evidence.\n",
        encoding="utf-8",
    )
    kb = MarkdownKnowledgeBase(root_path=tmp_path)
    chunk = kb.search(query="retrieved evidence", top_k=1).retrieved_chunks[0]
    selector = chunk.selector()
    selector["occurrence_index"] = occurrence_index

    assert kb.resolve_locator(selector) is None
    assert kb.resolve_selector(selector) is None

    selector["occurrence_index"] = "1"
    assert kb.resolve_locator(selector).chunk_id == chunk.chunk_id
    assert kb.resolve_selector(selector).chunk_id == chunk.chunk_id


def test_selector_invalidation_uses_a_temporary_knowledge_copy(tmp_path):
    source_root = tmp_path / "source"
    changed_root = tmp_path / "changed"
    source_root.mkdir()
    changed_root.mkdir()
    original = "# RAG\n\n## Grounding\n\nAlways cite retrieved evidence.\n"
    (source_root / "rag.md").write_text(original, encoding="utf-8")
    (changed_root / "rag.md").write_text(original, encoding="utf-8")
    source_kb = MarkdownKnowledgeBase(root_path=source_root)
    changed_kb = MarkdownKnowledgeBase(root_path=changed_root)
    original_chunk = source_kb.search(query="cite evidence", top_k=1).retrieved_chunks[0]
    selector = original_chunk.selector()

    assert changed_kb.resolve_selector(selector).content_sha256 == original_chunk.content_sha256

    (changed_root / "rag.md").write_text(
        "# RAG\n\n## Grounding\n\nChanged content without the old evidence.\n",
        encoding="utf-8",
    )

    assert changed_kb.resolve_selector(selector) is None


def test_chunk_id_is_logical_and_chunk_version_changes_with_content(tmp_path):
    source_root = tmp_path / "source"
    changed_root = tmp_path / "changed"
    source_root.mkdir()
    changed_root.mkdir()
    (source_root / "rag.md").write_text(
        "# RAG\n\n## Grounding\n\nAlways cite retrieved evidence.\n",
        encoding="utf-8",
    )
    (changed_root / "rag.md").write_text(
        "# RAG\n\n## Grounding\n\nCite the exact retrieved evidence snapshot.\n",
        encoding="utf-8",
    )

    original = MarkdownKnowledgeBase(root_path=source_root).search(
        query="retrieved evidence",
        top_k=1,
    ).retrieved_chunks[0]
    changed = MarkdownKnowledgeBase(root_path=changed_root).search(
        query="retrieved evidence snapshot",
        top_k=1,
    ).retrieved_chunks[0]

    assert original.chunk_id == changed.chunk_id
    assert original.chunk_version != changed.chunk_version


def test_manifest_verifies_registered_source_and_downgrades_hash_mismatch(tmp_path):
    source = "# RAG\n\n## Grounding\n\nAlways cite retrieved evidence.\n"
    source_path = tmp_path / "rag.md"
    source_path.write_text(source, encoding="utf-8")
    normalized = "\n".join(
        line.rstrip()
        for line in source.replace("\r\n", "\n").replace("\r", "\n").strip().split("\n")
    )
    source_sha256 = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "contract_version": "phase6.evidence.v1",
                "knowledge_base_id": "test-rag-kb",
                "manifest_version": "test-rag-kb-v1",
                "parser_version": PARSER_VERSION,
                "sources": [
                    {
                        "source_path": "rag.md",
                        "source_version": "rag-source-v1",
                        "source_sha256": source_sha256,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    verified = MarkdownKnowledgeBase(root_path=tmp_path).search(
        query="retrieved evidence",
        top_k=1,
    )

    assert verified.manifest_status == "verified"
    assert verified.retrieved_chunks[0].verification_status == "verified"
    assert verified.retrieved_chunks[0].source_version == "rag-source-v1"

    source_path.write_text(
        "# RAG\n\n## Grounding\n\nChanged without updating the manifest.\n",
        encoding="utf-8",
    )
    unverified = MarkdownKnowledgeBase(root_path=tmp_path).search(
        query="changed manifest",
        top_k=1,
    )

    assert unverified.manifest_status == "unverified"
    assert unverified.retrieved_chunks[0].verification_status == "unverified"
    assert "source_hash_mismatch" in unverified.retrieved_chunks[0].verification_reasons
    assert all(
        reference["verification_status"] != "verified"
        for reference in unverified.to_output()["references"]
    )


def test_default_knowledge_manifest_matches_current_source():
    result = MarkdownKnowledgeBase().search(
        query="RAG Markdown 文档切分 向量检索 Prompt FastAPI",
        tags=["RAG", "文档切分", "向量检索"],
        top_k=5,
    )

    assert result.manifest_status == "verified"
    assert result.knowledge_base_id == "eduagent-rag-demo"
    assert result.retrieved_chunks
    assert all(
        chunk.verification_status == "verified"
        for chunk in result.retrieved_chunks
    )
