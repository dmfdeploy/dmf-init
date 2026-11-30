"""The transaction of an enrollment or a removal, as the service runs it (G1).

`ApprovalState` (D3) holds the files, the lock and the recovery. This module turns its three
outcomes into the flow's: the entry is `written` and the change is `done`, the owner has given
no answer and the outcome is `unknown`, or the transaction is refused and `FlowRefused` leaves
the registry as it was. An unknown outcome keeps the transaction, and `resume` asks the state
to send the pending entry again before anything new starts (case 39).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .approve_flow import FlowRefused
from .state import ApprovalState
from .state_io import OutcomeUnknown, Refused

REASONS = {
    "bootstrap": "first enrollment, confirmed by the installer",
    "enroll": "enrollment approved by a registered passkey, which the entry doesn't name",
    "remove": "removal approved by another registered passkey, which the entry doesn't name",
}


@dataclass(frozen=True)
class Transaction:
    kind: str  # enroll or remove
    version: int  # the registry version it starts from
    credential_id: str  # the one added or removed, in base64url
    credential: dict | None = None  # enroll: the record to add, copy included
    approver_id: str = ""  # remove: the credential that approved
    fields: dict = field(default_factory=dict)  # the audit entry's own fields


class Committer:
    def __init__(self, state: ApprovalState) -> None:
        self._state = state

    def run(self, tx: Transaction) -> str:
        """Start the transaction. Returns `done` or `unknown`. Raises FlowRefused."""
        try:
            if tx.kind == "enroll":
                self._state.enroll(tx.version, tx.credential, tx.fields)
            else:
                self._state.remove(tx.version, tx.credential_id, tx.approver_id, tx.fields)
        except OutcomeUnknown:
            return "unknown"
        except Refused:
            raise FlowRefused("refused") from None
        return "done"

    def resume(self, tx: Transaction) -> str:
        """Send the pending entry again. Returns `done` or `unknown`. Raises FlowRefused.

        The state sends whatever entry is pending. It is `done` if the registry now holds the
        change, and refused if it doesn't: a pending entry of another session went first.
        """
        try:
            self._state.retry()
        except OutcomeUnknown:
            return "unknown"
        except Refused:
            raise FlowRefused("refused") from None
        held = tx.credential_id in {c["id"] for c in self._state.registry()["credentials"]}
        if held != (tx.kind == "enroll"):
            raise FlowRefused("refused")
        return "done"
