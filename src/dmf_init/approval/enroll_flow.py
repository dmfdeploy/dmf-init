"""Enrollment and removal on the server (D7): `register`, `bind`, `enroll-approve`,
`remove-approve` and the first enrollment's confirmation.

The rules come from these sections of the build plan:
- "Transaction protocol (G1)": the registry and a copy change in one transaction, and its audit
  entry is the commit point (`enroll_commit`). The last passkey is never removed.
- "Purpose semantics (G11)": the message of each purpose. The service builds every field, and
  the verifier (D4) recomputes the message.
- "Copy design (G3)": the server checks a copy's layout, its length and the registry version,
  and presents a pending credential's values as `bind` fixed them. A second `register`, `bind`
  or `pk` never replaces them. The later comparison of the fingerprint (decision 109) is made
  by the two pages, and the server does no check of it.
- "First enrollment (decision 98)" and "Bootstrap confidentiality (G9)": the one-time code is
  held in memory, compared in constant time and never written anywhere. Ten wrong codes burn
  the record. The confirmation must carry the fingerprint of the credential presented.
- "The result call (decision 124)": `result` answers whether the session's credential is in the
  registry at that call, for a live session and for one retained after its commit (decision 135).
- "Limits and the uniform refusal (G4)": a refusal raises `FlowRefused` with a fixed word that
  holds nothing from the client. A wrong code is a step 5 failure.

"Removal's listing step (decision 113)": a removal's first `begin` has no `credential` and
answers with the passkeys to choose from, once. The second `begin` must follow it at the same
registry version.

A signature counter isn't stored: the record doesn't say that an `enroll-approve` or
`remove-approve` assertion's counter is kept in the transaction, so a new credential starts at 0.
"""

from __future__ import annotations

import hmac
import secrets
import time
from dataclasses import replace
from typing import Any

from .approve_flow import (
    FlowRefused,
    b64url,
    parse_assertion,
    registry_view,
    short_code,
    unb64url,
)
from .enroll_commit import REASONS, Transaction
from .enroll_core import FlowCore
from .enroll_messages import Step
from .enrollment import (
    Enrollment,
    Evidence,
    Release,
    check_copy,
    check_label,
    check_secret,
    claimed_group,
    label_in_use,
    only,
    parse_registration,
    passkey_list,
)
from .fingerprint import fingerprint
from .session_message import request_digest
from .webauthn_cbor import Refusal
from .webauthn_purpose import PK_BYTES, credential_digest, key_digest
from .webauthn_verify import verify_assertion, verify_bind, verify_registration

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
CODE_LENGTH = 8
BASE = {"session", "step"}
RESULT_STAGES = ("bound", "released", "committing")


class EnrollFlow(FlowCore):
    # ---- creating a session ----

    def create(self, kind: str) -> dict[str, Any]:
        """Start a later enrollment or a removal for the console. It changes nothing by itself."""
        registry, _ = registry_view(self._state.registry())
        if not registry.entries:
            raise FlowRefused("registry")
        session = self._table.create_session(registry.version)
        self._add(session.id, Enrollment(kind))
        return {"session": session.id, "code": short_code(session.id),
                "expires_at": int(session.expires_at)}

    def create_bootstrap(self) -> dict[str, Any]:
        """Start a first enrollment for the installer. The code leaves only in this answer."""
        registry, _ = registry_view(self._state.registry())
        if registry.entries:
            raise FlowRefused("registry")
        record = self._table.create_record()
        code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
        self._add(record.id, Enrollment("bootstrap", code=code))
        return {"session": record.id, "code": code, "expires_at": int(record.expires_at)}

    # ---- the page's calls ----

    def begin(self, session_id: str, request: dict) -> dict[str, Any]:
        step = self._step(request)
        with self._lock:
            enr, live = self._live(session_id, step)
            return getattr(self, "_begin_" + step.replace("-", "_"))(session_id, enr, live, request)

    def finish(self, session_id: str, request: dict) -> dict[str, Any]:
        step = self._step(request)
        with self._lock:
            enr, live = self._live(session_id, step)
            if enr.stage == "committing":  # an unknown outcome: send again, take nothing new
                self._check_retry(enr, step, request)
                return self._settle(session_id, enr, self._committer.resume(enr.transaction))
            run = getattr(self, "_finish_" + step.replace("-", "_"))
            return run(session_id, enr, live, request)

    @staticmethod
    def _check_retry(enr: Enrollment, step: str, request: dict) -> None:
        """Case 54, case 18: a retry at `committing` is the step that started the commit, with
        that step's strict key set. A first enrollment retries through `confirm` only."""
        if step == "enroll-approve":  # the second request's shape and secret
            only(request, BASE | {"registry_version", "copy", "secret"}, {"group"})
            check_secret(enr.secret, request["secret"])
        elif step == "remove-approve":
            only(request, BASE | {"response"})
        else:
            raise FlowRefused("state")

    def credential(self, session_id: str, request: dict) -> dict[str, Any]:
        """The pending credential's values, as `bind` fixed them. The same on every call."""
        only(request, {"session"})
        with self._lock:
            enr, _ = self._live(session_id, None)
            return self._evidence(session_id, enr)

    def result(self, session_id: str, request: dict) -> dict[str, Any]:
        """The result call (decision 124): is this session's credential in the registry now?

        The registry is read once at each call and the answer is never kept. `done` needs the
        credential in that read. A live session in `bound`, `released` or `committing` answers
        `not-yet` while it isn't there. A retained session never does: a credential that is gone
        after the commit gets the refusal. Case 33's registry check doesn't apply, so this
        doesn't use `_live`. The answer holds one word and nothing of the registry.
        """
        only(request, {"session", "credential"})
        sent = unb64url(request["credential"], "credential")
        with self._lock:
            enr = self._flows.get(session_id)
            live = self._table.named(session_id) is not None and enr is not None
            if live:
                if enr.kind not in ("bootstrap", "enroll"):
                    raise FlowRefused("kind")
                if enr.stage not in RESULT_STAGES:
                    raise FlowRefused("state")
                expected = enr.pending.credential_id
            else:
                kept = self._table.retained(session_id)
                if kept is None:
                    raise FlowRefused("unknown")
                expected = kept.credential_id
            if not hmac.compare_digest(sent, expected):
                raise FlowRefused("credential")
            registry, _ = registry_view(self._state.registry())
            if sent in registry.entries:
                return {"result": "done"}
            if not live:
                raise FlowRefused("credential")
            return {"result": "not-yet"}

    def bootstrap_result(self, session_id: str) -> dict[str, Any]:
        """The installer's result question (decision 154, row D7f): has this enrollment finished?

        `done` means the registry holds the session's credential at this call. A live first
        enrollment answers `pending` in every stage until then. A live session of another kind,
        an unknown session and a retained one whose credential has left the registry get
        `FlowRefused("unknown")`. The registry is read once at each call and nothing is kept.
        This doesn't use `_live`, which refuses a session that is no longer live, so a finished and
        retained first enrollment would get a refusal instead of `done`. A retained entry holds no
        kind, so a retained later enrollment answers `done` here.
        """
        with self._lock:
            enr = self._flows.get(session_id)
            live = self._table.named(session_id) is not None and enr is not None
            if live and enr.kind != "bootstrap":
                raise FlowRefused("unknown")
            if live:
                expected = enr.pending.credential_id if enr.pending is not None else None
            else:
                kept = self._table.retained(session_id)
                expected = kept.credential_id if kept is not None else None
            registry, _ = registry_view(self._state.registry())
            if expected is not None and expected in registry.entries:
                return {"result": "done"}
            if live:
                return {"result": "pending"}
            raise FlowRefused("unknown")

    # ---- the installer's calls ----

    def evidence(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            enr, _ = self._live(session_id, None, kind="bootstrap")
            return self._evidence(session_id, enr)

    def confirm(self, session_id: str, request: dict) -> dict[str, Any]:
        """Run the first enrollment's transaction if the fingerprint and the copy are right."""
        only(request, {"session", "fingerprint", "registry_version", "copy"}, {"group"})
        with self._lock:
            enr, _ = self._live(session_id, None, kind="bootstrap")
            if enr.stage == "committing":
                return self._settle(session_id, enr, self._committer.resume(enr.transaction))
            if enr.stage != "bound" or enr.pending is None:
                raise FlowRefused("state")
            pending = enr.pending
            shown = fingerprint(pending.credential_id, pending.public_key, session_id)
            sent = request["fingerprint"]
            if not (isinstance(sent, str) and sent.isascii()
                    and hmac.compare_digest(sent.encode(), shown.encode())):
                raise FlowRefused("fingerprint")
            registry, _ = registry_view(self._state.registry())
            return self._enroll(session_id, enr, registry, request)

    def first_passkey(self) -> str:
        """Send a pending entry once, then say if the registry holds a passkey: `enrolled`,
        `pending` (none, and an entry still has no answer) or `none`."""
        with self._lock:
            self._committer.settle()
            registry, _ = registry_view(self._state.registry())
            if registry.entries:
                return "enrolled"
            return "pending" if self._state.pending else "none"

    # ---- the steps ----

    def _begin_register(self, session_id, enr, live, request) -> dict[str, Any]:
        only(request, BASE | {"label"}, {"code"} if enr.kind == "bootstrap" else set())
        if enr.stage != "new":  # the code admits one registration, and later calls are refused
            raise FlowRefused("state")
        if enr.kind == "bootstrap":
            self._check_code(session_id, enr, request.get("code"))
        label = check_label(request["label"])
        stored = self._state.registry()
        registry, _ = registry_view(stored)
        if label_in_use(label, stored["credentials"]):
            # Decision 147 item 2: the last check, before the message is built, so the session
            # stays as it was. The answer counts as no failure. A counted one would go here.
            return {"label": "in-use"}
        if enr.fields:  # every device that holds the code signs the one message
            answer = self._messages.again(enr)
        else:
            step = Step("register", registry.version, request_digest("register", {}))
            answer = self._messages.offer(enr, session_id, live.expires_at, step)
        if enr.kind == "enroll":
            # Decision 134. A register `begin` that passes its checks on a live later-enrollment
            # session names the credential IDs that the registry holds at this call, for the
            # browser to exclude. The list sits beside `message`, is rebuilt at every call, is
            # never stored or logged, and holds no label, date or count field.
            answer["exclude"] = sorted(b64url(i) for i in registry.entries)
        return answer

    def _finish_register(self, session_id, enr, live, request) -> dict[str, Any]:
        only(request, BASE | {"response", "label"})
        self._expect(enr, "new", "register")
        label = check_label(request["label"])
        stored = self._state.registry()
        if label_in_use(label, stored["credentials"]):
            raise FlowRefused("label")
        response = parse_registration(request["response"])
        registry, _ = registry_view(stored)
        try:
            pending = verify_registration(self._messages.ceremony(enr, "open", registry), response)
        except Refusal as refusal:
            raise FlowRefused(refusal.code) from None
        if enr.kind == "bootstrap" and not self._table.move_record(session_id, "pending-confirm"):
            raise FlowRefused("state")
        self._advance(enr, "registered", pending=replace(pending, label=label))
        return {"result": "registered"}

    def _begin_bind(self, session_id, enr, live, request) -> dict[str, Any]:
        only(request, BASE | {"pk"})
        if enr.stage != "registered" or enr.fields:  # `pk` is stored once and never replaced
            raise FlowRefused("state")
        pk = unb64url(request["pk"], "key")
        if len(pk) != PK_BYTES:
            raise FlowRefused("key")
        pending = replace(enr.pending, pk=pk)
        enr.pending = pending
        digest = credential_digest("bind", pending.credential_id)
        step = Step("bind", pending.registry_version, digest, key_digest(pk))
        return self._messages.offer(enr, session_id, live.expires_at, step)

    def _finish_bind(self, session_id, enr, live, request) -> dict[str, Any]:
        only(request, BASE | {"response"})
        self._expect(enr, "registered", "bind")
        response = parse_assertion(request["response"])
        registry, _ = registry_view(self._state.registry())
        ctx = self._messages.ceremony(enr, "open", registry)
        try:
            bound = verify_bind(ctx, response)
        except Refusal as refusal:
            raise FlowRefused(refusal.code) from None
        evidence = Evidence(dict(enr.fields), response.authenticator_data,
                            response.client_data_json, response.signature)
        self._advance(enr, "bound", pending=bound, evidence=evidence)
        return {"result": "bound"}

    def _begin_enroll_approve(self, session_id, enr, live, request) -> dict[str, Any]:
        only(request, BASE)
        pending = enr.pending
        if enr.stage != "bound" or enr.fields:
            raise FlowRefused("state")
        registry, _ = registry_view(self._state.registry())
        if registry.version != pending.bind_version:  # the copy would be made against another
            raise FlowRefused("registry")
        digest = credential_digest("enroll-approve", pending.credential_id)
        enr.options = frozenset(registry.entries)
        step = Step("enroll-approve", registry.version, digest, pending.bind_recipient)
        answer = self._messages.offer(enr, session_id, live.expires_at, step)
        answer["options"] = sorted(b64url(i) for i in enr.options)
        answer["groups"] = self._groups()
        return answer

    def _finish_enroll_approve(self, session_id, enr, live, request) -> dict[str, Any]:
        """The first request releases the approver's own copy. The stage picks the shape."""
        if enr.stage == "released":
            return self._finish_enroll_copy(session_id, enr, request)
        only(request, BASE | {"response"})
        self._expect(enr, "bound", "enroll-approve")
        response = parse_assertion(request["response"])
        registry, copies = registry_view(self._state.registry())
        ctx = self._messages.ceremony(enr, "pending", registry)
        try:
            verified = verify_assertion(ctx, response)
        except Refusal as refusal:
            raise FlowRefused(refusal.code) from None
        copy = copies.get(verified.credential_id)
        if copy is None:  # a registered credential with no stored copy (case 7)
            self._flows.pop(session_id, None)
            self._table.end_session(session_id)
            raise FlowRefused("no-copy")
        release = Release(verified.credential_id, registry.version, secrets.token_bytes(32))
        self._advance(enr, "released", release=release, secret=release.secret)
        return {"result": "released", "copy": copy, "secret": b64url(release.secret)}

    def _finish_enroll_copy(self, session_id, enr, request) -> dict[str, Any]:
        """The second request posts the new copy, at the release's version and with its secret.
        A retry needs the secret too, because a retry is a client request."""
        only(request, BASE | {"registry_version", "copy", "secret"}, {"group"})
        check_secret(enr.secret, request["secret"])  # a wrong secret changes nothing
        release = enr.release
        if release is None:
            raise FlowRefused("secret")
        enr.release = None  # the secret is spent here, under the flow lock that `finish` holds
        registry, _ = registry_view(self._state.registry())
        versions = {registry.version, release.version, enr.pending.bind_version,
                    request["registry_version"]}
        if len(versions) != 1:  # the registry changed since the release (case 24)
            raise FlowRefused("registry")
        return self._enroll(session_id, enr, registry, request)

    def _begin_remove_approve(self, session_id, enr, live, request) -> dict[str, Any]:
        only(request, BASE, {"credential"})
        if enr.stage != "new" or enr.fields:
            raise FlowRefused("state")
        stored = self._state.registry()  # one read: the version and the list belong together
        registry, _ = registry_view(stored)
        if "credential" not in request:  # the listing step answers once and builds no message
            if enr.listed is not None:
                raise FlowRefused("state")
            enr.listed = registry.version
            return {"passkeys": passkey_list(stored["credentials"])}
        if enr.listed != registry.version:  # no list was shown, or the one shown is out of date
            raise FlowRefused("registry")
        removing = unb64url(request["credential"], "credential")
        if removing not in registry.entries:
            raise FlowRefused("credential")
        enr.removing, enr.options = removing, frozenset(registry.entries)
        digest = credential_digest("remove-approve", removing)
        step = Step("remove-approve", registry.version, digest)
        answer = self._messages.offer(enr, session_id, live.expires_at, step)
        answer["options"] = sorted(b64url(i) for i in enr.options)
        return answer

    def _finish_remove_approve(self, session_id, enr, live, request) -> dict[str, Any]:
        only(request, BASE | {"response"})
        self._expect(enr, "new", "remove-approve")
        response = parse_assertion(request["response"])
        registry, _ = registry_view(self._state.registry())
        ctx = self._messages.ceremony(enr, "pending", registry)
        try:
            verified = verify_assertion(ctx, response)
        except Refusal as refusal:
            raise FlowRefused(refusal.code) from None
        tx = Transaction("remove", registry.version, b64url(enr.removing),
                         approver_id=b64url(verified.credential_id),
                         fields={"reason": REASONS["remove"]})
        return self._commit(session_id, enr, tx)

    # ---- shared pieces ----

    def _enroll(self, session_id, enr, registry, request) -> dict[str, Any]:
        """Build the one credential's record and run the transaction (G1)."""
        pending = enr.pending
        version = request["registry_version"]
        if type(version) is not int or registry.version != pending.bind_version:
            raise FlowRefused("registry")
        copy = check_copy(request["copy"])
        claimed = claimed_group(request.get("group"), self._state.registry()["credentials"])
        extra = {"claimed": claimed} if claimed else {}
        credential = {"id": b64url(pending.credential_id), "public_key": b64url(pending.public_key),
                      "counter": 0, "copy": copy, "label": pending.label,
                      "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._table.now())),
                      **extra}
        tx = Transaction("enroll", version, credential["id"], credential,
                         fields={"reason": REASONS[enr.kind], **extra})
        return self._commit(session_id, enr, tx)

    def _check_code(self, session_id: str, enr: Enrollment, sent: object) -> None:
        """A wrong code counts toward the ten that burn the record. The code is never echoed."""
        if not (isinstance(sent, str) and sent.isascii()
                and hmac.compare_digest(sent.encode(), enr.code.encode())):
            self._table.wrong_code(session_id)
            raise FlowRefused("code")
