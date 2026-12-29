"""Check the installed Ansible collections against the pins in requirements-collections.yml.

Usage: check_collections.py REQUIREMENTS_YML COLLECTIONS_ROOT

COLLECTIONS_ROOT is the folder that holds `ansible_collections/`. The script prints one line
per problem and exits 1 if there is any. It prints one line and exits 0 when all is well.
"""

import hashlib
import json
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


def read_installed(base: Path, problems: list[str]) -> dict[str, tuple[str, Path]]:
    """Return {namespace.name: (version, folder)} read from each MANIFEST.json."""
    installed: dict[str, tuple[str, Path]] = {}
    for manifest in sorted(base.glob("*/*/MANIFEST.json")):
        info = json.loads(manifest.read_text())["collection_info"]
        fqcn = f"{info['namespace']}.{info['name']}"
        if manifest.parent.relative_to(base).as_posix() != fqcn.replace(".", "/"):
            problems.append(f"{manifest.parent}: folder does not match its manifest ({fqcn})")
        installed[fqcn] = (info["version"], manifest.parent)
    return installed


def check_files(fqcn: str, folder: Path, problems: list[str]) -> None:
    manifest = json.loads((folder / "MANIFEST.json").read_text())
    files_json = folder / "FILES.json"
    if not files_json.is_file():
        problems.append(f"{fqcn}: FILES.json is missing")
        return
    if sha256(files_json) != manifest["file_manifest_file"]["chksum_sha256"]:
        problems.append(f"{fqcn}: FILES.json does not match the checksum in MANIFEST.json")
    listed = {}
    for item in json.loads(files_json.read_text())["files"]:
        if item["ftype"] == "file":
            listed[item["name"]] = item["chksum_sha256"]
    for name, expected in sorted(listed.items()):
        path = folder / name
        if not path.is_file():
            problems.append(f"{fqcn}: {name} is listed but missing")
        elif sha256(path) != expected:
            problems.append(f"{fqcn}: {name} differs from its checksum in FILES.json")
    own = {"MANIFEST.json", "FILES.json"}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        name = path.relative_to(folder).as_posix()
        if name not in listed and name not in own:
            problems.append(f"{fqcn}: {name} is not listed in FILES.json")


def check_inventory(base: Path, pins: dict[str, str], problems: list[str]) -> None:
    allowed = set()
    for fqcn, version in pins.items():
        namespace, name = fqcn.split(".")
        allowed.add(f"{namespace}/{name}")
        allowed.add(f"{namespace}.{name}-{version}.info")
    for path in sorted(base.iterdir()):
        if path.name in {p.split("/")[0] for p in allowed if "/" in p}:
            for child in sorted(path.iterdir()):
                if f"{path.name}/{child.name}" not in allowed:
                    problems.append(f"{path.name}/{child.name}: not a pinned collection")
        elif path.name not in allowed:
            problems.append(f"{path.name}: not a pinned collection or its info folder")


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    requirements, root = Path(argv[1]), Path(argv[2])
    base = root / "ansible_collections"
    problems: list[str] = []
    pins = read_pins(requirements, problems)
    installed = read_installed(base, problems) if base.is_dir() else {}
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
    if base.is_dir():
        check_inventory(base, pins, problems)
    else:
        problems.append(f"{base}: not found")
    for line in problems:
        print(line)
    if problems:
        return 1
    print(f"collections OK: {len(pins)} pinned, all installed, every file matches its checksum")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
