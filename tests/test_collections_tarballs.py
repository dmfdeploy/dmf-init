"""Static check: collections/, its SHA256SUMS and requirements-collections.yml agree.

The image installs the pinned collections from the tarballs in `collections/`. Each pin
needs a tarball named `<namespace>-<name>-<version>.tar.gz` and a line in SHA256SUMS.
An empty SHA256SUMS (comment lines only) is the state before the tarballs are added.

Fix a failure by running the update command in requirements-collections.yml.
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def pinned_names():
    pins = yaml.safe_load((ROOT / "requirements-collections.yml").read_text(encoding="utf-8"))
    return {f"{c['name'].replace('.', '-')}-{c['version']}.tar.gz" for c in pins["collections"]}


def listed_names():
    lines = (ROOT / "collections" / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    entries = [line for line in lines if line.strip() and not line.startswith("#")]
    return {line.split(None, 1)[1].lstrip("*") for line in entries}


def test_tarballs_sums_and_pins_agree():
    on_disk = {p.name for p in (ROOT / "collections").glob("*.tar.gz")}
    listed = listed_names()
    assert listed <= pinned_names(), f"not pinned: {sorted(listed - pinned_names())}"
    assert on_disk <= listed, f"no digest for: {sorted(on_disk - listed)}"
    if listed or on_disk:
        assert listed == pinned_names() == on_disk


def test_dockerfile_installs_collections_offline_from_tarballs():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    check = text.find("sha256sum -c SHA256SUMS")
    install = text.find("ansible-galaxy collection install --offline")
    assert 0 <= check < install, "verify SHA256SUMS before the offline install"
    line = text[install : text.find(";", install)]
    assert "ANSIBLE_GALAXY_SERVER=http://127.0.0.1:9/" in text[check:install] + line
    assert "collections/*.tar.gz" in line
    assert "collection install -r requirements-collections.yml" not in text
