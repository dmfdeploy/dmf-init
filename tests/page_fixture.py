"""The fixture that the page's Node tests read: bytes built by dmf-init's Python and by the test
authenticator, so the page's code runs against the service's side of each exchange.

Nothing here computes an expected value for G3 or G9. Those are literals in the Node tests.
The signed `bind` assertions come from `webauthn_support`, and the evidence is presented by
`evidence_of`, the function the service answers with.
"""

import hashlib
import json

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn_support import (
    BIND_RECIPIENT,
    CRED_ID,
    MESSAGES,
    ORIGIN,
    PK,
    POINT,
    RP_ID,
    SESSION,
    assertion,
    b64url,
    client_data,
    fields_of,
    header,
)

from dmf_init.approval.enrollment import Evidence, cose_key, evidence_of
from dmf_init.approval.fingerprint import fingerprint
from dmf_init.approval.session_message import encode
from dmf_init.approval.webauthn_types import PendingCredential

OTHER_KEY = ec.derive_private_key(int("11" * 32, 16), ec.SECP256R1())


def _evidence(response) -> dict:
    pending = PendingCredential(SESSION, CRED_ID, POINT, 0, 3, PK, BIND_RECIPIENT, 3)
    held = Evidence(fields_of("bind"), response.authenticator_data, response.client_data_json,
                    response.signature)
    return evidence_of(SESSION, pending, held)


def _other_signer():
    """A bind assertion over the right message, signed by a key the registry doesn't hold."""
    data, client = header(0x05, 1), client_data("webauthn.get", "bind")
    signature = OTHER_KEY.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
    return assertion("bind", raw_id=CRED_ID, signature=signature)


def build() -> dict:
    """Everything the Node tests need, as JSON-able values."""
    messages = {name: {"fields": fields_of(name), "bytes": encode(fields_of(name)).decode(),
                       "challenge": challenge} for name, (_, challenge) in MESSAGES.items()}
    return {
        "origin": ORIGIN, "rp_id": RP_ID, "session": SESSION, "version": 3,
        "messages": messages,
        "fingerprint": fingerprint(CRED_ID, POINT, SESSION),
        "cose_key": b64url(cose_key(POINT)),
        "evidence": {
            "ok": _evidence(assertion("bind", raw_id=CRED_ID)),
            "no_uv": _evidence(assertion("bind", raw_id=CRED_ID, flags=0x01)),
            "wrong_challenge": _evidence(assertion(
                "bind", raw_id=CRED_ID,
                client_json=client_data("webauthn.get", "enroll-approve"))),
            "other_signer": _evidence(_other_signer()),
        },
    }


def write(path) -> None:
    path.write_text(json.dumps(build()))
