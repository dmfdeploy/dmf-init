"""Check the installed Ansible collections against the pins in requirements-collections.yml.

Usage: check_collections.py [--verify] REQUIREMENTS_YML COLLECTIONS_ROOT

COLLECTIONS_ROOT is the folder that holds `ansible_collections/`. The script prints one line
per problem and exits 1 if there is any. It prints one line and exits 0 when all is well.

What the checks cover: each pinned collection is installed at its pinned version; each
file and link that its FILES.json lists matches its checksum and type; nothing unlisted
is present; and each pin has an `<namespace>.<name>-<version>.info` folder whose
GALAXY.yml names that namespace, name and version. Directories that FILES.json lists
need not exist. The checks do not authenticate the content against the upstream source.
With --verify it then runs `ansible-galaxy collection verify --offline` for every pinned
collection, searching only COLLECTIONS_ROOT, and exits 1 if any of them fails.
"""

import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import yaml


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_pins(requirements: Path, problems: list[str]) -> dict[str, str]:
    pins: dict[str, str] = {}
    for entry in yaml.safe_load(requirements.read_text())["collections"]:
        name, version = entry["name"], str(entry["version"])
        if name in pins:
            problems.append(f"{name}: pinned more than once in {requirements.name}")
        pins[name] = version
    return pins


def kind(path: Path) -> str:
    """The entry's own type, never following a link."""
    mode = path.lstat().st_mode
    for test, label in ((stat.S_ISLNK, "link"), (stat.S_ISREG, "file"), (stat.S_ISDIR, "dir")):
        if test(mode):
            return label
    return "special file"


def read_installed(base: Path, problems: list[str]) -> dict[str, tuple[str, Path]]:
    """Return {namespace.name: (version, folder)} read from each MANIFEST.json."""
    installed: dict[str, tuple[str, Path]] = {}
    for manifest in sorted(base.glob("*/*/MANIFEST.json")):
        folder = manifest.parent
        if kind(folder) != "dir" or kind(folder.parent) != "dir" or kind(manifest) != "file":
            continue  # reported by check_inventory and check_files
        info = json.loads(manifest.read_text())["collection_info"]
        fqcn = f"{info['namespace']}.{info['name']}"
        if folder.relative_to(base).as_posix() != fqcn.replace(".", "/"):
            problems.append(f"{folder}: folder does not match its manifest ({fqcn})")
        installed[fqcn] = (info["version"], folder)
    return installed


def entries(folder: Path):
    """Yield (relative name, path) for everything under folder. Links are not followed."""
    for path in sorted(folder.iterdir()):
        yield path.relative_to(folder).as_posix(), path
        if kind(path) == "dir":
            for name, child in entries(path):
                yield f"{path.name}/{name}", child


def link_problem(folder: Path, path: Path, item) -> str | None:
    """A link passes if it is listed, resolves inside this collection and matches its entry."""
    if item is None:
        return "is a link and is not listed in FILES.json"
    try:
        target = path.resolve()
        if not target.exists():
            return "is a link that does not resolve"
        if folder.resolve() not in target.parents:
            return "is a link that leaves the collection"
        if kind(target) != item["ftype"]:
            return f"is a link to a {kind(target)}, listed as {item['ftype']}"
        if item["ftype"] == "file" and sha256(target) != item["chksum_sha256"]:
            return "is a link whose target differs from its checksum in FILES.json"
    except (OSError, RuntimeError) as error:  # a link loop, or a target that cannot be read
        return f"is a link that cannot be resolved ({error.__class__.__name__})"
    return None


def entry_problem(folder: Path, name: str, path: Path, listed: dict) -> str | None:
    found = kind(path)
    if name in ("MANIFEST.json", "FILES.json"):
        return None if found == "file" else f"is a {found}, not a regular file"
    if found == "special file":
        return "is a special file"
    if found == "link":
        return link_problem(folder, path, listed.get(name))
    if name not in listed:
        return "is not listed in FILES.json"
    if listed[name]["ftype"] != found:
        return f"is a {found}, listed as {listed[name]['ftype']}"
    if found == "file" and sha256(path) != listed[name]["chksum_sha256"]:
        return "differs from its checksum in FILES.json"
    return None


def check_files(fqcn: str, folder: Path, problems: list[str]) -> None:
    manifest = json.loads((folder / "MANIFEST.json").read_text())
    files_json = folder / "FILES.json"
    if not os.path.lexists(files_json) or kind(files_json) != "file":
        problems.append(f"{fqcn}: FILES.json is missing or not a regular file")
        return
    if sha256(files_json) != manifest["file_manifest_file"]["chksum_sha256"]:
        problems.append(f"{fqcn}: FILES.json does not match the checksum in MANIFEST.json")
    listed = {item["name"]: item for item in json.loads(files_json.read_text())["files"]}
    seen = set()
    for name, path in entries(folder):
        seen.add(name)
        if message := entry_problem(folder, name, path, listed):
            problems.append(f"{fqcn}: {name} {message}")
    for name, item in sorted(listed.items()):
        if item["ftype"] in ("file", "link") and name not in seen:
            problems.append(f"{fqcn}: {name} is listed but missing")


def check_info(entry: Path, fqcn: str, version: str, problems: list[str]) -> None:
    """The info folder holds one regular GALAXY.yml that names the pinned collection."""
    if kind(entry) != "dir":
        problems.append(f"{entry.name}: is a {kind(entry)}, not a folder")
        return
    if [(c.name, kind(c)) for c in entry.iterdir()] != [("GALAXY.yml", "file")]:
        problems.append(f"{entry.name}: must hold exactly one regular file, GALAXY.yml")
        return
    namespace, name = fqcn.split(".")
    try:
        data = yaml.safe_load((entry / "GALAXY.yml").read_text())
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        data = None
    if not isinstance(data, dict):
        problems.append(f"{entry.name}: GALAXY.yml is not a readable mapping")
        return
    for key, expected in (("namespace", namespace), ("name", name), ("version", version)):
        if str(data.get(key)) != expected:
            found = data.get(key)
            problems.append(f"{entry.name}: GALAXY.yml {key} is {found!r}, pinned {expected!r}")


def check_collection_folders(path: Path, names: set[str], problems: list[str]) -> None:
    """The namespace folder holds only pinned collection folders."""
    for child in sorted(path.iterdir()):
        if child.name not in names:
            problems.append(f"{path.name}/{child.name}: not a pinned collection")
        elif kind(child) != "dir":
            problems.append(f"{path.name}/{child.name}: is a {kind(child)}, not a folder")


def check_inventory(base: Path, pins: dict[str, str], problems: list[str]) -> None:
    infos: dict[str, tuple[str, str]] = {}
    names: dict[str, set[str]] = {}
    for fqcn, version in pins.items():
        namespace, name = fqcn.split(".")
        names.setdefault(namespace, set()).add(name)
        infos[f"{fqcn}-{version}.info"] = (fqcn, version)
    for info_name, (fqcn, version) in sorted(infos.items()):
        if os.path.lexists(base / info_name):
            check_info(base / info_name, fqcn, version, problems)
        else:
            problems.append(f"{info_name}: info folder is missing")
    for path in sorted(base.iterdir()):
        if path.name in infos:
            continue
        if path.name not in names:
            problems.append(f"{path.name}: not a pinned collection or its info folder")
        elif kind(path) != "dir":
            problems.append(f"{path.name}: is a {kind(path)}, not a folder")
        else:
            check_collection_folders(path, names[path.name], problems)


def verify_commands(pins: dict[str, str]) -> list[list[str]]:
    """One offline verify command per pin: the targets come from the same pins as the checks."""
    return [["ansible-galaxy", "collection", "verify", "--offline", fqcn] for fqcn in sorted(pins)]


def run_verify(pins: dict[str, str], root: Path) -> int:
    env = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(root)}
    failed = 0
    for command in verify_commands(pins):
        print("+ " + " ".join(command), flush=True)
        if subprocess.run(command, env=env).returncode != 0:
            print(f"{command[-1]}: ansible-galaxy collection verify failed")
            failed += 1
    return failed


def check_all(requirements: Path, base: Path) -> tuple[dict[str, str], list[str]]:
    problems: list[str] = []
    pins = read_pins(requirements, problems)
    if not base.is_dir():
        return pins, problems + [f"{base}: not found"]
    installed = read_installed(base, problems)
    for fqcn, version in sorted(pins.items()):
        if fqcn not in installed:
            problems.append(f"{fqcn}: pinned but not installed")
        elif installed[fqcn][0] != version:
            problems.append(f"{fqcn}: pinned {version}, installed {installed[fqcn][0]}")
    for fqcn, (_, folder) in sorted(installed.items()):
        if fqcn not in pins:
            problems.append(f"{fqcn}: installed but not pinned")
        else:
            check_files(fqcn, folder, problems)
    check_inventory(base, pins, problems)
    return pins, problems


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if a != "--verify"]
    verify = len(args) != len(argv) - 1
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    requirements, root = Path(args[0]), Path(args[1])
    pins, problems = check_all(requirements, root / "ansible_collections")
    for line in problems:
        print(line)
    if problems:
        return 1
    print(
        f"collections OK: {len(pins)} pinned, all installed at the pinned version; "
        "each listed file and link matches its checksum and each info record matches its pin"
    )
    return 1 if verify and run_verify(pins, root) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
