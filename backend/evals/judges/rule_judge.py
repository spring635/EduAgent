"""Offline deterministic rule judge — used to run the harness and its tests
without any LLM call. It is a judge, not the system under evaluation."""

from __future__ import annotations

from evals.judges.base import JudgeRequest, JudgeVerdict

RULE_JUDGE_VERSION = "eduagent.rule-judge.v1"


class RuleJudge:
    """Deterministic scoring: citation presence + answer-point overlap.

    Used ONLY offline to prove the judge protocol and harness work. It is not
    a quality claim about generation quality.
    """

    judge_version: str = RULE_JUDGE_VERSION

    def judge(self, request: JudgeRequest) -> JudgeVerdict:
        score = 0.0
        if request.contexts:
            score += 0.5
        overlap = sum(1 for p in request.criteria.split("|") if p in request.answer)
        score += 0.25 * min(overlap, 2)
        score = min(score, 1.0)
        return JudgeVerdict(
            score=round(score, 4),
            passed=score >= 0.5,
            reason="rule judge (offline)",
            parse_failed=False,
            judge_version=self.judge_version,
        )
