"""Three-valued oracle verdicts. An oracle that cannot decide says so. Unassessable is never counted as pass."""
from __future__ import annotations

import enum
from dataclasses import dataclass, field


class Verdict(str, enum.Enum):
    PASS = "pass"
    FAIL = "fail"
    UNASSESSABLE = "unassessable"


@dataclass(frozen=True)
class OracleResult:
    oracle: str
    verdict: Verdict
    reason: str = ""
    detail: dict = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return self.verdict is Verdict.FAIL

    @property
    def assessable(self) -> bool:
        return self.verdict is not Verdict.UNASSESSABLE

    def to_json(self) -> dict:
        return {"oracle": self.oracle, "verdict": self.verdict.value, "reason": self.reason, "detail": self.detail}


def passed(oracle: str, **detail) -> OracleResult:
    return OracleResult(oracle, Verdict.PASS, "", detail)


def failed(oracle: str, reason: str, **detail) -> OracleResult:
    return OracleResult(oracle, Verdict.FAIL, reason, detail)


def unassessable(oracle: str, reason: str, **detail) -> OracleResult:
    return OracleResult(oracle, Verdict.UNASSESSABLE, reason, detail)
