"""The parts of an enrollment flow that every step shares: the session table, the commit and
the checks on a session before a step runs (D7).

`FlowCore` holds the sessions' state in memory only. `_live` is where a record is refused when
the registry doesn't fit its kind (case 33): a first enrollment needs an empty registry, and a
later enrollment or a removal needs a non-empty one. A session in stage `committing` skips that
check, so it can recover the outcome of its own entry. `_settle` tells a caller `done` only after
the registry's rename (G1), and `unknown` while the audit owner hasn't answered. After a `done`
of a first or later enrollment it also leaves the session's retained entry (decision 135).
"""

from __future__ import annotations

import threading
from typing import Any

from .approve_flow import FlowRefused, Site, registry_view
from .enroll_commit import Committer
from .enroll_messages import Messenger
from .enrollment import Enrollment, evidence_of
from .sessions import SessionTable
from .state import ApprovalState

# The kinds of session that may run each step.
KINDS = {"register": ("bootstrap", "enroll"), "bind": ("bootstrap", "enroll"),
         "enroll-approve": ("enroll",), "remove-approve": ("remove",)}


class FlowCore:
    def __init__(self, state: ApprovalState, table: SessionTable, site: Site) -> None:
        self._state, self._table = state, table
        self._messages = Messenger(site)
        self._flows: dict[str, Enrollment] = {}
        self._committer = Committer(state)
        self._lock = threading.Lock()  # each call runs one at a time

    def _add(self, session_id: str, enrollment: Enrollment) -> None:
        with self._lock:
            self._flows = {i: f for i, f in self._flows.items() if self._table.named(i)}
            self._flows[session_id] = enrollment

    def _commit(self, session_id, enr, tx) -> dict[str, Any]:
        outcome = self._committer.run(tx)
        if outcome == "unknown":
            enr.stage, enr.transaction = "committing", tx
        return self._settle(session_id, enr, outcome)

    def _settle(self, session_id, enr, outcome: str) -> dict[str, Any]:
        """Tell the caller `done` after the rename, or that the outcome isn't known yet."""
        if outcome == "unknown":
            return {"result": "unknown"}
        self._flows.pop(session_id, None)
        live = self._table.named(session_id)
        if live is not None and enr.kind in ("bootstrap", "enroll"):
            # Decision 135. A completed enrollment stays known to the result call until the
            # session's own expiry. A removal is never retained.
            self._table.retain(session_id, enr.pending.credential_id, live.expires_at)
        if enr.kind == "bootstrap":
            self._table.move_record(session_id, "done")
        else:
            self._table.end_session(session_id)
        return {"result": "done", "registry_version": self._state.registry()["version"]}

    def _expect(self, enr: Enrollment, stage: str, purpose: str) -> None:
        if enr.stage != stage or enr.fields.get("purpose") != purpose:
            raise FlowRefused("state")

    def _advance(self, enr: Enrollment, stage: str, **values) -> None:
        enr.used |= {enr.fields["nonce"]}
        enr.fields = {}
        enr.stage = stage
        for name, value in values.items():
            setattr(enr, name, value)

    def _step(self, request: dict) -> str:
        step = request.get("step")
        if not isinstance(step, str) or step not in KINDS:
            raise FlowRefused("step")
        return step

    def _live(self, session_id: str, step: str | None, kind: str | None = None):
        live, enr = self._table.named(session_id), self._flows.get(session_id)
        if live is None or enr is None:
            raise FlowRefused("unknown")
        if (step is not None and enr.kind not in KINDS[step]) or (kind and enr.kind != kind):
            raise FlowRefused("kind")
        registry, _ = registry_view(self._state.registry())
        # Case 33. A session that is committing may still learn its outcome: another session's
        # step can have resolved its entry, which makes the registry non-empty.
        if enr.stage != "committing" and bool(registry.entries) == (enr.kind == "bootstrap"):
            raise FlowRefused("registry")
        return enr, live

    def _evidence(self, session_id: str, enr: Enrollment) -> dict[str, Any]:
        if enr.stage not in ("bound", "released", "committing") or enr.evidence is None:
            raise FlowRefused("state")
        return evidence_of(session_id, enr.pending, enr.evidence)

    def _groups(self) -> list[str]:
        credentials = self._state.registry()["credentials"]
        return sorted({c["claimed"]["group"] for c in credentials if "claimed" in c})
