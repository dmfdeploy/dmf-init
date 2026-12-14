"""The installer's inner package: the share, the create-once key Secret and the double seal.

The cluster is a fake that runs the `kubectl` calls the module sends. Every share and key is
made at run time. One launcher process controls an env, so a test never runs two installers on one
env directory at once.
"""

import base64
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from webauthn_support import non_canonical

from dmf_init.approval import unseal_key
from dmf_init.approval.inner_seal import open_inner, public_of
from dmf_init.approval.unseal_key import NO_KEY, NO_SHARE, InnerRefused, first_copy_inner
from dmf_init.backup import BackupManifestMeta, backup, restore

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


@pytest.fixture
def record(tmp_path):
    return tmp_path / unseal_key.UNSEAL_PUBLIC_KEY_FILE


def run(cluster, keys, record, profile=True):
    return first_copy_inner(cluster, keys[0], record, profile)


def verbs(cluster):
    return [argv[len(unseal_key.KUBECTL)] for argv in cluster.calls]


def recorded(record) -> bytes:
    return base64.b64decode(record.read_text())


def test_the_key_is_recorded_then_created_once_with_create_only(keys, record):
    cluster = Cluster()
    package = run(cluster, keys, record)
    assert open_inner(cluster.secret, package) == keys[1].encode()
    assert recorded(record) == public_of(cluster.secret)
    assert verbs(cluster) == ["get", "create"]


def test_a_second_run_uses_the_recorded_key_and_creates_nothing(keys, record):
    cluster = Cluster()
    run(cluster, keys, record)
    kept, before = cluster.secret, record.read_bytes()
    assert open_inner(kept, run(cluster, keys, record)) == keys[1].encode()
    assert (cluster.secret, record.read_bytes(), verbs(cluster)[2:]) == (kept, before, ["get"])


def test_a_replaced_secret_or_a_secret_with_no_record_fails_closed(keys, record):
    cluster = Cluster()
    run(cluster, keys, record)
    cluster.secret = os.urandom(32)  # replaced by something else
    with pytest.raises(InnerRefused) as refused:
        run(cluster, keys, record)
    assert str(refused.value) == NO_KEY
    record.unlink()  # the record is gone and the Secret is there
    with pytest.raises(InnerRefused):
        run(cluster, keys, record)
    assert verbs(cluster).count("create") == 1


def spare_bit(text: str) -> str:
    """The same 32 bytes in padded base64, spelled with a spare bit set."""
    return non_canonical(text.rstrip("=")) + "=" * text.count("=")


def test_a_record_that_is_not_the_canonical_spelling_fails_closed(keys, record):
    cluster = Cluster()
    run(cluster, keys, record)
    record.write_text(spare_bit(record.read_text().strip()) + "\n")
    with pytest.raises(InnerRefused):
        run(cluster, keys, record)


def test_a_record_with_a_byte_that_is_not_ascii_reads_as_no_record(record):
    record.write_bytes(b"\xff\n")
    assert unseal_key._recorded(record) is None


def test_a_secret_that_is_not_the_canonical_spelling_fails_closed(keys, record):
    cluster = Cluster()
    run(cluster, keys, record)
    cluster.get = lambda _input: SimpleNamespace(
        returncode=0, stdout=spare_bit(base64.b64encode(cluster.secret).decode()), stderr="")
    with pytest.raises(InnerRefused):
        run(cluster, keys, record)


def test_a_record_with_no_secret_makes_a_new_pair_and_rewrites_the_record(keys, record):
    cluster = Cluster()
    run(cluster, keys, record)
    old = recorded(record)
    cluster.secret = None  # the cluster was rebuilt
    package = run(cluster, keys, record)
    assert recorded(record) == public_of(cluster.secret) != old
    assert open_inner(cluster.secret, package) == keys[1].encode()


def test_a_lost_create_answer_is_settled_by_a_read_that_matches_the_record(keys, record):
    cluster = Cluster(lose={"create"})
    package = run(cluster, keys, record)
    assert open_inner(cluster.secret, package) == keys[1].encode()


@pytest.mark.parametrize("bad", ["missing", "garbled", "short", "error", "another-key"])
def test_an_unknown_create_followed_by_no_matching_key_fails_closed(keys, record, bad):
    class Silent(Cluster):
        reads = 0

        def create(self, input_text):  # the create's answer is lost and nothing took effect
            raise subprocess.TimeoutExpired("ssh", 1)

        def get(self, input_text):
            self.reads += 1
            if self.reads == 1:  # the first read finds no Secret, so the installer makes a pair
                return SimpleNamespace(returncode=1, stdout="", stderr=NOT_FOUND)
            valid_but_other = base64.b64encode(os.urandom(32)).decode()
            answers = {"missing": (1, "", NOT_FOUND), "garbled": (0, "!!!", ""),
                       "short": (0, base64.b64encode(b"x" * 5).decode(), ""),
                       "error": (1, "", "boom"), "another-key": (0, valid_but_other, "")}
            code, out, err = answers[bad]
            return SimpleNamespace(returncode=code, stdout=out, stderr=err)

    cluster = Silent()
    with pytest.raises(InnerRefused) as refused:
        run(cluster, keys, record)
    assert str(refused.value) == NO_KEY
    assert verbs(cluster) == ["get", "create", "get"]


def test_a_refused_create_or_a_runner_that_raises_fails_closed(keys, record):
    def no_node(*args, **kwargs):
        raise RuntimeError("SSH target not resolvable from inventory")

    for runner in (Cluster(refuse_create=True), no_node):
        with pytest.raises(InnerRefused):
            run(runner, keys, record)


def test_no_share_or_key_is_in_an_argument_or_a_refusal(keys, record):
    share = keys[1]
    cluster = Cluster()
    run(cluster, keys, record)
    private = base64.b64encode(cluster.secret).decode()
    assert not any(share in a or private in a for argv in cluster.calls for a in argv)
    assert share not in "".join(cluster.stdin)  # the share never reaches the node
    assert private not in record.read_text()  # the record holds the public half only
    with pytest.raises(InnerRefused) as refused:
        run(Cluster(refuse_create=True), keys, record.with_name("other"))
    assert share not in str(refused.value)


@pytest.mark.parametrize("layout, profile", [
    ({"unseal_keys_hex": []}, True), ({"unseal_keys_hex": ["aa", "bb"]}, True),
    ({"unseal_keys_hex": ["zz"]}, True), ({"unseal_keys_hex": "aa"}, True),
    ({"unseal_keys_hex": [7]}, True), ({}, True), ({"unseal_keys_hex": ["aa" * 32]}, False),
])
def test_anything_but_one_hex_share_on_the_sandbox_profile_is_refused(
        tmp_path, record, layout, profile):
    path = tmp_path / "openbao-keys.json"
    path.write_text(json.dumps(layout))
    cluster = Cluster()
    with pytest.raises(InnerRefused) as refused:
        first_copy_inner(cluster, path, record, profile)
    assert str(refused.value) == NO_SHARE
    assert cluster.calls == [] and not record.exists()  # no key is made before the share is known


def test_a_missing_or_unreadable_share_file_is_refused(tmp_path, record):
    for content in (None, "{not json"):
        path = tmp_path / "keys.json"
        if content is not None:
            path.write_text(content)
        with pytest.raises(InnerRefused):
            first_copy_inner(Cluster(), path, record, True)


def test_a_restore_brings_the_recorded_key_back(tmp_path, keys, record):
    if shutil.which("age-keygen") is None:
        pytest.skip("age is not installed")
    env_dir = tmp_path / "envs" / "sandbox-alpha"
    env_dir.mkdir(parents=True)
    run(Cluster(), keys, env_dir / unseal_key.UNSEAL_PUBLIC_KEY_FILE)
    age_key, answers = tmp_path / "age.key", tmp_path / "answers.yaml"
    subprocess.run(["age-keygen", "-o", str(age_key)], check=True, capture_output=True)
    answers.write_text("a: 1\n")
    result = backup(env_dir, age_key, answers, "pass phrase", manifest_meta=BackupManifestMeta(
        env_id="sandbox-alpha", profile="sandbox-single-node", schema_version="2026-06-02"))
    restored = restore(Path(result.artifact_path), "pass phrase", tmp_path / "restore")
    name = unseal_key.UNSEAL_PUBLIC_KEY_FILE
    assert (Path(restored.env_dir) / name).read_bytes() == (env_dir / name).read_bytes()
    restored.cleanup()
