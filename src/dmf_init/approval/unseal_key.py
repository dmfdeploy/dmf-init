"""The inner package for the first passkey copy: the install's unseal share, sealed to a key
that the approval service reads from a Kubernetes Secret.

The installer reads the one share, makes the key pair, writes the public half into the env's
directory, where the recovery package carries it, creates the key's Secret with `kubectl create`
(never `apply`, so a second create can't replace a key that copies were sealed to) and seals the
share to that public key. It seals only to a key that the record and the Secret agree on. A refusal
raises `InnerRefused` with a fixed line that holds no value from the share, the key or the
cluster.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shlex
import subprocess
from collections.abc import Callable
from pathlib import Path

from .inner_seal import KEY_BYTES, public_of, seal_inner

SECRET = "approval-unseal-key"
FIELD = "private-key"
UNSEAL_PUBLIC_KEY_FILE = "approval-unseal-public-key"  # in the env directory
NAMESPACE = "dmf-approval"
KUBECTL = ["sudo", "-n", "kubectl", "--kubeconfig", "/etc/rancher/k3s/k3s.yaml", "-n", NAMESPACE]
NO_SHARE = "the installer found no single unseal share to seal"
NO_KEY = "the installer couldn't create or read the service's key"
TIMEOUT_SECONDS = 30
Runner = Callable[..., subprocess.CompletedProcess]


class InnerRefused(Exception):
    """The inner package can't be made. The text is a fixed line."""


def read_share(keys_file: Path, single_share_profile: bool) -> bytes:
    """The install's one unseal share as hex text. Any other layout refuses."""
    try:
        shares = json.loads(keys_file.read_text(encoding="utf-8"))["unseal_keys_hex"]
        share = shares[0] if single_share_profile and len(shares) == 1 else None
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        share = None
    if not isinstance(share, str) or re.fullmatch(r"[0-9a-f]{2,256}", share) is None:
        raise InnerRefused(NO_SHARE)
    return share.encode("ascii")


def _kubectl(run_remote: Runner, *args: str, input_text: str | None = None):
    """Run kubectl on the node. Return the finished process, or None if there was no answer."""
    argv = [*KUBECTL, *(shlex.quote(arg) for arg in args)]
    try:
        return run_remote(argv, input_text=input_text, timeout=TIMEOUT_SECONDS)
    except (subprocess.SubprocessError, RuntimeError, OSError):
        return None


def _create(run_remote: Runner, private: bytes) -> bool:
    """Create the Secret. True only when the cluster says it was created."""
    manifest = {"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
                "metadata": {"name": SECRET, "namespace": NAMESPACE},
                "data": {FIELD: base64.b64encode(private).decode("ascii")}}
    done = _kubectl(run_remote, "create", "-f", "-", input_text=json.dumps(manifest))
    return done is not None and done.returncode == 0


MISSING = object()  # the cluster says the Secret doesn't exist


def _read(run_remote: Runner):
    """The Secret's private key, MISSING if the cluster says there is none, else None."""
    done = _kubectl(run_remote, "get", "secret", SECRET, "-o", f"jsonpath={{.data.{FIELD}}}")
    if done is None:
        return None
    if done.returncode != 0:
        return MISSING if "NotFound" in (done.stderr or "") else None
    return _key(done.stdout.strip())


def _key(text: str) -> bytes | None:
    """The 32-byte key `text` spells, or None unless it is the one canonical spelling."""
    try:
        raw = base64.b64decode(text, validate=True)
    except ValueError:
        return None
    return raw if len(raw) == KEY_BYTES and base64.b64encode(raw).decode("ascii") == text else None


def _recorded(record_file: Path) -> bytes | None:
    try:
        return _key(record_file.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def _record(record_file: Path, public: bytes) -> None:
    """Write the public key (not secret) where the recovery package carries it, atomically."""
    temporary = record_file.with_name(record_file.name + ".tmp")
    temporary.write_text(base64.b64encode(public).decode("ascii") + "\n", encoding="ascii")
    os.replace(temporary, record_file)


def service_public_key(run_remote: Runner, record_file: Path) -> bytes:
    """The public half of the service's key, which the record in the env and the Secret share.

    The record and the Secret must agree. A Secret with no record, a record that the Secret
    doesn't match and a Secret that can't be read all stop the installer: it never seals to a key
    that nothing independent confirms. Only when the cluster says the Secret is missing does it
    make a new pair. It writes the record first, so a crash between the two steps leaves a record
    for a key that no copy was ever sealed to. The caller has just confirmed that no copy exists.
    """
    stored, recorded = _read(run_remote), _recorded(record_file)
    if isinstance(stored, bytes):
        if recorded is None or public_of(stored) != recorded:
            raise InnerRefused(NO_KEY)
        return recorded
    if stored is not MISSING:
        raise InnerRefused(NO_KEY)
    private = secrets.token_bytes(KEY_BYTES)
    public = public_of(private)
    _record(record_file, public)
    if _create(run_remote, private):
        return public
    back = _read(run_remote)  # the create's answer was lost, or something else made the Secret
    if not isinstance(back, bytes) or public_of(back) != public:
        raise InnerRefused(NO_KEY)
    return public


def first_copy_inner(run_remote: Runner, keys_file: Path, record_file: Path,
                     single_share_profile: bool) -> bytes:
    """The inner package for the first passkey copy."""
    share = read_share(keys_file, single_share_profile)
    return seal_inner(service_public_key(run_remote, record_file), share)
