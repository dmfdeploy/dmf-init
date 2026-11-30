"""The catalogue reader (D2): load a mounted catalogue, resolve a request's parameters.

The approval service mounts the ConfigMap as a directory with one file for each key.
`load_catalogue` reads that directory once and refuses the whole catalogue on any error.
It never returns part of a catalogue.
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from dmf_init.approval.catalogue_parse import CatalogueError, parse, refuse
from dmf_init.approval.session_message import MAX_INTEGER, MAX_PARAMS

__all__ = ["CatalogueError", "Entry", "Parameter", "load_catalogue", "resolve_parameters"]

CATALOGUE_KEY = "catalogue.yml"
MAX_CONSEQUENCE_CHARS = 1000

# The session message's `entry` and parameter-name rules, restated here.
_NAME = re.compile(r"[a-z0-9-]{1,64}")
_PARAM_NAME = re.compile(r"[a-z0-9_]{1,64}")
_POLICY_NAME = re.compile(r"[a-z0-9-]{1,128}")
_POLICY_FILE = re.compile(r"files/policies/catalogue/([a-z0-9-]{1,64})\.hcl")
_HEX64 = re.compile(r"[0-9a-f]{64}")

_TOP_FIELDS = frozenset({"schema_version", "entries"})
_ENTRY_FIELDS = frozenset(
    {
        "name",
        "consequence",
        "policy_name",
        "policy_file",
        "policy_sha256",
        "requests",
        "request_count",
        "parameters",
    }
)
_PARAM_FIELDS = frozenset({"type", "minimum", "maximum"})


@dataclass(frozen=True)
class Parameter:
    name: str
    minimum: int
    maximum: int
    default: int | None


@dataclass(frozen=True)
class Entry:
    name: str
    consequence: str
    policy_name: str
    policy_file: str
    policy_sha256: str
    policy_bytes: bytes  # exactly the bytes that `policy_sha256` covers
    requests: tuple[tuple[str, str], ...]  # (path, capability) pairs
    parameters: tuple[Parameter, ...]


class _Mount:
    """A ConfigMap mount, read through the one folder that `..data` names at load."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        try:
            self._root = os.path.realpath(path, strict=True)
            self._folder = os.path.realpath(os.path.join(self._root, "..data"), strict=True)
            listing = os.listdir(self._root)
        except OSError:
            refuse("the catalogue mount can't be read")
        if os.path.dirname(self._folder) != self._root or not os.path.isdir(self._folder):
            refuse("..data doesn't name a folder inside the mount")
        names = [name for name in listing if not name.startswith("..")]
        for name in names:
            if os.path.realpath(os.path.join(self._root, name)) != os.path.join(self._folder, name):
                refuse(f"the key {name!r} doesn't lead into the mount's data folder")
        self.names = frozenset(names)

    def read(self, name: str) -> bytes:
        try:
            with open(os.path.join(self._folder, name), "rb") as handle:
                return handle.read()
        except OSError:
            refuse(f"the key {name!r} can't be read")


def _mapping(
    value: Any, required: frozenset[str], what: str, optional: frozenset[str] = frozenset()
) -> dict[str, Any]:
    if type(value) is not dict:
        refuse(f"{what} is not a mapping")
    if not required <= value.keys() or not value.keys() <= required | optional:
        refuse(f"{what} has a missing or an unknown field")
    return value


def _list(value: Any, what: str) -> list[Any]:
    if type(value) is not list or not value:
        refuse(f"{what} is not a list with at least one item")
    return value


def _shaped(value: Any, pattern: re.Pattern[str], what: str) -> re.Match[str]:
    match = pattern.fullmatch(value) if type(value) is str else None
    if match is None:
        refuse(f"{what} doesn't match {pattern.pattern}")
    return match


def _integer(value: Any, low: int, high: int, what: str) -> int:
    if type(value) is not int or not low <= value <= high:
        refuse(f"{what} is not an integer from {low} to {high}")
    return value


def _consequence(value: Any) -> str:
    if type(value) is not str or not 1 <= len(value) <= MAX_CONSEQUENCE_CHARS:
        refuse(f"consequence is not 1 to {MAX_CONSEQUENCE_CHARS} characters")
    if any(c != "\n" and unicodedata.category(c) in ("Cc", "Cf") for c in value):
        refuse("consequence holds a control or format character")
    return value


def _parameter(name: str, body: Any) -> Parameter:
    fields = _mapping(body, _PARAM_FIELDS, f"parameter {name}", frozenset({"default"}))
    if fields["type"] != "integer":
        refuse(f"parameter {name} has a type other than integer")
    low = _integer(fields["minimum"], 0, MAX_INTEGER, "minimum")
    high = _integer(fields["maximum"], 0, MAX_INTEGER, "maximum")
    default = None
    if "default" in fields:
        default = _integer(fields["default"], 0, MAX_INTEGER, "default")
    if low > high or (default is not None and not low <= default <= high):
        refuse(f"parameter {name} bounds or default are out of order")
    return Parameter(name, low, high, default)


def _parameters(value: Any) -> tuple[Parameter, ...]:
    if type(value) is not dict or len(value) > MAX_PARAMS:
        refuse(f"parameters is not a mapping of at most {MAX_PARAMS} names")
    return tuple(
        _parameter(_shaped(name, _PARAM_NAME, "parameter name").string, body)
        for name, body in value.items()
    )


def _requests(value: Any, count: Any) -> tuple[tuple[str, str], ...]:
    pairs = []
    for item in _list(value, "requests"):
        fields = _mapping(item, frozenset({"path", "capability"}), "request")
        for text in fields.values():
            if type(text) is not str or not text:
                refuse("a request path or capability is not a non-empty string")
        pairs.append((fields["path"], fields["capability"]))
    if len(set(pairs)) != len(pairs):
        refuse("a request is listed twice")
    if type(count) is not int or count != len(pairs):
        refuse("request_count doesn't equal the number of requests")
    return tuple(pairs)


def _policy_bytes(data: bytes, digest: str) -> bytes:
    if hashlib.sha256(data).hexdigest() != digest:
        refuse("the policy key's bytes don't match policy_sha256")
    if not data.endswith(b"\n"):
        refuse("the policy key doesn't end in a line feed")
    try:
        body = data[:-1].decode("utf-8")
    except UnicodeDecodeError:
        refuse("the policy key is not UTF-8")
    if not body or body[-1].isspace():
        refuse("the policy key has no text, or whitespace before its last line feed")
    return data


def _entry(raw: Any, mount: _Mount) -> Entry:
    fields = _mapping(raw, _ENTRY_FIELDS, "entry")
    policy_file = fields["policy_file"]
    key = _shaped(policy_file, _POLICY_FILE, "policy_file").group(1) + ".hcl"
    if key not in mount.names:
        refuse(f"the mount has no key {key!r}")
    digest = _shaped(fields["policy_sha256"], _HEX64, "policy_sha256").string
    return Entry(
        name=_shaped(fields["name"], _NAME, "name").string,
        consequence=_consequence(fields["consequence"]),
        policy_name=_shaped(fields["policy_name"], _POLICY_NAME, "policy_name").string,
        policy_file=policy_file,
        policy_sha256=digest,
        policy_bytes=_policy_bytes(mount.read(key), digest),
        requests=_requests(fields["requests"], fields["request_count"]),
        parameters=_parameters(fields["parameters"]),
    )


def _unique(entries: tuple[Entry, ...]) -> None:
    for field in ("name", "policy_name", "policy_file"):
        values = [getattr(entry, field) for entry in entries]
        if len(set(values)) != len(values):
            refuse(f"two entries share a {field}")


def load_catalogue(path: str | os.PathLike[str]) -> tuple[Entry, ...]:
    """Read the mounted catalogue at `path`, or raise `CatalogueError`."""
    mount = _Mount(path)
    if CATALOGUE_KEY not in mount.names:
        refuse(f"the mount has no key {CATALOGUE_KEY!r}")
    document = _mapping(parse(mount.read(CATALOGUE_KEY)), _TOP_FIELDS, "the catalogue")
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        refuse("schema_version is not 1")
    entries = tuple(_entry(raw, mount) for raw in _list(document["entries"], "entries"))
    _unique(entries)
    keys = {CATALOGUE_KEY} | {entry.policy_file.rsplit("/", 1)[1] for entry in entries}
    if mount.names != keys:
        refuse("the mount holds a key that no entry names")
    return entries


def resolve_parameters(entry: Entry, values: Mapping[str, Any]) -> Mapping[str, int]:
    """Return every parameter of `entry` with its value, or raise `CatalogueError`.

    A listed name without a value takes its default. A name the entry doesn't list, a
    missing value with no default, and a value that isn't an integer within the bounds
    are refused.
    """
    known = {parameter.name for parameter in entry.parameters}
    if not isinstance(values, Mapping) or not values.keys() <= known:
        refuse("the request holds a parameter the entry doesn't list")
    resolved = {}
    for parameter in entry.parameters:
        value = values.get(parameter.name, parameter.default)
        if value is None:
            refuse(f"parameter {parameter.name} has no value and no default")
        resolved[parameter.name] = _integer(
            value, parameter.minimum, parameter.maximum, f"parameter {parameter.name}"
        )
    return MappingProxyType(resolved)
