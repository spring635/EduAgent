"""Stage 13: judge protocol — injectable client, blind double judging,
parse-failure accounting and offline rule/mock judges."""

from __future__ import annotations

import pytest

from evals.judges import (
    MockJudge,
    RuleJudge,
    parse_failure_rate,
    require_calibration_below_limit,
    run_blind_protocol,
)
from evals.judges.base import (
    PARSE_FAILURE_RATE_LIMIT,
    JudgeRequest,
    JudgeVerdict,
)


def _request(**overrides) -> JudgeRequest:
    base = dict(
        question="q",
        contexts=("ctx-a",),
        answer="an answer with expected point",
        criteria="expected point",
        judge_version="test-v1",
    )
    base.update(overrides)
    return JudgeRequest(**base)


def test_rule_judge_is_deterministic_and_offline():
    judge = RuleJudge()
    v1 = judge.judge(_request())
    v2 = judge.judge(_request())
    assert v1 == v2
    assert v1.judge_version == judge.judge_version
    assert v1.parse_failed is False
    assert judge.judge_version == "eduagent.rule-judge.v1"


def test_rule_judge_scores_citation_and_points():
    judge = RuleJudge()
    with_ctx = judge.judge(
        _request(contexts=("ctx-a",), answer="expected point present")
    )
    assert with_ctx.score >= 0.5
    assert with_ctx.passed is True
    empty = judge.judge(_request(contexts=(), answer="no context no point"))
    assert empty.score < 0.5
    assert empty.passed is False


def test_blind_protocol_two_agreed_rounds_passes():
    judge = MockJudge(score=0.9)
    verdict = run_blind_protocol(judge, _request())
    assert verdict.passed is True
    assert verdict.rounds == (0.9, 0.9)
    assert verdict.round_conflict is False
    assert verdict.judge_version == judge.judge_version


def test_blind_protocol_low_score_fails():
    judge = MockJudge(score=0.2)
    verdict = run_blind_protocol(judge, _request())
    assert verdict.passed is False
    assert verdict.round_conflict is False


def test_blind_protocol_parse_failure_marks_round_conflict():
    judge = MockJudge(parse_failed=True)
    verdict = run_blind_protocol(judge, _request())
    assert verdict.parse_failed is True
    assert verdict.passed is False
    assert verdict.round_conflict is True


def test_parse_failure_rate_accounting():
    verdicts = [
        JudgeVerdict(1.0, True, "ok", False, "v1"),
        JudgeVerdict(0.0, False, "bad", True, "v1"),
        JudgeVerdict(1.0, True, "ok", False, "v1"),
        JudgeVerdict(0.0, False, "bad", True, "v1"),
    ]
    assert parse_failure_rate(verdicts) == pytest.approx(0.5)
    assert require_calibration_below_limit(verdicts) is False
    good = [JudgeVerdict(1.0, True, "ok", False, "v1")] * 100
    assert require_calibration_below_limit(good) is True


def test_parse_failure_limit_constant():
    assert PARSE_FAILURE_RATE_LIMIT == 0.05


def test_verdict_score_range_validated():
    with pytest.raises(ValueError, match="score out of range"):
        JudgeVerdict(1.5, True, "bad", False, "v1")
