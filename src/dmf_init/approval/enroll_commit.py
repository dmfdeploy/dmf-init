"""The transaction of an enrollment or a removal, as the service runs it (G1).

`ApprovalState` (D3) holds the files, the lock and the recovery. This module turns its three
outcomes into the flow's: the entry is `written` and the change is `done`, the owner has given
no answer and the outcome is `unknown`, or the transaction is refused and `FlowRefused` leaves
the registry as it was. An unknown outcome keeps the transaction. `run` and `resume` both send
the pending entry again before anything new starts (case 39), so a session never starts its own
entry while another session's entry has no answer.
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


@dataclass
class Transaction:
    kind: str  # enroll or remove
    version: int  # the registry version it starts from
    credential_id: str  # the one added or removed, in base64url
    credential: dict | None = None  # enroll: the record to add, copy included
    approver_id: str = ""  # remove: the credential that approved
    fields: dict = field(default_factory=dict)  # the audit entry's own fields
    written: bool = False  # this transaction's own entry was sent to the owner


class Committer:
    def __init__(self, state: ApprovalState) -> None:
        self._state = state

    def run(self, tx: Transaction) -> str:
        """Start the transaction. Returns `done` or `unknown`. Raises FlowRefused.

        A pending entry, whoever's it is, is resolved first. With no answer to it the result is
        `unknown` and this transaction is not written. The registry's version then decides: if
        the pending entry changed the registry, this transaction starts from an old version and
        is refused.
        """
        try:
            self._state.retry()
        except OutcomeUnknown:
            return "unknown"
        except Refused:
            pass  # the other entry is gone and the registry is as it was
        tx.written = True
        try:
            if tx.kind == "enroll":
                self._state.enroll(tx.version, tx.credential, tx.fields)
            else:
                self._state.remove(tx.version, tx.credential_id, tx.approver_id, tx.fields)
        except OutcomeUnknown:
            return "unknown"
        except Refused:
            tx.written = False
            raise FlowRefused("refused") from None
        return "done"

    def resume(self, tx: Transaction) -> str:
        """Try again. Returns `done` or `unknown`. Raises FlowRefused.

        A transaction that was never written runs again from the start, so a changed version
        refuses it. A written one sends the pending entry again. It is `done` if the registry
        now holds the change, and refused if it doesn't.
        """
        if not tx.written:
            return self.run(tx)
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
