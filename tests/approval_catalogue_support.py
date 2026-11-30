"""Helpers for the catalogue reader tests: a ConfigMap-style mount and a base catalogue.

The digests are literals from `d2-digests.py` (hashlib over the policy bytes), never from
the reader.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from dmf_init.approval.catalogue import CatalogueError, Entry, load_catalogue

FIXTURES = Path(__file__).parent / "fixtures" / "approval_catalogue"

GOOD = b'path "sys/health" {\n  capabilities = ["read"]\n}\n'
OTHER = b'path "sys/policies" {\n  capabilities = ["list"]\n}\n'
GOOD_DIGEST = "4e8843a6320420329aa34f4af2ee6fa98463efd838b3a1106b3f46730d41c68e"
OTHER_DIGEST = "c04a24dfe743fffcb52f63b99613a54d0b7627c0c71aea7df59a09a5e21ed995"
NO_LF_DIGEST = "8299a58f89ff05ea6d86719a3a3f63fe7f432e90d5ba79e5e012eceae2387e50"
TWO_LF_DIGEST = "ea124b494804b60ab19f892cdb4e8f22517684aeaa7f90b3f696fc8947f3e309"
SPACE_DIGEST = "d14cede56db756b2099049bcd2724d1da752545ced4dd77c26834ac29084b6ae"

BASE_TEXT = f"""\
schema_version: 1
entries:
  - name: rotate
    consequence: >-
      Rotates the thing.
      Nothing else changes.
    policy_name: catalogue-rotate
    policy_file: files/policies/catalogue/rotate.hcl
    policy_sha256: {GOOD_DIGEST}
    requests:
      - path: auth/x/password
        capability: update
    request_count: 1
    parameters:
      length:
        type: integer
        default: 32
        minimum: 20
        maximum: 64
"""

POLICIES = {"rotate.hcl": GOOD}


def base_doc() -> dict[str, Any]:
    return yaml.safe_load(BASE_TEXT)


def first(doc: dict[str, Any]) -> dict[str, Any]:
    return doc["entries"][0]


def second_entry(doc: dict[str, Any]) -> dict[str, Any]:
    """Add a second entry that shares nothing with the first; return it."""
    entry = copy.deepcopy(first(doc))
    entry.update(
        name="other",
        policy_name="catalogue-other",
        policy_file="files/policies/catalogue/other.hcl",
        policy_sha256=OTHER_DIGEST,
    )
    doc["entries"].append(entry)
    return entry


def dump(doc: Any) -> str:
    return yaml.safe_dump(doc, sort_keys=False)


def write_folder(root: Path, dated: str, files: dict[str, bytes]) -> None:
    (root / dated).mkdir(parents=True)
    for name, data in files.items():
        (root / dated / name).write_bytes(data)


def point_data(root: Path, dated: str) -> None:
    link = root / "..data"
    if link.is_symlink():
        link.unlink()
    os.symlink(dated, link)


def build_mount(
    tmp_path: Path, catalogue: str | bytes, policies: dict[str, bytes] | None = None
) -> Path:
    """Build a directory the way a ConfigMap mount does: a dated folder, `..data`, key links."""
    root = tmp_path / "mount"
    root.mkdir()
    text = catalogue.encode() if isinstance(catalogue, str) else catalogue
    files = {"catalogue.yml": text, **(POLICIES if policies is None else policies)}
    write_folder(root, "..2026_11_30_10_00_00.1", files)
    point_data(root, "..2026_11_30_10_00_00.1")
    for name in files:
        os.symlink(f"..data/{name}", root / name)
    return root


def load(tmp_path: Path, catalogue: str | bytes, policies: dict[str, bytes] | None = None):
    return load_catalogue(build_mount(tmp_path, catalogue, policies))


def refused(tmp_path: Path, catalogue: str | bytes, why: str, policies=None) -> None:
    with pytest.raises(CatalogueError, match=why):
        load(tmp_path, catalogue, policies)


def only_entry(tmp_path: Path, doc: dict[str, Any]) -> Entry:
    (entry,) = load(tmp_path, dump(doc))
    return entry
