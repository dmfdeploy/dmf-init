"""The inner package for the first passkey copy: the install's unseal share, sealed to a key
that only the approval service holds.

The installer reads the one share, makes the key pair, creates the key's Secret with
`kubectl create` (never `apply`, so a second create can't replace a key that copies were sealed
to) and seals the share to the Secret's public half. If the Secret exists, its key is the one to
seal to. If no key can be read after a create that failed or gave no answer, the installer
stops. A refusal raises `InnerRefused` with a fixed line that holds no value from the share,
the key or the cluster.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import shlex
import subprocess
from collections.abc import Callable
from pathlib import Path

from .inner_seal import KEY_BYTES, public_of, seal_inner

SECRET = "approval-unseal-key"
FIELD = "private-key"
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


def _read(run_remote: Runner) -> bytes | None:
    """The Secret's private key, or None when it is missing, unreadable or the wrong size."""
    done = _kubectl(run_remote, "get", "secret", SECRET, "-o", f"jsonpath={{.data.{FIELD}}}")
    if done is None or done.returncode != 0:
        return None
    try:
        raw = base64.b64decode(done.stdout.strip(), validate=True)
    except ValueError:
        return None
    return raw if len(raw) == KEY_BYTES else None


def service_public_key(run_remote: Runner) -> bytes:
    """The public half of the service's key. Makes the key if no Secret holds one yet."""
    private = secrets.token_bytes(KEY_BYTES)
    if _create(run_remote, private):
        return public_of(private)
    stored = _read(run_remote)  # it exists, or the create's answer was lost
    if stored is None:
        raise InnerRefused(NO_KEY)
    return public_of(stored)


def first_copy_inner(run_remote: Runner, keys_file: Path, single_share_profile: bool) -> bytes:
    """The inner package for the first passkey copy."""
    share = read_share(keys_file, single_share_profile)
    return seal_inner(service_public_key(run_remote), share)
