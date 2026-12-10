"""The installer's inner package: the share, the create-once key Secret and the double seal.

The cluster is a fake that runs the `kubectl` calls the module sends. Every share and key is
made at run time.
"""

import base64
import json
import os
import subprocess
import threading
from types import SimpleNamespace

import pytest

from dmf_init.approval import unseal_key
from dmf_init.approval.inner_seal import open_inner
from dmf_init.approval.unseal_key import NO_KEY, NO_SHARE, InnerRefused, first_copy_inner

NOT_FOUND = 'Error from server (NotFound): secrets "approval-unseal-key" not found'
EXISTS = 'Error from server (AlreadyExists): secrets "approval-unseal-key" already exists'


class Cluster:
    """A fake node. `lose` names a call whose answer is lost after it took effect."""

    def __init__(self, lose=(), refuse_create=False) -> None:
        self.secret: bytes | None = None
        self.calls: list[list[str]] = []
        self.stdin: list[str] = []
        self.lose, self.refuse_create = set(lose), refuse_create
        self.lock = threading.Lock()

    def __call__(self, argv, input_text=None, timeout=None):
        verb = argv[len(unseal_key.KUBECTL)]
        self.calls.append(argv)
        self.stdin.append(input_text or "")
        with self.lock:
            done = getattr(self, verb)(input_text)
        if verb in self.lose:
            raise subprocess.TimeoutExpired("ssh", 1)
        return done

    def create(self, input_text):
        if self.refuse_create:
            return SimpleNamespace(returncode=1, stdout="", stderr="Error: forbidden")
        if self.secret is not None:
            return SimpleNamespace(returncode=1, stdout="", stderr=EXISTS)
        data = json.loads(input_text)["data"]["private-key"]
        self.secret = base64.b64decode(data)
        return SimpleNamespace(returncode=0, stdout="secret/approval-unseal-key created",
                               stderr="")

    def get(self, input_text):
        if self.secret is None:
            return SimpleNamespace(returncode=1, stdout="", stderr=NOT_FOUND)
        return SimpleNamespace(returncode=0, stdout=base64.b64encode(self.secret).decode(),
                               stderr="")


@pytest.fixture
def keys(tmp_path):
    share = os.urandom(32).hex()
    path = tmp_path / "openbao-keys.json"
    path.write_text(json.dumps({"unseal_keys_hex": [share], "root_token": "x"}))
    return path, share


def test_the_share_is_sealed_to_a_key_that_is_created_once_with_create_only(keys):
    path, share = keys
    cluster = Cluster()
    package = first_copy_inner(cluster, path, True)
    assert open_inner(cluster.secret, package) == share.encode()
    verbs = [argv[len(unseal_key.KUBECTL)] for argv in cluster.calls]
    assert verbs == ["create"]


def test_two_installers_end_with_the_same_key(keys):
    path, share = keys
    cluster, packages = Cluster(), []

    def install():
        packages.append(first_copy_inner(cluster, path, True))

    threads = [threading.Thread(target=install) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert [open_inner(cluster.secret, p) for p in packages] == [share.encode()] * 2


@pytest.mark.parametrize("lose", [(), ("create",)])
def test_an_existing_key_or_a_lost_create_answer_leaves_the_stored_key_as_the_one_used(keys, lose):
    path, share = keys
    cluster = Cluster(lose=lose)
    kept = cluster.secret = None if lose else os.urandom(32)
    package = first_copy_inner(cluster, path, True)
    assert open_inner(cluster.secret, package) == share.encode()
    assert kept is None or cluster.secret == kept  # an existing key is never replaced


@pytest.mark.parametrize("bad", ["missing", "garbled", "short", "error"])
def test_an_unknown_create_followed_by_no_usable_key_fails_closed(keys, bad):
    path, _ = keys

    class Silent(Cluster):
        def create(self, input_text):  # the create's answer is lost and nothing took effect
            raise subprocess.TimeoutExpired("ssh", 1)

        def get(self, input_text):
            answers = {"missing": (1, "", NOT_FOUND), "garbled": (0, "!!!", ""),
                       "short": (0, base64.b64encode(b"x" * 5).decode(), ""),
                       "error": (1, "", "boom")}
            code, out, err = answers[bad]
            return SimpleNamespace(returncode=code, stdout=out, stderr=err)

    with pytest.raises(InnerRefused) as refused:
        first_copy_inner(Silent(), path, True)
    assert str(refused.value) == NO_KEY


def test_a_refused_create_or_a_runner_that_raises_fails_closed(keys):
    path, _ = keys

    def no_node(*args, **kwargs):
        raise RuntimeError("SSH target not resolvable from inventory")

    for runner in (Cluster(refuse_create=True), no_node):
        with pytest.raises(InnerRefused):
            first_copy_inner(runner, path, True)


def test_no_share_or_key_is_in_an_argument_or_a_refusal(keys):
    path, share = keys
    cluster = Cluster()
    first_copy_inner(cluster, path, True)
    private = base64.b64encode(cluster.secret).decode()
    assert not any(share in a or private in a for argv in cluster.calls for a in argv)
    assert share not in "".join(cluster.stdin)  # the share never reaches the node
    with pytest.raises(InnerRefused) as refused:
        first_copy_inner(Cluster(refuse_create=True), path, True)
    assert share not in str(refused.value)


@pytest.mark.parametrize("layout, profile", [
    ({"unseal_keys_hex": []}, True), ({"unseal_keys_hex": ["aa", "bb"]}, True),
    ({"unseal_keys_hex": ["zz"]}, True), ({"unseal_keys_hex": "aa"}, True),
    ({"unseal_keys_hex": [7]}, True), ({}, True), ({"unseal_keys_hex": ["aa" * 32]}, False),
])
def test_anything_but_one_hex_share_on_the_sandbox_profile_is_refused(tmp_path, layout, profile):
    path = tmp_path / "openbao-keys.json"
    path.write_text(json.dumps(layout))
    cluster = Cluster()
    with pytest.raises(InnerRefused) as refused:
        first_copy_inner(cluster, path, profile)
    assert str(refused.value) == NO_SHARE
    assert cluster.calls == []  # no key is made before the share is known


def test_a_missing_or_unreadable_share_file_is_refused(tmp_path):
    for content in (None, "{not json"):
        path = tmp_path / "keys.json"
        if content is not None:
            path.write_text(content)
        with pytest.raises(InnerRefused):
            first_copy_inner(Cluster(), path, True)
