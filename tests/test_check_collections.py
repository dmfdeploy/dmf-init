"""scripts/check_collections.py: it passes on a sound tree and names each kind of fault."""

import hashlib
import importlib.util
import json
import os
import stat
import textwrap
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
        {"name": "plugins", "ftype": "dir", "chksum_type": None, "chksum_sha256": None},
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
    (base / f"{fqcn}-{version}.info" / "GALAXY.yml").write_text(
        f"name: {name}\nnamespace: {namespace}\nserver: https://galaxy.example/api/\n"
        f"version: {version}\n"
    )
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


# Links, special files and the .info folders

def alpha(tree_) -> Path:
    return tree_[2] / "ns1" / "alpha"


def list_link(folder: Path, name: str, ftype: str, chksum: str | None) -> None:
    """Add a FILES.json entry for a link and keep MANIFEST.json in step."""
    files_json = folder / "FILES.json"
    data = json.loads(files_json.read_text())
    data["files"].append({"name": name, "ftype": ftype, "chksum_type": "sha256" if chksum else None,
                          "chksum_sha256": chksum})
    raw = json.dumps(data).encode()
    files_json.write_bytes(raw)
    manifest = json.loads((folder / "MANIFEST.json").read_text())
    manifest["file_manifest_file"]["chksum_sha256"] = digest(raw)
    (folder / "MANIFEST.json").write_text(json.dumps(manifest))


MOD_SUM = digest(b"module of ns1.alpha")


def test_a_listed_link_to_a_file_in_the_collection_passes(tree, capsys):
    (alpha(tree) / "plugins" / "alias.py").symlink_to("mod.py")
    list_link(alpha(tree), "plugins/alias.py", "file", MOD_SUM)
    assert run(tree) == 0


def test_a_dangling_link_fails(tree, capsys):
    (alpha(tree) / "plugins" / "alias.py").symlink_to("gone.py")
    list_link(alpha(tree), "plugins/alias.py", "file", MOD_SUM)
    assert problems(tree, capsys) == ["ns1.alpha: plugins/alias.py is a link that does not resolve"]


def test_a_link_out_of_the_collection_fails(tree, capsys):
    outside = tree[2] / "ns2" / "beta" / "plugins" / "mod.py"  # same bytes? no: use own bytes
    outside.write_bytes(b"module of ns1.alpha")
    (alpha(tree) / "plugins" / "alias.py").symlink_to(outside)
    list_link(alpha(tree), "plugins/alias.py", "file", MOD_SUM)
    out = problems(tree, capsys)
    assert "ns1.alpha: plugins/alias.py is a link that leaves the collection" in out


def test_an_unlisted_link_fails(tree, capsys):
    (alpha(tree) / "plugins" / "alias.py").symlink_to("mod.py")
    assert problems(tree, capsys) == [
        "ns1.alpha: plugins/alias.py is a link and is not listed in FILES.json"
    ]


def test_an_unlisted_link_to_a_folder_with_an_unlisted_file_fails(tree, capsys):
    (alpha(tree) / "plugins" / "more").mkdir()
    (alpha(tree) / "plugins" / "more" / "hidden.py").write_text("x")
    (alpha(tree) / "alias").symlink_to("plugins")
    out = problems(tree, capsys)
    assert "ns1.alpha: alias is a link and is not listed in FILES.json" in out
    assert "ns1.alpha: plugins/more/hidden.py is not listed in FILES.json" in out


def test_a_link_to_a_folder_listed_as_a_file_fails(tree, capsys):
    (alpha(tree) / "alias").symlink_to("plugins")
    list_link(alpha(tree), "alias", "file", MOD_SUM)
    assert problems(tree, capsys) == ["ns1.alpha: alias is a link to a dir, listed as file"]


def test_a_listed_link_whose_target_bytes_differ_fails(tree, capsys):
    (alpha(tree) / "plugins" / "alias.py").symlink_to("mod.py")
    list_link(alpha(tree), "plugins/alias.py", "file", digest(b"other"))
    assert problems(tree, capsys) == [
        "ns1.alpha: plugins/alias.py is a link whose target differs from its checksum in FILES.json"
    ]


def test_a_fifo_fails(tree, capsys):
    os.mkfifo(alpha(tree) / "plugins" / "pipe")
    assert problems(tree, capsys) == ["ns1.alpha: plugins/pipe is a special file"]


def test_an_info_entry_that_is_a_file_fails(tree, capsys):
    info = tree[2] / "ns1.alpha-1.0.0.info"
    (info / "GALAXY.yml").unlink()
    info.rmdir()
    info.write_text("x")
    assert problems(tree, capsys) == ["ns1.alpha-1.0.0.info: is a file, not a folder"]


def test_an_info_entry_that_is_a_link_fails(tree, capsys):
    info = tree[2] / "ns1.alpha-1.0.0.info"
    (info / "GALAXY.yml").unlink()
    info.rmdir()
    info.symlink_to(tree[2] / "ns2.beta-2.1.0.info")
    assert problems(tree, capsys) == ["ns1.alpha-1.0.0.info: is a link, not a folder"]


def test_an_info_folder_with_an_extra_file_fails(tree, capsys):
    (tree[2] / "ns1.alpha-1.0.0.info" / "extra").write_text("x")
    assert problems(tree, capsys) == [
        "ns1.alpha-1.0.0.info: must hold exactly one regular file, GALAXY.yml"
    ]


def test_an_info_folder_whose_galaxy_yml_is_a_link_fails(tree, capsys):
    galaxy = tree[2] / "ns1.alpha-1.0.0.info" / "GALAXY.yml"
    galaxy.unlink()
    galaxy.symlink_to(tree[2] / "ns2.beta-2.1.0.info" / "GALAXY.yml")
    assert problems(tree, capsys) == [
        "ns1.alpha-1.0.0.info: must hold exactly one regular file, GALAXY.yml"
    ]


def test_an_info_folder_for_a_version_that_is_not_pinned_fails(tree, capsys):
    (tree[2] / "ns1.alpha-0.9.0.info").mkdir()
    (tree[2] / "ns1.alpha-0.9.0.info" / "GALAXY.yml").write_text("x")
    assert problems(tree, capsys) == [
        "ns1.alpha-0.9.0.info: not a pinned collection or its info folder"
    ]


def test_a_collection_folder_that_is_a_link_fails(tree, capsys):
    _, _, base = tree
    other = base / "ns1" / "alpha"
    moved = base / "ns1" / "alpha-real"
    other.rename(moved)
    other.symlink_to(moved)
    out = problems(tree, capsys)
    assert "ns1/alpha: is a link, not a folder" in out


# The info records

def galaxy(tree_, text: str) -> None:
    (tree_[2] / "ns1.alpha-1.0.0.info" / "GALAXY.yml").write_text(text)


def test_a_missing_info_folder_fails(tree, capsys):
    (tree[2] / "ns1.alpha-1.0.0.info" / "GALAXY.yml").unlink()
    (tree[2] / "ns1.alpha-1.0.0.info").rmdir()
    assert problems(tree, capsys) == ["ns1.alpha-1.0.0.info: info folder is missing"]


@pytest.mark.parametrize("text", ["- a\n- b\n", "just text\n", "", "a: [unclosed\n"])
def test_a_galaxy_yml_that_is_not_a_mapping_fails(tree, capsys, text):
    galaxy(tree, text)
    assert problems(tree, capsys) == ["ns1.alpha-1.0.0.info: GALAXY.yml is not a readable mapping"]


@pytest.mark.parametrize("key,text", [
    ("version", "name: alpha\nnamespace: ns1\nversion: 0.9.0\n"),
    ("name", "name: other\nnamespace: ns1\nversion: 1.0.0\n"),
    ("namespace", "name: alpha\nnamespace: nsX\nversion: 1.0.0\n"),
    ("version", "name: alpha\nnamespace: ns1\n"),
])
def test_a_galaxy_yml_that_does_not_match_the_pin_fails(tree, capsys, key, text):
    galaxy(tree, text)
    out = problems(tree, capsys)
    assert len(out) == 1 and out[0].startswith(f"ns1.alpha-1.0.0.info: GALAXY.yml {key} is ")


def test_a_link_loop_is_a_problem_not_a_traceback(tree, capsys):
    plugins = alpha(tree) / "plugins"
    (plugins / "a.py").symlink_to("b.py")
    (plugins / "b.py").symlink_to("a.py")
    list_link(alpha(tree), "plugins/a.py", "file", MOD_SUM)
    list_link(alpha(tree), "plugins/b.py", "file", MOD_SUM)
    out = problems(tree, capsys)
    assert any(line.startswith("ns1.alpha: plugins/a.py is a link that ") for line in out)
    assert any(line.startswith("ns1.alpha: plugins/b.py is a link that ") for line in out)


def test_the_success_line_claims_only_what_was_checked(tree, capsys):
    assert run(tree) == 0
    out = capsys.readouterr().out
    assert "each listed file and link matches its checksum" in out
    assert "every file matches" not in out


# Verify targets come from the pins

def test_the_verify_targets_follow_the_pins():
    base = check.verify_commands(PINS)
    assert [c[-1] for c in base] == ["ns1.alpha", "ns2.beta"]
    added = check.verify_commands({**PINS, "ns3.gamma": "3.0.0"})
    assert [c[-1] for c in added] == ["ns1.alpha", "ns2.beta", "ns3.gamma"]
    replaced = check.verify_commands({"ns1.alpha": "1.0.0", "ns9.new": "1.0.0"})
    assert [c[-1] for c in replaced] == ["ns1.alpha", "ns9.new"]


def fake_galaxy(tmp_path: Path, monkeypatch, exit_code: int, log: Path) -> None:
    script = tmp_path / "bin" / "ansible-galaxy"
    script.parent.mkdir()
    script.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        echo "$ANSIBLE_COLLECTIONS_PATH $*" >> {log}
        [ "$4" = "ns2.beta" ] && exit {exit_code}
        exit 0
    """))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{script.parent}{os.pathsep}{os.environ['PATH']}")


def test_verify_runs_for_every_pin_and_a_failure_fails_the_run(tree, tmp_path, monkeypatch, capsys):
    log = tmp_path / "calls.txt"
    fake_galaxy(tmp_path, monkeypatch, 1, log)
    requirements, root, _ = tree
    assert check.main(["x", "--verify", str(requirements), str(root)]) == 1
    calls = log.read_text().splitlines()
    assert [c.split()[-1] for c in calls] == ["ns1.alpha", "ns2.beta"]
    assert all(c.startswith(f"{root} ") for c in calls)
    assert "ns2.beta: ansible-galaxy collection verify failed" in capsys.readouterr().out


def test_verify_passing_gives_exit_zero(tree, tmp_path, monkeypatch):
    fake_galaxy(tmp_path, monkeypatch, 0, tmp_path / "calls.txt")
    requirements, root, _ = tree
    assert check.main(["x", "--verify", str(requirements), str(root)]) == 0


def test_verify_does_not_run_when_the_checks_fail(tree, tmp_path, monkeypatch):
    log = tmp_path / "calls.txt"
    fake_galaxy(tmp_path, monkeypatch, 0, log)
    requirements, root, base = tree
    (base / "ns1" / "alpha" / "plugins" / "mod.py").write_text("changed")
    assert check.main(["x", "--verify", str(requirements), str(root)]) == 1
    assert not log.exists()
