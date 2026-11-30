"""D2: the real layout, the mount layout, the policy digest and parameter resolution.

Every expected value is a literal or comes from the fixture's bytes, never from the reader.
"""

from __future__ import annotations

import builtins
import dataclasses
import os
import re

import pytest
from approval_catalogue_support import (
    BASE_TEXT,
    FIXTURES,
    GOOD,
    GOOD_DIGEST,
    NO_LF_DIGEST,
    SPACE_DIGEST,
    TWO_LF_DIGEST,
    base_doc,
    build_mount,
    dump,
    first,
    load,
    only_entry,
    point_data,
    refused,
    write_folder,
)

from dmf_init.approval.catalogue import CatalogueError, load_catalogue, resolve_parameters

PLAN_DIGEST = "2e08fe196b5610e6cc585c171e375395478243551b2be2bdf393d92a86b0a5d7"
PLAN_CONSEQUENCE = (
    "Changes only the password of the OpenBao user ops-admin to a new random password. "
    "The old password stops working, and the break-glass file on the operator host is "
    "rewritten with the new one."
)


def real_files() -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in FIXTURES.iterdir()}


def test_real_layout(tmp_path):
    files = real_files()
    root = build_mount(tmp_path, files.pop("catalogue.yml"), files)
    assert sorted(os.listdir(root)) == [
        "..2026_11_30_10_00_00.1",
        "..data",
        "catalogue.yml",
        "ops-admin-password-rotation.hcl",
    ]
    (entry,) = load_catalogue(root)
    assert entry.name == "ops-admin-password-rotation"
    assert entry.policy_sha256 == PLAN_DIGEST
    assert entry.policy_bytes == (FIXTURES / "ops-admin-password-rotation.hcl").read_bytes()
    assert entry.consequence == PLAN_CONSEQUENCE
    assert entry.policy_name == "catalogue-ops-admin-password-rotation"
    assert entry.requests == (("auth/userpass/users/ops-admin/password", "update"),)
    (parameter,) = entry.parameters
    assert (parameter.name, parameter.default) == ("password_length", 32)
    assert (parameter.minimum, parameter.maximum) == (20, 64)


def test_entry_is_frozen(tmp_path):
    entry = only_entry(tmp_path, base_doc())
    with pytest.raises(dataclasses.FrozenInstanceError):
        entry.name = "x"  # type: ignore[misc]


def test_plain_directory_without_data_link_is_refused(tmp_path):
    root = tmp_path / "plain"
    root.mkdir()
    (root / "catalogue.yml").write_text(BASE_TEXT)
    (root / "rotate.hcl").write_bytes(GOOD)
    with pytest.raises(CatalogueError, match="mount can't be read"):
        load_catalogue(root)


def test_missing_policy_key(tmp_path):
    root = build_mount(tmp_path, BASE_TEXT)
    (root / "rotate.hcl").unlink()
    (root / "..2026_11_30_10_00_00.1" / "rotate.hcl").unlink()
    with pytest.raises(CatalogueError, match="no key 'rotate.hcl'"):
        load_catalogue(root)


def test_policy_file_in_folder_without_key_link(tmp_path):
    root = build_mount(tmp_path, BASE_TEXT)
    (root / "rotate.hcl").unlink()
    with pytest.raises(CatalogueError, match="no key 'rotate.hcl'"):
        load_catalogue(root)


def test_missing_catalogue_key(tmp_path):
    root = build_mount(tmp_path, BASE_TEXT)
    (root / "catalogue.yml").unlink()
    with pytest.raises(CatalogueError, match="no key 'catalogue.yml'"):
        load_catalogue(root)


@pytest.mark.parametrize("extra", ["extra.hcl", ".hidden", "..2026_other_name_is_ignored"])
def test_extra_name(tmp_path, extra):
    root = build_mount(tmp_path, BASE_TEXT)
    (root / extra).write_bytes(GOOD)
    if extra.startswith(".."):
        assert len(load_catalogue(root)) == 1
    else:
        with pytest.raises(CatalogueError, match=re.escape(repr(extra))):
            load_catalogue(root)


def test_extra_key_link(tmp_path):
    root = build_mount(tmp_path, BASE_TEXT)
    (root / "..2026_11_30_10_00_00.1" / "extra.hcl").write_bytes(GOOD)
    os.symlink("..data/extra.hcl", root / "extra.hcl")
    with pytest.raises(CatalogueError, match="no entry names"):
        load_catalogue(root)


def test_key_link_leaving_the_mount(tmp_path):
    outside = tmp_path / "outside.hcl"
    outside.write_bytes(GOOD)
    root = build_mount(tmp_path, BASE_TEXT)
    (root / "rotate.hcl").unlink()
    os.symlink(outside, root / "rotate.hcl")
    with pytest.raises(CatalogueError, match="doesn't lead into"):
        load_catalogue(root)


def test_file_in_folder_linking_out_of_the_mount(tmp_path):
    outside = tmp_path / "outside.hcl"
    outside.write_bytes(GOOD)
    root = build_mount(tmp_path, BASE_TEXT)
    folder_file = root / "..2026_11_30_10_00_00.1" / "rotate.hcl"
    folder_file.unlink()
    os.symlink(outside, folder_file)
    with pytest.raises(CatalogueError, match="doesn't lead into"):
        load_catalogue(root)


def test_data_link_leaving_the_mount(tmp_path):
    root = build_mount(tmp_path, BASE_TEXT)
    write_folder(tmp_path, "elsewhere", {"catalogue.yml": b"", "rotate.hcl": GOOD})
    (root / "..data").unlink()
    os.symlink(tmp_path / "elsewhere", root / "..data")
    with pytest.raises(CatalogueError, match="..data doesn't name a folder"):
        load_catalogue(root)


def test_data_switch_during_load_reads_the_first_folder(tmp_path, monkeypatch):
    root = build_mount(tmp_path, BASE_TEXT)
    newer = BASE_TEXT.replace("Rotates the thing.", "Rotates the other thing.")
    write_folder(
        root, "..2026_11_30_10_05_00.2", {"catalogue.yml": newer.encode(), "rotate.hcl": GOOD}
    )
    real_open = builtins.open
    moved = []

    def open_and_switch(path, *args, **kwargs):
        if not moved and str(path).startswith(str(root)):
            moved.append(path)
            point_data(root, "..2026_11_30_10_05_00.2")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", open_and_switch)
    (entry,) = load_catalogue(root)
    assert moved
    assert entry.consequence == "Rotates the thing. Nothing else changes."


# The policy digest and the final line feed. The catalogue digests are literals from
# d2-digests.py; each policy is GOOD with one change.
NBSP_DIGEST = "2c8448c3ea6dd88aa6079aedca644400be068fa8cdbb99e9b12c567420d3a24b"
EMPTY_DIGEST = "01ba4719c80b6fe911b091a7c05124b64eeece964e09c058ef8f9805daca546b"
NOT_UTF8_DIGEST = "e4688624e5f1ad0629505e6768e3bb36244f2f3e33e751215afa820334a76ed3"
WHITESPACE = "whitespace before its last line feed"


@pytest.mark.parametrize(
    ("policy", "digest", "why"),
    [
        (GOOD[:-2] + b"X\n", GOOD_DIGEST, "bytes don't match policy_sha256"),
        (GOOD[:-1], NO_LF_DIGEST, "doesn't end in a line feed"),
        (GOOD + b"\n", TWO_LF_DIGEST, WHITESPACE),
        (GOOD[:-1] + b" \n", SPACE_DIGEST, WHITESPACE),
        (GOOD[:-1] + "\u00a0".encode() + b"\n", NBSP_DIGEST, WHITESPACE),
    ],
    ids=[
        "changed-byte",
        "no-final-lf",
        "two-lf",
        "space-before-lf",
        "nbsp-before-lf",
    ],  # fmt: skip
)
def test_policy_digest_and_final_line_feed(tmp_path, policy, digest, why):
    doc = base_doc()
    first(doc)["policy_sha256"] = digest
    refused(tmp_path, dump(doc), why, {"rotate.hcl": policy})


@pytest.mark.parametrize(
    ("policy", "digest"),
    [(b"\n", EMPTY_DIGEST), (b"\xff\n", NOT_UTF8_DIGEST)],
    ids=["empty-policy", "not-utf8"],
)
def test_policy_rules_name_neither_text_nor_encoding(tmp_path, policy, digest):
    doc = base_doc()
    first(doc)["policy_sha256"] = digest
    (entry,) = load(tmp_path, dump(doc), {"rotate.hcl": policy})
    assert entry.policy_bytes == policy


def test_policy_digest_accepts_the_exact_bytes(tmp_path):
    assert only_entry(tmp_path, base_doc()).policy_bytes == GOOD


@pytest.fixture
def entry(tmp_path):
    return only_entry(tmp_path, base_doc())


def test_missing_value_takes_the_default(entry):
    assert dict(resolve_parameters(entry, {})) == {"length": 32}


@pytest.mark.parametrize("value", [20, 64])
def test_value_at_each_bound_is_accepted(entry, value):
    assert dict(resolve_parameters(entry, {"length": value})) == {"length": value}


@pytest.mark.parametrize("value", [19, 65, "32", True, 32.0, None])
def test_bad_value_is_refused(entry, value):
    with pytest.raises(CatalogueError):
        resolve_parameters(entry, {"length": value})


@pytest.mark.parametrize("value", [True, False])
def test_boolean_is_refused_even_when_it_is_within_the_bounds(tmp_path, value):
    doc = base_doc()
    first(doc)["parameters"] = {"flag": {"type": "integer", "minimum": 0, "maximum": 5}}
    entry = only_entry(tmp_path, doc)
    with pytest.raises(CatalogueError, match="not an integer"):
        resolve_parameters(entry, {"flag": value})


def test_unknown_parameter_is_refused(entry):
    with pytest.raises(CatalogueError, match="doesn't list"):
        resolve_parameters(entry, {"length": 32, "extra": 1})


def test_values_that_are_not_a_mapping_are_refused(entry):
    with pytest.raises(CatalogueError, match="doesn't list"):
        resolve_parameters(entry, [("length", 32)])  # type: ignore[arg-type]


def test_no_value_and_no_default_is_refused(tmp_path):
    doc = base_doc()
    del first(doc)["parameters"]["length"]["default"]
    entry = only_entry(tmp_path, doc)
    with pytest.raises(CatalogueError, match="no value and no default"):
        resolve_parameters(entry, {})
    assert dict(resolve_parameters(entry, {"length": 20})) == {"length": 20}


def test_the_result_lists_every_parameter(tmp_path):
    doc = base_doc()
    first(doc)["parameters"]["count"] = {
        "type": "integer",
        "default": 3,
        "minimum": 1,
        "maximum": 9,
    }
    entry = only_entry(tmp_path, doc)
    assert dict(resolve_parameters(entry, {"length": 40})) == {"length": 40, "count": 3}


def test_entry_without_parameters_takes_none(tmp_path):
    doc = base_doc()
    first(doc)["parameters"] = {}
    entry = only_entry(tmp_path, doc)
    assert dict(resolve_parameters(entry, {})) == {}
    with pytest.raises(CatalogueError, match="doesn't list"):
        resolve_parameters(entry, {"length": 32})


def test_the_result_can_not_be_changed(entry):
    with pytest.raises(TypeError):
        resolve_parameters(entry, {})["length"] = 1  # type: ignore[index]
