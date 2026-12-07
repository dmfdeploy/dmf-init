"""The smoke check picks the manifest of one platform from an image index, with no docker."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("smoke", ROOT / "scripts/release_smoke_check.py")
smoke = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = smoke
spec.loader.exec_module(smoke)

INDEX = {"manifests": [
    {"digest": "sha256:aaa", "platform": {"os": "linux", "architecture": "amd64"}},
    {"digest": "sha256:bbb", "platform": {"os": "linux", "architecture": "arm64"}},
    {"digest": "sha256:ccc", "platform": {"os": "unknown", "architecture": "unknown"}},
]}


def fake_run(index):
    def run(argv, **kwargs):
        out = json.dumps(index) if "inspect" in argv else ""
        run.calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, out, "")
    run.calls = []
    return run


def test_pick_pulls_and_returns_the_digest_of_the_platform(monkeypatch):
    run = fake_run(INDEX)
    monkeypatch.setattr(smoke.subprocess, "run", run)
    assert smoke.platform_image("r/i@sha256:0", "linux/arm64") == "r/i@sha256:bbb"
    assert run.calls[-1] == ["docker", "pull", "--platform", "linux/arm64", "r/i@sha256:bbb"]


def test_pick_fails_when_only_attestations_match(monkeypatch):
    monkeypatch.setattr(smoke.subprocess, "run", fake_run({"manifests": INDEX["manifests"][2:]}))
    with pytest.raises(smoke.SmokeFailure):
        smoke.platform_image("r/i@sha256:0", "linux/arm64")
