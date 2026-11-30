"""D2: the entry fields and the parameter fields.

Each refusal names the reason it expects, so a test can't pass for a different fault.
"""

from __future__ import annotations

import pytest
from approval_catalogue_support import (
    GOOD,
    OTHER,
    base_doc,
    dump,
    first,
    load,
    refused,
    second_entry,
)


def ok_after(tmp_path, mutate, policies=None):
    doc = base_doc()
    mutate(first(doc))
    return load(tmp_path, dump(doc), policies)


PARAM = {"type": "integer", "minimum": 1, "maximum": 2}


def entry_case(label, field, value, why):
    return pytest.param(field, value, why, id=label)


SHAPE = r"policy_sha256 doesn't match \[0-9a-f\]"
REFUSED_VALUES = [
    entry_case("name-uppercase", "name", "Rotate", "name doesn't match"),
    entry_case("name-65", "name", "a" * 65, "name doesn't match"),
    entry_case("name-empty", "name", "", "name doesn't match"),
    entry_case("name-integer", "name", 5, "name doesn't match"),
    entry_case("consequence-empty", "consequence", "", "consequence is not"),
    entry_case("consequence-1001", "consequence", "a" * 1001, "consequence is not"),
    entry_case("consequence-tab", "consequence", "a\tb", "control or format"),
    entry_case("consequence-rtl-override", "consequence", "a\u202eb", "control or format"),
    entry_case("consequence-carriage-return", "consequence", "a\rb", "control or format"),
    entry_case("policy-name-uppercase", "policy_name", "Catalogue", "policy_name doesn't match"),
    entry_case("policy-name-129", "policy_name", "a" * 129, "policy_name doesn't match"),
    entry_case("policy-name-empty", "policy_name", "", "policy_name doesn't match"),
    entry_case("sha-uppercase", "policy_sha256", "4E88" + "0" * 60, SHAPE),
    entry_case("sha-63", "policy_sha256", "0" * 63, SHAPE),
    entry_case("sha-65", "policy_sha256", "0" * 65, SHAPE),
    entry_case("sha-not-hex", "policy_sha256", "g" + "0" * 63, SHAPE),
    entry_case("requests-not-a-list", "requests", "x", "requests is not a list"),
    entry_case("request-count-plus-one", "request_count", 2, "request_count doesn't equal"),
    entry_case("parameters-not-a-mapping", "parameters", [], "parameters is not a mapping"),
    entry_case("parameter-not-a-mapping", "parameters", {"length": 5}, "not a mapping"),
    entry_case("parameter-name-hyphen", "parameters", {"a-b": PARAM}, "parameter name"),
    entry_case("parameter-name-empty", "parameters", {"": PARAM}, "parameter name"),
]


@pytest.mark.parametrize(("field", "value", "why"), REFUSED_VALUES)
def test_entry_field_value_is_refused(tmp_path, field, value, why):
    doc = base_doc()
    first(doc)[field] = value
    refused(tmp_path, dump(doc), why)


@pytest.mark.parametrize(
    "field",
    [
        "name",
        "consequence",
        "policy_name",
        "policy_file",
        "policy_sha256",
        "requests",
        "request_count",
        "parameters",
    ],  # fmt: skip
)
def test_missing_entry_field(tmp_path, field):
    doc = base_doc()
    del first(doc)[field]
    refused(tmp_path, dump(doc), "missing or an unknown")


def test_unknown_entry_field(tmp_path):
    doc = base_doc()
    first(doc)["extra"] = 1
    refused(tmp_path, dump(doc), "missing or an unknown")


@pytest.mark.parametrize("field", ["name", "policy_name"])
def test_used_twice(tmp_path, field):
    doc = base_doc()
    second_entry(doc)[field] = first(doc)[field]
    refused(tmp_path, dump(doc), f"share a {field}", {"rotate.hcl": GOOD, "other.hcl": OTHER})


def test_two_entries_load(tmp_path):
    doc = base_doc()
    second_entry(doc)
    entries = load(tmp_path, dump(doc), {"rotate.hcl": GOOD, "other.hcl": OTHER})
    assert [entry.name for entry in entries] == ["rotate", "other"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "a" * 64),
        ("policy_name", "a" * 128),
        ("consequence", "a" * 1000),
        ("consequence", "first line\nsecond line"),
    ],
    ids=["name-64", "policy-name-128", "consequence-1000", "consequence-line-feed"],
)
def test_boundary_values_are_accepted(tmp_path, field, value):
    entries = ok_after(tmp_path, lambda entry: entry.update({field: value}))
    assert getattr(entries[0], field) == value


REQUEST_CASES = {
    "empty-path": ({"path": "", "capability": "update"}, "not a non-empty string"),
    "empty-capability": ({"path": "a/b", "capability": ""}, "not a non-empty string"),
    "missing-path": ({"capability": "update"}, "missing or an unknown"),
    "missing-capability": ({"path": "a/b"}, "missing or an unknown"),
    "path-not-string": ({"path": 5, "capability": "update"}, "not a non-empty string"),
    "extra-key": ({"path": "a/b", "capability": "update", "x": "y"}, "missing or an unknown"),
    "not-a-mapping": ("a/b", "request is not a mapping"),
}


@pytest.mark.parametrize(("item", "why"), REQUEST_CASES.values(), ids=REQUEST_CASES.keys())
def test_request_item_is_refused(tmp_path, item, why):
    doc = base_doc()
    first(doc)["requests"] = [item]
    refused(tmp_path, dump(doc), why)


def test_request_listed_twice(tmp_path):
    doc = base_doc()
    item = first(doc)["requests"][0]
    first(doc)["requests"] = [item, dict(item)]
    first(doc)["request_count"] = 2
    refused(tmp_path, dump(doc), "listed twice")


def test_requests_empty(tmp_path):
    doc = base_doc()
    first(doc)["requests"] = []
    first(doc)["request_count"] = 0
    refused(tmp_path, dump(doc), "requests is not a list with at least one item")


def test_parameter_names_33_refused(tmp_path):
    names = {f"p{n}": {"type": "integer", "minimum": 1, "maximum": 2} for n in range(33)}
    doc = base_doc()
    first(doc)["parameters"] = names
    refused(tmp_path, dump(doc), "at most 32")


def test_parameter_names_32_accepted(tmp_path):
    names = {f"p{n}": {"type": "integer", "minimum": 1, "maximum": 2} for n in range(32)}
    (entry,) = ok_after(tmp_path, lambda e: e.update(parameters=names))
    assert len(entry.parameters) == 32


# --- Parameter fields -------------------------------------------------------------

LIMIT = 2**53


def param(**fields):
    return {"type": "integer", "minimum": 20, "maximum": 64, **fields}


def without(key):
    return {k: v for k, v in param(default=32).items() if k != key}


PARAMETER_CASES = {
    "missing-type": (without("type"), "missing or an unknown"),
    "missing-minimum": (without("minimum"), "missing or an unknown"),
    "missing-maximum": (without("maximum"), "missing or an unknown"),
    "unknown-key": (param(step=1), "missing or an unknown"),
    "other-type": (param(type="string"), "other than integer"),
    "minimum-above-maximum": (param(minimum=65), "out of order"),
    "bound-2-53": (param(maximum=LIMIT), "maximum is not an integer"),
    "negative-minimum": (param(minimum=-1), "minimum is not an integer"),
    "negative-default": (param(default=-1), "default is not an integer"),
    "float-bound": (param(maximum=64.0), "maximum is not an integer"),
    "string-default": (param(default="32"), "default is not an integer"),
    "boolean-default": (param(default=True), "default is not an integer"),
    "default-below-minimum": (param(default=19), "out of order"),
    "default-above-maximum": (param(default=65), "out of order"),
}


@pytest.mark.parametrize(("body", "why"), PARAMETER_CASES.values(), ids=PARAMETER_CASES.keys())
def test_parameter_field_is_refused(tmp_path, body, why):
    doc = base_doc()
    first(doc)["parameters"] = {"length": body}
    refused(tmp_path, dump(doc), why)


@pytest.mark.parametrize(
    "body",
    [param(default=20), param(default=64), param(), param(minimum=0, maximum=2**53 - 1)],
    ids=["default-at-minimum", "default-at-maximum", "no-default", "full-range"],
)
def test_parameter_field_is_accepted(tmp_path, body):
    (entry,) = ok_after(tmp_path, lambda e: e.update(parameters={"length": body}))
    assert entry.parameters[0].minimum == body["minimum"]
    assert entry.parameters[0].default == body.get("default")
