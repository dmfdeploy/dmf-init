"""The message of each enrollment step and the ceremony that the verifier checks it in.

The service builds every field from its own state (G11, "Session message (D1)"), and the
verifier recomputes the message at `finish`. A value from the client is only compared.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .approve_flow import FlowRefused, Site, b64url
from .enrollment import Enrollment
from .session_message import SessionMessageRefused, challenge, encode
from .webauthn_purpose import ZERO_POLICY
from .webauthn_types import Ceremony, Registry


@dataclass(frozen=True)
class Step:
    """What distinguishes one purpose's message: G11's row."""

    purpose: str  # also the `entry`
    version: int  # `registry_version`
    digest: str  # `request_digest`
    recipient: str = ""


class Messenger:
    def __init__(self, site: Site) -> None:
        self.site = site
        self.epoch = b64url(site.random(16))  # a session of an earlier start has another epoch

    def offer(self, enr: Enrollment, session_id: str, expires_at: float, step: Step) -> dict:
        """Build the step's message, keep it for `finish`, and return what the page signs."""
        fields: dict[str, Any] = {
            "v": 1, "purpose": step.purpose, "session": session_id, "epoch": self.epoch,
            "entry": step.purpose, "policy_sha256": ZERO_POLICY, "request_digest": step.digest,
            "rp_id": self.site.rp_id, "registry_version": step.version,
            "recipient": step.recipient, "nonce": b64url(self.site.random(16)),
            "expires_at": int(expires_at),
        }
        try:
            digest = challenge(encode(fields))
        except SessionMessageRefused:
            raise FlowRefused("message") from None
        enr.fields = fields
        return {"message": fields, "challenge": b64url(digest)}

    def again(self, enr: Enrollment) -> dict:
        """The message already offered for the step, as it was. It has one nonce."""
        digest = challenge(encode(enr.fields))
        return {"message": enr.fields, "challenge": b64url(digest)}

    def ceremony(self, enr: Enrollment, state: str, registry: Registry) -> Ceremony:
        return Ceremony(
            fields=enr.fields, origin=self.site.origin, rp_id=self.site.rp_id,
            now=int(self.site.clock()), epoch=self.epoch, state=state, registry=registry,
            used_nonces=enr.used, options=enr.options, pending=enr.pending, removing=enr.removing,
        )
