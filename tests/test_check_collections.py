"""scripts/check_collections.py: it passes on a sound tree and names each kind of fault."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_collections.py"
spec = importlib.util.spec_from_file_location("check_collections", SCRIPT)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

PINS = {"ns1.alpha": "1.0.0", "ns2.beta": "2.1.0"}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_collection(base: Path, fqcn: str, version: str) -> Path:
    namespace, name = fqcn.split(".")
    folder = base / namespace / name
    (folder / "plugins").mkdir(parents=True)
    content = f"module of {fqcn}".encode()
    (folder / "plugins" / "mod.py").write_bytes(content)
    files = {"files": [
        {"name": ".", "ftype": "dir", "chksum_type": None, "chksum_sha256": None},
        {
            "name": "plugins/mod.py",
            "ftype": "file",
            "chksum_type": "sha256",
            "chksum_sha256": digest(content),
        },
    ]}
    files_bytes = json.dumps(files).encode()
    (folder / "FILES.json").write_bytes(files_bytes)
    manifest = {
        "collection_info": {"namespace": namespace, "name": name, "version": version},
        "file_manifest_file": {"name": "FILES.json", "chksum_sha256": digest(files_bytes)},
    }
    (folder / "MANIFEST.json").write_text(json.dumps(manifest))
    (base / f"{fqcn}-{version}.info").mkdir()
    (base / f"{fqcn}-{version}.info" / "GALAXY.yml").write_text("x: 1\n")
    return folder


def write_pins(path: Path, pins: dict[str, str]) -> None:
    lines = ["collections:"]
    for name, version in pins.items():
        lines += [f"  - name: {name}", f"    version: {version}"]
    path.write_text("\n".join(lines) + "\n")


@pytest.fixture
def tree(tmp_path):
    base = tmp_path / "root" / "ansible_collections"
    base.mkdir(parents=True)
    for fqcn, version in PINS.items():
        write_collection(base, fqcn, version)
    requirements = tmp_path / "req.yml"
    write_pins(requirements, PINS)
    return requirements, tmp_path / "root", base


def run(tree_) -> int:
    requirements, root, _ = tree_
    return check.main(["x", str(requirements), str(root)])


def problems(tree_, capsys) -> list[str]:
    """The checker's lines; the run must have failed."""
    assert run(tree_) == 1
    return capsys.readouterr().out.splitlines()


def test_a_sound_tree_passes(tree, capsys):
    assert run(tree) == 0
    assert "collections OK" in capsys.readouterr().out


def test_a_changed_pin_fails(tree, capsys):
    requirements, _, _ = tree
    write_pins(requirements, {**PINS, "ns1.alpha": "1.0.1"})
    out = problems(tree, capsys)
    assert "ns1.alpha: pinned 1.0.1, installed 1.0.0" in out
    assert "ns1.alpha-1.0.0.info: not a pinned collection or its info folder" in out


def test_a_missing_collection_fails(tree, capsys):
    requirements, _, _ = tree
    write_pins(requirements, {**PINS, "ns3.gamma": "3.0.0"})
    assert "ns3.gamma: pinned but not installed" in problems(tree, capsys)


def test_an_extra_collection_fails(tree, capsys):
    _, _, base = tree
    write_collection(base, "ns3.gamma", "3.0.0")
    out = problems(tree, capsys)
    assert "ns3.gamma: installed but not pinned" in out
    assert "ns3.gamma-3.0.0.info: not a pinned collection or its info folder" in out


def test_a_duplicate_pin_fails(tree, capsys):
    requirements, _, _ = tree
    requirements.write_text(requirements.read_text() + "  - name: ns1.alpha\n    version: 1.0.0\n")
    assert "ns1.alpha: pinned more than once in req.yml" in problems(tree, capsys)


def test_a_corrupted_file_fails(tree, capsys):
    _, _, base = tree
    (base / "ns1" / "alpha" / "plugins" / "mod.py").write_text("changed")
    assert problems(tree, capsys) == [
        "ns1.alpha: plugins/mod.py differs from its checksum in FILES.json"
    ]


def test_a_listed_file_that_is_missing_fails(tree, capsys):
    _, _, base = tree
    (base / "ns1" / "alpha" / "plugins" / "mod.py").unlink()
    assert problems(tree, capsys) == ["ns1.alpha: plugins/mod.py is listed but missing"]


def test_an_unlisted_file_fails(tree, capsys):
    _, _, base = tree
    (base / "ns2" / "beta" / "plugins" / "extra.py").write_text("x")
    assert problems(tree, capsys) == ["ns2.beta: plugins/extra.py is not listed in FILES.json"]


def test_a_files_json_that_does_not_match_the_manifest_fails(tree, capsys):
    _, _, base = tree
    files_json = base / "ns2" / "beta" / "FILES.json"
    files_json.write_text(files_json.read_text() + " ")
    assert problems(tree, capsys) == [
        "ns2.beta: FILES.json does not match the checksum in MANIFEST.json"
    ]


def test_a_stray_item_beside_the_collections_fails(tree, capsys):
    _, _, base = tree
    (base / "__pycache__").mkdir()
    (base / "ns1" / "other").mkdir()
    out = problems(tree, capsys)
    assert "__pycache__: not a pinned collection or its info folder" in out
    assert "ns1/other: not a pinned collection" in out
