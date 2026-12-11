"""Deterministic mock judge for testing the blind protocol (order-swap
agreement, parse failures, version pinning)."""

from __future__ import annotations

from evals.judges.base import JudgeRequest, JudgeVerdict

MOCK_JUDGE_VERSION = "eduagent.mock-judge.v1"


class MockJudge:
    """Fixed-version judge whose score can be injected; never used in
    production evaluation output."""

    judge_version: str = MOCK_JUDGE_VERSION

    def __init__(
        self,
        *,
        score: float = 0.9,
        parse_failed: bool = False,
    ) -> None:
        self._score = score
        self._parse_failed = parse_failed

    def judge(self, request: JudgeRequest) -> JudgeVerdict:
        if self._parse_failed:
            return JudgeVerdict(
                score=0.0,
                passed=False,
                reason="mock parse failure",
                parse_failed=True,
                judge_version=self.judge_version,
            )
        return JudgeVerdict(
            score=self._score,
            passed=self._score >= 0.5,
            reason="mock judge",
            parse_failed=False,
            judge_version=self.judge_version,
        )
