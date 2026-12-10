"""The `unseal` purpose: the values its message may hold."""

import pytest
from webauthn_support import BIND_RECIPIENT, EPOCH, NONCE, NOW, ORIGIN, RP_ID, SESSION

from dmf_init.approval import session_message
from dmf_init.approval.session_message import request_digest
from dmf_init.approval.webauthn_cbor import Refusal
from dmf_init.approval.webauthn_purpose import check_purpose
from dmf_init.approval.webauthn_types import Ceremony, Registry

FIELDS = {
    "v": 1, "purpose": "unseal", "session": SESSION, "epoch": EPOCH, "entry": "unseal",
    "policy_sha256": "0" * 64, "request_digest": request_digest("unseal", {}), "rp_id": RP_ID,
    "registry_version": 3, "recipient": BIND_RECIPIENT, "nonce": NONCE, "expires_at": NOW + 600,
}


def ctx(**changes) -> Ceremony:
    return Ceremony(fields={**FIELDS, **changes}, origin=ORIGIN, rp_id=RP_ID, now=NOW,
                    epoch=EPOCH, state="pending", registry=Registry(3, {}))


def test_the_purpose_is_one_the_message_allows_and_its_values_pass():
    session_message.encode(FIELDS)
    check_purpose(ctx())


@pytest.mark.parametrize("changes", [
    {"recipient": ""}, {"entry": "approve"}, {"policy_sha256": "1" * 64},
    {"request_digest": request_digest("approve", {})}, {"registry_version": 2},
])
def test_a_changed_value_is_refused_as_a_purpose_refusal(changes):
    with pytest.raises(Refusal) as refused:
        check_purpose(ctx(**changes))
    assert refused.value.code == "purpose"
