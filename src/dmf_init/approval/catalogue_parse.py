"""The catalogue's error type and its strict YAML parser.

The parser starts from PyYAML's safe loader and refuses what the safe loader accepts
without a word: a repeated key, an anchor, an alias, an explicit tag, a second document,
a byte order mark, and every implicit type except a plain decimal integer.
"""

from __future__ import annotations

import re
from typing import Any

import yaml


class CatalogueError(ValueError):
    """The catalogue, or a request against it, is refused."""


def refuse(reason: str) -> None:
    raise CatalogueError(reason)


class _StrictLoader(yaml.SafeLoader):
    # No implicit types except a plain decimal integer: every other plain scalar is a
    # string, so `yes`, `null`, `1.5`, `0o17`, `1_000` and `1:00` stay text.
    yaml_implicit_resolvers: dict[str, list[tuple[str, re.Pattern[str]]]] = {}

    def compose_node(self, parent: Any, index: Any) -> Any:
        event = self.peek_event()
        if isinstance(event, yaml.AliasEvent):
            refuse("the catalogue holds an alias")
        if event.anchor is not None:
            refuse("the catalogue holds an anchor")
        if event.tag is not None:
            refuse("the catalogue holds an explicit tag")
        return super().compose_node(parent, index)

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[str] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if type(key) is not str:
                refuse("a mapping key is not a string")
            if key in seen:
                refuse(f"the key {key!r} appears twice in one mapping")
            seen.add(key)
        return super().construct_mapping(node, deep)


_StrictLoader.add_implicit_resolver(
    "tag:yaml.org,2002:int", re.compile(r"^(?:0|[1-9][0-9]*)$"), list("0123456789")
)


def parse(data: bytes) -> Any:
    """Return the one YAML document in `data`, or raise `CatalogueError`."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        refuse("the catalogue is not UTF-8")
    if text.startswith("\ufeff"):
        refuse("the catalogue starts with a byte order mark")
    try:
        loader = _StrictLoader(text)
        try:
            return loader.get_single_data()
        finally:
            loader.dispose()
    except yaml.YAMLError as error:
        raise CatalogueError("the catalogue is not valid YAML") from error
