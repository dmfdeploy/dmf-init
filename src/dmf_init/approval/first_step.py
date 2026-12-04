"""The install's first approval passkey step (row D11, part 2b2)."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

NO_NOTICE = "none"


@dataclass
class EnrollmentRecord:
    """What the route shows while the step runs. `repr` and `str` leave out the code and the
    16 characters."""

    link: str
    code: str = field(repr=False)
    deadline: float
    clock: Callable[[], float] = field(repr=False)
    stage: str = "waiting"
    fingerprint: str | None = field(default=None, repr=False)
    notice: str = NO_NOTICE

    def view(self) -> dict[str, str | int]:
        answer: dict[str, str | int] = {
            "stage": self.stage,
            "link": self.link,
            "code": self.code,
            "seconds_left": max(0, math.ceil(self.deadline - self.clock())),
            "notice": self.notice,
        }
        if self.stage == "compare" and self.fingerprint is not None:
            answer["fingerprint"] = self.fingerprint
        return answer
