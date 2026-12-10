"""The service's call to the store, against a local HTTPS fake with a CA made at run time."""

import json
import os

import pytest
from store_support import FakeStore, make_ca, make_server_cert

from dmf_init.approval import store_client
from dmf_init.approval.store_client import StoreClient

HOST = "localhost"
SHARE = os.urandom(32).hex()


@pytest.fixture
def ca(tmp_path):
    return make_ca(tmp_path)


@pytest.fixture
def make(tmp_path, ca, monkeypatch):
    monkeypatch.setattr(store_client, "TIMEOUT_SECONDS", 0.5)
    stores = []

    def build(host=HOST, **kwargs):
        store = FakeStore(*make_server_cert(tmp_path, ca, host), **kwargs)
        stores.append(store)
        return store, StoreClient(f"https://{HOST}:{store.port}", str(ca[2]))

    yield build
    for store in stores:
        store.close()


def test_a_sealed_store_is_sent_the_share_once_and_read_again(make):
    store, client = make()
    assert client.unseal(SHARE) == "unsealed"
    assert [r[0] for r in store.requests] == ["GET", "PUT", "GET"]
    method, path, headers, body = store.puts()[0]
    assert (path, json.loads(body)) == ("/v1/sys/unseal", {"key": SHARE})
    assert not any(name.lower() in ("authorization", "x-vault-token") for name in headers)


def test_an_already_unsealed_store_is_sent_nothing(make):
    store, client = make(sealed=False)
    assert client.unseal(SHARE) == "already-unsealed"
    assert store.puts() == []


def test_a_threshold_above_one_is_refused_with_nothing_sent(make):
    store, client = make(threshold=3)
    assert client.unseal(SHARE) == "refused"
    assert store.puts() == []


def test_a_store_that_stays_sealed_after_an_answered_send_is_reported_sealed(make):
    store, client = make()
    store.put_status = 400
    assert client.unseal(SHARE) == "sealed"


def test_a_send_with_no_answer_and_a_sealed_store_is_unknown(make):
    store, client = make()
    store.hang_put, store.unseal_opens = 1.5, False
    assert client.unseal(SHARE) == "unknown"
    assert len(store.puts()) == 1  # one attempt, no retry


@pytest.mark.parametrize("override", [
    (200, (), b"not json"), (200, (), b'{"sealed": "yes", "t": 1}'), (200, (), b" " * 5000),
    (307, (("Location", "https://localhost:1/x"),), b""),
])
def test_a_missing_or_invalid_status_is_unknown_and_nothing_is_sent(make, override):
    store, client = make()
    store.status_override = override
    assert client.unseal(SHARE) == "unknown"
    assert store.puts() == []


def test_a_certificate_from_another_ca_or_for_another_name_is_unknown(make, tmp_path):
    other = make_ca(tmp_path, "other")
    store, _ = make()
    assert StoreClient(f"https://{HOST}:{store.port}", str(other[2])).unseal(SHARE) == "unknown"
    wrong, client = make(host="elsewhere.example")
    assert client.unseal(SHARE) == "unknown"
    assert store.puts() == wrong.puts() == [] and wrong.requests == []


def test_no_share_reaches_a_log_or_the_output_on_a_failure_path(make, caplog, capfd):
    store, client = make()
    store.hang_put, store.unseal_opens = 1.5, False
    caplog.set_level("DEBUG")
    assert client.unseal(SHARE) == "unknown"
    captured = capfd.readouterr()
    assert SHARE not in caplog.text + captured.out + captured.err
