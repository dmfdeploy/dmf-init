"""The slim approval image: its Dockerfile stage and its release job (D5)."""

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/publish-image.yml").read_text())
JOBS = WORKFLOW["jobs"]
BUILD_STEP = "docker/build-push-action@"


def step(job: str, action: str) -> dict:
    (found,) = [s for s in JOBS[job]["steps"] if s.get("uses", "").startswith(action)]
    return found


def test_job_graph():
    assert set(JOBS) == {"build-push", "build-push-approval", "launcher"}
    assert JOBS["launcher"]["needs"] == "build-push"  # it never waits for the slim job
    assert JOBS["build-push"]["outputs"] == {"digest": "${{ steps.build.outputs.digest }}"}


def test_launcher_image_job_builds_the_default_target():
    assert "target" not in step("build-push", BUILD_STEP)["with"]
    meta = step("build-push", "docker/metadata-action@")["with"]
    assert meta["images"] == "ghcr.io/${{ github.repository }}"


def test_slim_job_builds_the_approval_target_with_its_own_cache_scope():
    build = step("build-push-approval", BUILD_STEP)["with"]
    assert build["target"] == "approval"
    assert build["cache-from"] == "type=gha,scope=approval"
    assert build["cache-to"] == "type=gha,scope=approval,mode=max"
    meta = step("build-push-approval", "docker/metadata-action@")["with"]
    assert meta["images"] == "ghcr.io/${{ github.repository }}-approval"
    assert meta["tags"] == step("build-push", "docker/metadata-action@")["with"]["tags"]


def test_slim_job_uses_the_same_pinned_actions():
    uses = {job: [s["uses"] for s in JOBS[job]["steps"] if "uses" in s] for job in JOBS}
    assert uses["build-push-approval"] == uses["build-push"]
    assert all(re.fullmatch(r".+@[0-9a-f]{40}", action) for action in uses["build-push-approval"])


def test_the_slim_stage_installs_the_two_bounds_that_pyproject_gives():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    assert {"cryptography>=44", "pyyaml>=6,<7"} <= set(pyproject)  # the bounds in the stage
    found = re.findall(r"pip install ([^\\\n]*)", stages()["approval"])
    installs = [text.strip() for text in found]
    assert installs == [
        "--no-cache-dir --no-deps .",
        '--no-cache-dir "cryptography>=44" "pyyaml>=6,<7"',
    ]


def stages() -> dict[str, str]:
    """Each Dockerfile stage's text, by name. The last stage has the name `default`."""
    parts = re.split(r"^(?=FROM )", (ROOT / "Dockerfile").read_text(), flags=re.M)[1:]
    named = {}
    for text in parts:
        found = re.match(r"FROM .* AS (\S+)", text)
        named[found.group(1) if found else "default"] = text
    return named


def test_the_slim_stage_comes_before_the_last_stage_and_holds_only_the_package():
    found = stages()
    assert list(found) == ["frontend-builder", "approval", "default"]  # `default` is the last
    slim = found["approval"]
    for tool in ("ansible", "npm", "node", "apt-get", "curl", "kubectl", "helm", "sops"):
        assert tool not in slim.lower().replace("pip install", "")
    assert "--from=frontend-builder" not in slim
    assert "pip install --no-cache-dir --no-deps ." in slim
    assert 'pip install --no-cache-dir "cryptography>=44" "pyyaml>=6,<7"' in slim
    assert 'CMD ["dmf-audit-owner"]' in slim
    assert 'CMD ["python", "-m", "dmf_init.main"]' in found["default"]
