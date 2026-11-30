"""D2: the parser, the path rule and the top level.

Each refusal names the reason it expects, so a test can't pass for a different fault. The
catalogue text comes from the base catalogue in the support module.
"""

from __future__ import annotations

import pytest
from approval_catalogue_support import (
    BASE_TEXT,
    GOOD,
    base_doc,
    dump,
    first,
    load,
    refused,
    second_entry,
)


def edit(old: str, new: str) -> str:
    assert BASE_TEXT.count(old) == 1
    return BASE_TEXT.replace(old, new)


# --- Parser -----------------------------------------------------------------------

ALIAS = edit("policy_name: catalogue-rotate", "policy_name: *a").replace(
    "name: rotate", "name: &a rotate"
)

DUPLICATES = {
    "top-level": BASE_TEXT + "schema_version: 1\n",
    "entry": edit("    policy_name:", "    name: again\n    policy_name:"),
    "parameter": edit("        minimum: 20\n", "        minimum: 20\n        minimum: 21\n"),
}


@pytest.mark.parametrize("text", DUPLICATES.values(), ids=DUPLICATES.keys())
def test_duplicate_key(tmp_path, text):
    refused(tmp_path, text, "appears twice")


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (edit("name: rotate", "name: &a rotate"), "anchor"),
        (ALIAS, "alias|anchor"),
        (edit("name: rotate", "name: !!str rotate"), "explicit tag"),
        (BASE_TEXT + "---\nschema_version: 1\n", "not valid YAML"),
        ("{" + BASE_TEXT, "not valid YAML"),
    ],
    ids=["anchor", "alias", "tag", "two-documents", "malformed"],
)
def test_yaml_features_are_refused(tmp_path, text, why):
    refused(tmp_path, text, why)


def test_mapping_key_that_is_not_text(tmp_path):
    refused(tmp_path, "1: a\nschema_version: 1\n", "key is not a string")


def test_byte_order_mark(tmp_path):
    refused(tmp_path, b"\xef\xbb\xbf" + BASE_TEXT.encode(), "byte order mark")


def test_invalid_utf8(tmp_path):
    refused(tmp_path, BASE_TEXT.encode() + b"# \xff\n", "not UTF-8")


@pytest.mark.parametrize("scalar", ["yes", "null", "1.5", "0o17", "1_000", "1:00", "010", "0x1f"])
@pytest.mark.parametrize("field", ["default", "maximum"])
def test_implicit_types_are_text(tmp_path, field, scalar):
    old = {"default": "default: 32", "maximum": "maximum: 64"}[field]
    refused(tmp_path, edit(old, f"{field}: {scalar}"), "is not an integer")


@pytest.mark.parametrize("scalar", ["1_0", "1:00", "yes", "null"])
@pytest.mark.parametrize("field", ["schema_version", "request_count"])
def test_implicit_types_in_schema_version_and_count(tmp_path, field, scalar):
    old = {"schema_version": "schema_version: 1", "request_count": "request_count: 1"}[field]
    refused(tmp_path, edit(old, f"{field}: {scalar}"), field)


def test_plain_decimal_integers_are_accepted(tmp_path):
    (entry,) = load(tmp_path, edit("minimum: 20", "minimum: 0"))
    assert entry.parameters[0].minimum == 0


# --- Paths ------------------------------------------------------------------------

PATHS = {
    "dot-dot": "files/policies/catalogue/../catalogue/rotate.hcl",
    "dot": "files/policies/./catalogue/rotate.hcl",
    "empty-segment": "files/policies//catalogue/rotate.hcl",
    "leading-slash": "/files/policies/catalogue/rotate.hcl",
    "backslash": "files\\policies\\catalogue\\rotate.hcl",
    "outside": "files/other/rotate.hcl",
    "nested": "files/policies/catalogue/sub/rotate.hcl",
    "uppercase": "files/policies/catalogue/Rotate.hcl",
    "65-characters": f"files/policies/catalogue/{'a' * 65}.hcl",
    "catalogue-key": "files/policies/catalogue/catalogue.yml",
    "trailing-newline": "files/policies/catalogue/rotate.hcl\n",
}


@pytest.mark.parametrize("path", PATHS.values(), ids=PATHS.keys())
def test_policy_file_path_rule(tmp_path, path):
    doc = base_doc()
    first(doc)["policy_file"] = path
    refused(tmp_path, dump(doc), "policy_file doesn't match")


def test_policy_file_of_64_characters_is_accepted(tmp_path):
    doc = base_doc()
    key = f"{'a' * 64}.hcl"
    first(doc)["policy_file"] = f"files/policies/catalogue/{key}"
    assert len(load(tmp_path, dump(doc), {key: GOOD})) == 1


def test_duplicate_policy_file(tmp_path):
    doc = base_doc()
    other = second_entry(doc)
    other["policy_file"] = first(doc)["policy_file"]
    other["policy_sha256"] = first(doc)["policy_sha256"]
    refused(tmp_path, dump(doc), "share a policy_file")


# --- Top level --------------------------------------------------------------------


def drop_entries(doc):
    del doc["entries"]


def add_top_key(doc):
    doc["extra"] = 1


def set_version(doc):
    doc["schema_version"] = 2


def empty_entries(doc):
    doc["entries"] = []


@pytest.mark.parametrize(
    ("mutate", "why"),
    [
        (drop_entries, "missing or an unknown"),
        (add_top_key, "missing or an unknown"),
        (set_version, "schema_version is not 1"),
        (empty_entries, "at least one"),
    ],
    ids=["missing-entries", "unknown-key", "version-2", "empty-entries"],
)
def test_top_level(tmp_path, mutate, why):
    doc = base_doc()
    mutate(doc)
    refused(tmp_path, dump(doc), why)


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("- a\n- b\n", "the catalogue is not a mapping"),
        ("just text\n", "the catalogue is not a mapping"),
        ("", "the catalogue is not a mapping"),
        (edit("entries:\n  - name: rotate", "entries: rotate\n  - name: rotate"), "not valid YAML"),
        ("schema_version: 1\nentries: text\n", "entries is not a list"),
        ("schema_version: 1\nentries:\n  - text\n", "entry is not a mapping"),
    ],
    ids=["list", "scalar", "empty-file", "malformed", "entries-not-list", "entry-not-mapping"],
)
def test_shapes_of_the_top_level_and_entries(tmp_path, text, why):
    refused(tmp_path, text, why)
