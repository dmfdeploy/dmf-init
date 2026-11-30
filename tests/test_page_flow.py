"""The page's flows against the real service, over the public listener (D8).

Node runs the page's code (`tests/page/e2e/run.mjs`) with a fake authenticator, and the service
is the one D6 and D7 built. The service verifies every registration and assertion the page
makes. The expected fingerprints come from dmf-init's rule (`fingerprint()`) applied to what the
service stored, so the page's rule and the service's meet on real bytes.
"""

import base64
import hashlib
import json
import logging
import shutil
import subprocess
from pathlib import Path

import pytest
from approval_service_support import ok
from enroll_support import Enroller
from webauthn_support import APPROVER_ID, KEY, ORIGIN, RP_ID, b64url

from dmf_init.approval.fingerprint import fingerprint
from dmf_init.approval.public_http import PAGE_DIR

RUNNER = Path(__file__).parent / "page" / "e2e" / "run.mjs"
G3_SALT = bytes.fromhex("e4b1e6a500302bdea76788106e6de0e29359819782b82a30404b52983f5aaa17")


def jwk_of(key) -> dict:
    numbers = key.private_numbers()
    point = numbers.public_numbers
    return {"kty": "EC", "crv": "P-256", "d": b64url(numbers.private_value.to_bytes(32, "big")),
            "x": b64url(point.x.to_bytes(32, "big")), "y": b64url(point.y.to_bytes(32, "big"))}


def page(h, tmp_path, session, role="new", **config) -> dict:
    assert shutil.which("node"), "Node 22.12 or later is required"
    path = tmp_path / f"{role}-{len(list(tmp_path.glob('*.json')))}.json"
    path.write_text(json.dumps({"base": f"http://127.0.0.1:{h.public_port}", "session": session,
                                "role": role, "origin": ORIGIN, "rpId": RP_ID, **config}))
    run = subprocess.run(["node", str(RUNNER), str(path)], capture_output=True, text=True,
                         timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


@pytest.fixture
def empty(tmp_path):
    harness = Enroller(tmp_path / "svc", credential=None)
    yield harness
    harness.close()


@pytest.fixture
def later(tmp_path):
    harness = Enroller(tmp_path / "svc")
    yield harness
    harness.close()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def stored(h, session) -> tuple[dict, str]:
    """The evidence the service presents, and dmf-init's fingerprint of that credential."""
    evidence = ok(h.credential_route(session))
    text = fingerprint(unb64(evidence["credential_id"]), unb64(evidence["public_key"]), session)
    return evidence, text


def test_a_first_enrollment_is_confirmed_with_the_pages_fingerprint(empty, tmp_path):
    record = empty.bootstrap()
    result = page(empty, tmp_path, record["session"], code=record["code"])
    _, expected = stored(empty, record["session"])
    assert result["fingerprint"] == expected
    status, answer = empty.confirm(record["session"], result["fingerprint"])
    assert (status, answer["result"]) == (200, "done")  # the service accepts the page's text


def test_a_wrong_code_ends_with_the_link_message_and_registers_nothing(empty, tmp_path):
    record = empty.bootstrap()
    assert page(empty, tmp_path, record["session"], code="AAAAAAAA")["error"] == "refused"
    assert not empty.enrolled_ids()
    assert page(empty, tmp_path, record["session"], code=record["code"])["fingerprint"]


def test_a_later_enrollment_runs_to_the_parked_copy_on_real_bytes(later, tmp_path):
    session = later.later()
    fresh = page(later, tmp_path, session)
    evidence, expected = stored(later, session)
    assert fresh["fingerprint"] == expected  # the page's own computation
    enrolled = page(later, tmp_path, session, role="enrolled", credentialId=b64url(APPROVER_ID),
                    jwk=jwk_of(KEY))
    assert enrolled == {"error": "parked", "shown": expected}
    assert later.enrolled_ids() == [b64url(APPROVER_ID)]  # nothing was added
    assert evidence["registry_version"] == later.registry()["version"]


def test_a_second_device_on_a_used_link_gets_the_link_message(later, tmp_path):
    session = later.later()
    page(later, tmp_path, session)
    second = page(later, tmp_path, session)
    assert second["error"] == "refused"


def test_no_secret_reaches_a_log_over_a_full_enrollment(empty, tmp_path, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    record = empty.bootstrap()
    result = page(empty, tmp_path, record["session"], code=record["code"],
                  registrationPrf="enabled")
    evidence, _ = stored(empty, record["session"])
    prf = hashlib.sha256(b"prf" + unb64(evidence["credential_id"]) + G3_SALT).digest()
    empty.confirm(record["session"], result["fingerprint"])
    seen = capfd.readouterr()
    logged = seen.out + seen.err + caplog.text
    secrets = [record["code"], record["session"], prf.hex(), b64url(prf)]
    for secret in secrets:
        assert secret not in logged, secret[:6]
    assert (PAGE_DIR / "index.html").is_file()
