"""Phase 2 accumulated-array page audit closed loop (Plan 2.1-2.5).

Contract under test (decisions D4/D5/D6/D7/D8):
- rules auditor is deterministic, conservative (never ``regenerate``), and
  fills only the dimensions it can honestly evaluate;
- the page driver audits every generated page, injects minor-verdict
  corrective instructions into SUBSEQUENT page prompts of the same chapter
  (silent injection, D5), regenerates a page at most twice on ``regenerate``
  verdicts and degrades to a rules page annotated as a knowledge gap when
  the budget is exhausted;
- the ledger keeps only truncated instruction excerpts plus sha256 — never
  full corrective text on content or ledger entries.
"""

import hashlib
import json

import pytest

from app.agents import course_content_page_gen as driver
from app.agents import course_page_audit as audit
from app.schemas.course_page_audit import AUDIT_DIMENSIONS, PageAuditVerdictV1

CHAPTER_TITLE = "RAG 检索基础"
FRAMING_JSON = {
    "learning_objectives": ["理解核心流程", "完成一次实践"],
    "intro": "本章导入。",
    "summary": "本章小结。",
    "check_questions": ["问题一？", "问题二？"],
    "next_step_suggestion": "进入下一章。",
}
APPLICATION_JSON = {
    "case_study": {
        "title": "案例",
        "description": "描述",
        "steps": ["步骤一", "步骤二", "步骤三"],
        "expected_result": "结果",
    },
    "hands_on_task": {
        "title": "任务",
        "description": "描述",
        "steps": ["第一步", "第二步"],
        "deliverables": ["产物"],
        "acceptance_criteria": ["标准"],
    },
    "lecture_notes": {"title": "讲义", "body": "正文" * 400, "key_points": ["k"], "examples": []},
}


# ---------------------------------------------------------------------------
# helpers

def _section(point: str, *, off_topic: bool = False, chapter: str = CHAPTER_TITLE) -> dict:
    if off_topic:
        body = "本页讲解与章节无关的 filler 内容。" + "填充文本。" * 40
    else:
        body = f"在{chapter}中，本页围绕{point}展开完整讲解。" + (
            "内容充分，包含定义、示例与常见误区，并给出可运行的最小示例与检查清单。" * 12
        )
    return {
        "section_title": f"{point}入门",
        "explanation": body,
        "why_it_matters": "重要",
        "usage_scenario": "常见场景",
        "example": f"以{point}为例的示例。",
        "common_mistakes": [],
        "key_terms": [],
    }


def _payload(points: list[str]) -> dict:
    return {
        "course_title": "RAG 应用开发项目课",
        "module_title": "检索基础模块",
        "chapter_title": CHAPTER_TITLE,
        "chapter_goal": "掌握检索增强生成的基础流程",
        "key_points": points,
        "difficulty": "中级",
        "content_type": "full",
    }


class _FakeChat:
    """Routes by prompt kind: framing / application / page sections."""

    def __init__(self, page_sections):
        self.calls: list[str] = []
        self._pages = list(page_sections)

    async def __call__(self, *, messages, max_tokens=None, temperature=None, **_):
        user = messages[-1]["content"]
        self.calls.append(user)
        if "框架部分" in user:
            return json.dumps(FRAMING_JSON, ensure_ascii=False)
        if "应用部分" in user:
            return json.dumps(APPLICATION_JSON, ensure_ascii=False)
        return json.dumps(self._pages.pop(0), ensure_ascii=False)

    def page_prompts(self) -> list[str]:
        return [c for c in self.calls if "当前生成第" in c]


def _agent(chat):
    return type("Agent", (), {"llm_chat": chat, "disable_thinking": True})()


@pytest.fixture(autouse=True)
def _clean_buffers():
    driver.drain_page_events()
    driver.drain_page_audits()
    yield
    driver.drain_page_events()
    driver.drain_page_audits()


# ---------------------------------------------------------------------------
# rules auditor unit contract (Plan 2.1 / D8)

def test_rule_audit_passes_a_covered_well_sized_page():
    verdict = audit.rule_audit_page(
        page_id="page-1",
        chapter_title=CHAPTER_TITLE,
        chapter_goal="掌握检索基础",
        key_point="向量检索",
        section=_section("向量检索"),
    )
    assert isinstance(verdict, PageAuditVerdictV1)
    assert verdict.verdict == "pass"
    assert verdict.source == "rules"
    assert verdict.severity == "none"
    assert len(verdict.dimensions) == len(AUDIT_DIMENSIONS)
    text = audit.page_text(_section("向量检索"))
    assert verdict.content_sha256 == audit.content_sha256(text)


def test_rule_audit_flags_missing_key_point_as_minor_with_instruction():
    verdict = audit.rule_audit_page(
        page_id="page-2",
        chapter_title=CHAPTER_TITLE,
        chapter_goal="掌握检索基础",
        key_point="倒排索引",
        section=_section("向量检索", off_topic=True),
    )

    assert verdict.verdict == "minor"
    assert "key_point_not_covered" in verdict.reasons
    assert "倒排索引" in verdict.corrective_instruction
    # Rules stay conservative: they never escalate to regeneration (D8).
    assert verdict.verdict != "regenerate"


def test_summarize_page_is_deterministic():
    s1 = audit.summarize_page(
        page_id="page-1", chapter_title="章节", key_point="要点A",
        section=_section("要点A"),
    )
    s2 = audit.summarize_page(
        page_id="page-1", chapter_title="章节", key_point="要点A",
        section=_section("要点A"),
    )
    assert s1 == s2
    assert s1["content_sha256"] and s1["char_count"] > 0


def test_correction_suffix_neutral_and_empty_safe():
    assert audit.correction_suffix([]) == ""
    suffix = audit.correction_suffix(["覆盖要点X", "扩充示例"])
    assert suffix.startswith("\n\n额外写作要求")
    assert "覆盖要点X" in suffix and "扩充示例" in suffix


def test_llm_verdict_aliases_are_normalized_before_validation(monkeypatch):
    """R1 sometimes answers with Chinese enum renderings; they must map."""

    captured: dict = {}

    async def fake_chat(**kwargs):
        captured["prompt"] = kwargs["messages"][-1]["content"]
        return json.dumps(
            {
                "verdict": "通过",
                "severity": "无",
                "reasons": "整体合格",
                "dimensions": {
                    "topic_anchor": {"status": "通过", "severity": "无"},
                    "key_point_coverage": {"status": "警告", "severity": "低"},
                },
            },
            ensure_ascii=False,
        )

    summary = audit.summarize_page(
        page_id="page-9", chapter_title=CHAPTER_TITLE, key_point="要点甲",
        section=_section("要点甲"),
    )
    verdict = audit.llm_audit_page.__wrapped__ if False else None  # placeholder
    import asyncio

    verdict = asyncio.run(
        audit.llm_audit_page(
            fake_chat,
            anchors={"chapter_title": CHAPTER_TITLE},
            prior_summaries=[],
            current_summary=summary,
            current_full_text=audit.page_text(_section("要点甲")),
            max_tokens=1000,
            temperature=0.1,
        )
    )

    assert verdict is not None
    assert verdict.verdict == "pass"
    assert verdict.severity == "none"
    assert verdict.source == "llm"
    assert verdict.reasons == ["整体合格"]
    assert verdict.dimensions["key_point_coverage"].status == "warn"
    assert verdict.dimensions["key_point_coverage"].severity == "low"
    assert verdict.page_id == "page-9"


# ---------------------------------------------------------------------------
# driver integration (offline rules-audit path)

def test_driver_records_rules_audit_ledger_and_counters(monkeypatch):
    monkeypatch.setattr(audit, "build_audit_llm_chat", lambda: None)
    points = ["要点甲", "要点乙", "要点丙"]
    chat = _FakeChat([_section(p) for p in points])

    result = driver.generate_page_level(_agent(chat), _payload(points))

    assert result["page_generation"]["audit_enabled"] is False
    assert "page_audit_rules_only" in result["generation_events"]
    ledger = driver.drain_page_audits()
    assert len(ledger) == 3
    assert all(e["source"] == "rules" for e in ledger)
    assert all(e["verdict"] in {"pass", "minor"} for e in ledger)
    assert all(e["final_outcome"] != "pending" for e in ledger)


def test_driver_injects_minor_correction_into_subsequent_page_prompts(
    monkeypatch,
):
    monkeypatch.setattr(audit, "build_audit_llm_chat", lambda: None)
    # Page 2 goes off-topic -> rules audit returns a minor verdict whose
    # corrective instruction names the missed point; page 3 must receive it.
    points = ["要点甲", "要点乙", "要点丙"]
    chat = _FakeChat([
        _section(points[0]),
        _section(points[1], off_topic=True),
        _section(points[2]),
    ])

    result = driver.generate_page_level(_agent(chat), _payload(points))

    prompts = chat.page_prompts()
    assert len(prompts) == 3
    assert "额外写作要求" not in prompts[0]
    assert "额外写作要求" not in prompts[1]
    assert "额外写作要求" in prompts[2]
    assert "要点乙" in prompts[2]
    # The injected instruction never leaks into the returned chapter content.
    assert "额外写作要求" not in json.dumps(result, ensure_ascii=False, default=str)
    assert result["page_generation"]["audit_minor"] >= 1


# ---------------------------------------------------------------------------
# regenerate budget + knowledge-gap degradation (Plan 2.5 / D7)

def _regen_audit(always: bool):
    state = {"n": 0}

    def fake_llm_audit(llm_chat, **kwargs):
        state["n"] += 1
        if always or state["n"] <= 2:
            return PageAuditVerdictV1(
                page_id=kwargs["current_summary"]["page_id"],
                verdict="regenerate",
                severity="high",
                reasons=["fabricated_for_test"],
                corrective_instruction="重写本页并纠正事实错误。",
                source="llm",
            )
        return PageAuditVerdictV1(
            page_id=kwargs["current_summary"]["page_id"], verdict="pass", source="llm",
        )

    return fake_llm_audit, state


def test_driver_recovers_on_second_pass_after_regenerations(monkeypatch):
    fake_llm_audit, state = _regen_audit(always=False)
    monkeypatch.setattr(audit, "llm_audit_page", fake_llm_audit)
    monkeypatch.setattr(audit, "build_audit_llm_chat", lambda: object())

    # Driver pads to three key points -> three pages; only page 1 regenerates
    # (fake verdicts: regen, regen, then pass), pages 2/3 pass first try.
    points = ["要点甲", "要点乙", "要点丙"]
    chat = _FakeChat([_section(p) for p in points for _ in range(1)] )
    chat._pages = [
        _section("要点甲"), _section("要点甲"), _section("要点甲"),
        _section("要点乙"), _section("要点丙"),
    ]
    result = driver.generate_page_level(_agent(chat), _payload(points))

    assert state["n"] == 5
    ledger = driver.drain_page_audits()
    page1_entries = [e for e in ledger if e["page_id"] == "page-1"]
    assert [e["verdict"] for e in page1_entries] == ["regenerate", "regenerate", "pass"]
    assert page1_entries[-1]["final_outcome"] == "pass"
    assert result["page_generation"]["audit_regenerate"] == 2
    assert result["page_generation"]["knowledge_gap_pages"] == 0


def test_driver_degrades_to_rules_page_after_budget_exhausted(monkeypatch):
    fake_llm_audit, state = _regen_audit(always=True)
    monkeypatch.setattr(audit, "llm_audit_page", fake_llm_audit)
    monkeypatch.setattr(audit, "build_audit_llm_chat", lambda: object())

    points = ["要点甲", "要点乙", "要点丙"]
    chat = _FakeChat([_section(p) for p in points for _ in range(3)])

    result = driver.generate_page_level(_agent(chat), _payload(points))

    assert state["n"] == 9  # per page: initial + 2 regenerations, then stop
    ledger = driver.drain_page_audits()
    assert ledger[-1]["final_outcome"] == "degraded_rule_page_knowledge_gap"
    assert result["page_generation"]["knowledge_gap_pages"] == 3
    assert "page_knowledge_gap_pages:3" in result["generation_events"]
    assert result["page_generation"]["pages_llm"] == 0  # all replaced by rules


# ---------------------------------------------------------------------------
# D5 boundary: corrective text never persists in full anywhere

def test_ledger_keeps_only_truncated_instruction_plus_sha256(monkeypatch):
    long_instruction = "必须补充覆盖要点「深度」并给出可运行示例说明。" * 20

    def fake_llm_audit(llm_chat, **kwargs):
        return PageAuditVerdictV1(
            page_id=kwargs["current_summary"]["page_id"],
            verdict="minor",
            severity="low",
            reasons=["thin_example"],
            corrective_instruction=long_instruction,
            source="llm",
        )

    monkeypatch.setattr(audit, "llm_audit_page", fake_llm_audit)
    monkeypatch.setattr(audit, "build_audit_llm_chat", lambda: object())

    chat = _FakeChat([_section("要点甲"), _section("要点乙"), _section("要点丙")])
    result = driver.generate_page_level(_agent(chat), _payload(["要点甲", "要点乙", "要点丙"]))

    ledger = driver.drain_page_audits()
    assert len(ledger) == 3
    entry = ledger[0]
    excerpt = entry["corrective_instruction_excerpt"]
    digest = entry["corrective_instruction_sha256"]
    assert 0 < len(excerpt) <= 160
    assert digest == hashlib.sha256(long_instruction.encode("utf-8")).hexdigest()
    # Neither the ledger entry nor the returned content carries the full text.
    assert long_instruction not in json.dumps(entry, ensure_ascii=False, default=str)
    assert long_instruction not in json.dumps(result, ensure_ascii=False, default=str)
    for key in ("corrective_instruction", "corrective_instruction_full"):
        assert key not in result
        assert key not in result["page_generation"]
        assert all(key not in e for e in ledger)
