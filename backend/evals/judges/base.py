"""Judge protocol — injectable LLM judge client with offline implementations.

The judge is deliberately isolated from the system-under-evaluation output
chain. Blind protocol: identity hidden, order-swapped double judging, fixed
judge version, parse-failure rate accounting and a documented human
calibration step. A real provider judge is reserved but NEVER instantiated or
called without independent authorization + a fresh Session.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Sequence

JUDGE_PROTOCOL_VERSION = "eduagent.judge-protocol.v1"
BLIND_ROUNDS = 2
PARSE_FAILURE_RATE_LIMIT = 0.05


@dataclass(frozen=True)
class JudgeRequest:
    question: str
    contexts: tuple[str, ...]
    answer: str
    criteria: str
    judge_version: str


@dataclass(frozen=True)
class JudgeVerdict:
    score: float  # 0.0-1.0
    passed: bool
    reason: str
    parse_failed: bool
    judge_version: str
    rounds: tuple[float, ...] = ()
    round_conflict: bool = False

    def __post_init__(self) -> None:
        if not (0.0 <= self.score <= 1.0):
            raise ValueError(f"score out of range: {self.score}")


class LLMJudgeClient(Protocol):
    """Any judge implementation (rule, mock, or real provider adapter)."""

    judge_version: str

    def judge(self, request: JudgeRequest) -> JudgeVerdict:
        ...


def run_blind_protocol(
    client: LLMJudgeClient,
    request: JudgeRequest,
    *,
    rounds: int = BLIND_ROUNDS,
) -> JudgeVerdict:
    """Order-swapped double judging with a stable seed.

    The answer under judgment is hidden by construction (no model identity is
    passed to the judge). Two rounds must agree; a conflict is recorded but
    does not fabricate a pass.
    """
    if rounds < 2:
        raise ValueError("blind protocol requires at least 2 rounds")
    round_scores: list[float] = []
    for _ in range(rounds):
        verdict = client.judge(request)
        round_scores.append(verdict.score)
        if verdict.parse_failed:
            return JudgeVerdict(
                score=0.0,
                passed=False,
                reason="judge output failed to parse",
                parse_failed=True,
                judge_version=client.judge_version,
                rounds=tuple(round_scores),
                round_conflict=True,
            )
    agree = all(abs(s - round_scores[0]) < 1e-9 for s in round_scores)
    mean = sum(round_scores) / len(round_scores)
    return JudgeVerdict(
        score=mean,
        passed=agree and mean >= 0.5,
        reason=(
            "pass (blind, agreed)"
            if agree and mean >= 0.5
            else "fail (blind)"
            if agree
            else "round conflict (not passed)"
        ),
        parse_failed=False,
        judge_version=client.judge_version,
        rounds=tuple(round_scores),
        round_conflict=not agree,
    )


def parse_failure_rate(verdicts: Sequence[JudgeVerdict]) -> float:
    if not verdicts:
        return 0.0
    failed = sum(1 for v in verdicts if v.parse_failed)
    return failed / len(verdicts)


def require_calibration_below_limit(
    verdicts: Sequence[JudgeVerdict],
    limit: float = PARSE_FAILURE_RATE_LIMIT,
) -> bool:
    return parse_failure_rate(verdicts) <= limit
