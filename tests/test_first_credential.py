"""The encrypting side's four checks (G3), the first enrollment's link and the whole run (row D11,
part 1b). Expected values come from the build plan's vectors in the test harness and from
`hashlib` applied by hand."""

import base64
import copy
import hashlib
import json
import logging
import re
from pathlib import Path

import pytest
from approval_service_support import ok
from bootstrap_http_support import http_transport
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from enroll_support import COPY, Enroller, shown
from webauthn_support import CRED_ID, PK, b64url, cose_key, non_canonical, sign

from dmf_init.approval import bootstrap_client
from dmf_init.approval.bootstrap_client import BootstrapClient
from dmf_init.approval.copy_checks import CopyCheckRefused, check_first_credential
from dmf_init.approval.first_link import first_link

PAGE_NAME = "approve.dmf.example.com"
SOURCE = Path(__file__).parent.parent / "src" / "dmf_init"
MODULES = ("copy_checks", "bootstrap_client", "first_link")
IMPORTERS = (*MODULES, "first_step")  # the install step imports the three modules


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path, credential=None)
    yield harness
    harness.close()


@pytest.fixture
def client(h, tmp_path):
    token = tmp_path / "installer-token"
    token.write_text("installer\n")
    return BootstrapClient(http_transport(f"http://127.0.0.1:{h.internal_port}", token))


@pytest.fixture
def evidence(h):
    session = h.bootstrap()
    h.bound(session["session"], code=session["code"])
    return ok(h.credential_route(session["session"]))


def decoded(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def refused(evidence: dict, number: int, version: int = 0, reason: str = "") -> None:
    with pytest.raises(CopyCheckRefused, match=f"check {number} .*{re.escape(reason)}"):
        check_first_credential(evidence, version)


def signed_again(bind: dict, authenticator_data: bytes, client_data_json: bytes) -> None:
    """Put changed data into `bind` with a new signature, so the signature check still holds."""
    bind["authenticator_data"] = b64url(authenticator_data)
    bind["client_data_json"] = b64url(client_data_json)
    bind["signature"] = b64url(sign(authenticator_data, client_data_json))


def test_a_first_enrollment_through_the_client_and_the_checks(h, tmp_path):
    paths = []
    token = tmp_path / "installer-token"
    token.write_text("installer\n")
    real = http_transport(f"http://127.0.0.1:{h.internal_port}", token)

    def recording(route, body):
        paths.append(route)
        return real(route, body)

    client = BootstrapClient(recording)
    record = client.start()
    h.bound(record.session, code=record.code)
    answer = client.credential(record.session)
    assert check_first_credential(answer, 0) == (PK, CRED_ID)
    outcome = client.confirm(record.session, shown(CRED_ID, record.session), 0, COPY)
    assert (outcome.result, outcome.registry_version) == ("done", 1)
    assert h.registry()["credentials"][0]["copy"] == COPY
    assert paths == ["/v1/bootstrap", "/v1/bootstrap/credential", "/v1/bootstrap/confirm"]


def test_the_code_stays_out_of_records_output_and_texts(h, client, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    record = client.start()
    h.bound(record.session, code=record.code)
    texts = [repr(record), str(record), repr(client.credential(record.session))]
    outcome = client.confirm(record.session, shown(CRED_ID, record.session), 0, COPY)
    texts.append(repr(outcome))
    for call in (lambda: client.confirm(record.session, "x", 0, COPY),
                 lambda: client.credential("A" * 22)):
        with pytest.raises(bootstrap_client.BootstrapError) as error:
            call()
        texts += [str(error.value), repr(error.value)]
    out, err = capfd.readouterr()
    assert record.code not in "".join(texts) + caplog.text + out + err
    assert "code=" not in repr(record)


def test_a_key_changed_by_one_byte_or_cut_short_is_refused(evidence):  # check 1
    changed = copy.deepcopy(evidence)
    changed["pk"] = b64url(bytes([PK[0] ^ 1]) + PK[1:])
    refused(changed, 1)
    short = copy.deepcopy(evidence)
    short["pk"] = b64url(PK[:31])
    refused(short, 1)


def test_a_message_for_another_purpose_is_refused(evidence):  # check 2
    other = copy.deepcopy(evidence)
    other["bind"]["message"]["purpose"] = "register"
    refused(other, 2)


def test_a_digest_over_another_credential_id_is_refused(evidence):  # check 2
    other = copy.deepcopy(evidence)
    other["credential_id"] = b64url(bytes([CRED_ID[0] ^ 1]) + CRED_ID[1:])
    refused(other, 2)


WRONG_CHALLENGE_OR_UV = "the challenge or the user-verified flag is wrong"


def test_another_challenge_is_refused(evidence):  # check 3
    other = copy.deepcopy(evidence)
    bind = other["bind"]
    data = json.loads(decoded(bind["client_data_json"]))
    data["challenge"] = b64url(hashlib.sha256(b"another").digest())
    signed_again(bind, decoded(bind["authenticator_data"]), json.dumps(data).encode())
    refused(other, 3, reason=WRONG_CHALLENGE_OR_UV)


def test_a_cleared_user_verified_flag_is_refused(evidence):  # check 3, G6
    other = copy.deepcopy(evidence)
    bind = other["bind"]
    data = bytearray(decoded(bind["authenticator_data"]))
    data[32] &= ~0x04
    signed_again(bind, bytes(data), decoded(bind["client_data_json"]))
    refused(other, 3, reason=WRONG_CHALLENGE_OR_UV)


def test_a_signature_changed_by_one_byte_is_refused(evidence):  # check 3
    other = copy.deepcopy(evidence)
    signature = bytearray(decoded(other["bind"]["signature"]))
    signature[-1] ^= 1
    other["bind"]["signature"] = b64url(bytes(signature))
    refused(other, 3, reason="the signature doesn't verify")


def test_a_cose_key_other_than_the_public_key_is_refused(evidence):  # check 3
    other = copy.deepcopy(evidence)
    key = ec.derive_private_key(0x0FEDCBA987654321 * 4, ec.SECP256R1())
    numbers = key.public_key().public_numbers()
    other["cose_key"] = b64url(cose_key(x=numbers.x.to_bytes(32, "big"),
                                        y=numbers.y.to_bytes(32, "big")))
    bind = other["bind"]
    signed = decoded(bind["authenticator_data"]) + hashlib.sha256(
        decoded(bind["client_data_json"])).digest()
    bind["signature"] = b64url(key.sign(signed, ec.ECDSA(hashes.SHA256())))
    refused(other, 3, reason="the COSE key isn't the public key")


def test_a_version_other_than_the_one_for_confirm_is_refused(evidence):  # check 4
    refused(evidence, 4, version=1)
    other = copy.deepcopy(evidence)
    other["registry_version"] += 1
    refused(other, 4)


BASE64_FIELDS = (("pk",), ("credential_id",), ("public_key",), ("cose_key",),
                 ("bind", "authenticator_data"), ("bind", "client_data_json"),
                 ("bind", "signature"))
MALFORMED = [(("bind",), value) for value in (None, "x", [])]
MALFORMED += [(("bind", "message"), value) for value in (None, "x")]
MALFORMED += [(("bind", name), ...) for name in ("message", "authenticator_data",
                                                  "client_data_json", "signature")]
for path in BASE64_FIELDS:
    MALFORMED += [(path, None), (path, 7), (path, "AAAAA"), (path, "\u00e9AAA")]
MALFORMED += [(("credential_id",), b64url(CRED_ID) + "!!"),
              (("credential_id",), non_canonical(b64url(CRED_ID)))]


def with_value(evidence: dict, path: tuple, value) -> dict:
    """Return a copy of `evidence` with the value at `path` replaced, or removed if `...`."""
    other = copy.deepcopy(evidence)
    node = other
    for key in path[:-1]:
        node = node[key]
    if value is ...:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return other


@pytest.mark.parametrize("path, value", MALFORMED, ids=lambda case: repr(case))
def test_unreadable_evidence_is_one_fixed_refusal_and_returns_nothing(evidence, path, value):
    result = []
    with pytest.raises(CopyCheckRefused) as error:
        result.append(check_first_credential(with_value(evidence, path, value), 0))
    assert result == []  # the call raised, so nothing came back
    assert str(error.value) == "the first credential's evidence can't be read"
    assert error.value.__cause__ is None
    assert error.value.__suppress_context__ is True


def test_a_list_for_the_registry_version_is_refused_at_check_4(evidence):
    other = copy.deepcopy(evidence)
    other["registry_version"] = [0]
    refused(other, 4, reason="the registry version isn't the one that confirm will send")


def test_the_link_is_the_page_name_the_session_and_first(h):
    record = h.bootstrap()
    link = first_link(PAGE_NAME, record["session"])
    assert link == f"https://{PAGE_NAME}/#{record['session']}.first"
    assert record["code"] not in link


@pytest.mark.parametrize("session", ["A" * 21, "A" * 23, "A" * 21 + "!", "A" * 21 + "="])
def test_a_session_id_of_another_form_is_refused_with_fixed_text(session):
    with pytest.raises(ValueError, match=re.escape("isn't 22 base64url characters")) as error:
        first_link(PAGE_NAME, session)
    assert session not in str(error.value)


def test_only_the_install_step_and_tests_import_the_new_modules():
    for name in MODULES:
        assert (SOURCE / "approval" / f"{name}.py").exists()
    others = [p for p in SOURCE.rglob("*.py") if p.stem not in IMPORTERS]
    assert [p for p in others if any(name in p.read_text() for name in MODULES)] == []
