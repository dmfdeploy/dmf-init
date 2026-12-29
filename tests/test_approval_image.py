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
    assert {"cryptography>=47.0.0", "pyyaml>=6,<7"} <= set(pyproject)  # the bounds in the stage
    found = re.findall(r"pip install ([^\\\n]*)", stages()["approval"])
    installs = [text.strip() for text in found]
    assert installs == [
        "--no-cache-dir --no-deps .",
        '--no-cache-dir "cryptography>=47.0.0" "pyyaml>=6,<7"',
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
    # `default` is the last stage.
    assert list(found) == ["collections-source", "frontend-builder", "approval", "default"]
    slim = found["approval"]
    for tool in ("ansible", "npm", "node", "apt-get", "curl", "kubectl", "helm", "sops"):
        assert tool not in slim.lower().replace("pip install", "")
    assert "--from=frontend-builder" not in slim
    assert "pip install --no-cache-dir --no-deps ." in slim
    assert 'pip install --no-cache-dir "cryptography>=47.0.0" "pyyaml>=6,<7"' in slim
    assert 'CMD ["dmf-audit-owner"]' in slim
    assert 'CMD ["python", "-m", "dmf_init.main"]' in found["default"]


SMOKE = "scripts/release_smoke_check.py"
SMOKE_PLATFORMS = ("linux/amd64", "linux/arm64")


def smoke_steps(job: str) -> list[tuple[int, dict]]:
    """The steps of the job that run the release smoke check (G10), with their positions."""
    return [(i, s) for i, s in enumerate(JOBS[job]["steps"]) if SMOKE in s.get("run", "")]


def test_each_build_job_checks_the_image_it_pushed_by_digest_for_each_platform():
    for job, entry_points in {"build-push": 1, "build-push-approval": 2}.items():
        steps = JOBS[job]["steps"]
        (pushed,) = [i for i, s in enumerate(steps) if s.get("id") == "build"]
        assert steps[pushed]["uses"].startswith(BUILD_STEP)
        assert JOBS[job]["outputs"] == {"digest": "${{ steps.build.outputs.digest }}"}
        checks = smoke_steps(job)
        assert len(checks) == len(SMOKE_PLATFORMS)
        for (at, check), platform in zip(checks, SMOKE_PLATFORMS, strict=True):
            assert at > pushed  # a failed check fails the job, so its digest output never leaves
            assert check["env"]["IMAGE"].endswith("@${{ steps.build.outputs.digest }}")
            assert check["run"].count(f"--platform {platform}") == entry_points
            assert "timeout-minutes" in check and "secrets" not in str(check)
            # A failed check must fail the job, and nothing may skip it.
            assert check.get("continue-on-error", False) is False
            assert check.get("if") == steps[pushed].get("if")
        assert JOBS[job].get("continue-on-error", False) is False


def test_the_check_runs_the_entry_points_of_the_image_it_checks():
    def run_of(job: str) -> str:
        return "".join(s["run"] for _, s in smoke_steps(job))

    assert "launcher" in run_of("build-push") and "approval" not in run_of("build-push")
    assert "audit-owner" in run_of("build-push-approval")
    assert " approval " in run_of("build-push-approval")


def test_the_launcher_job_needs_only_the_launcher_build_job():
    assert JOBS["launcher"]["needs"] == "build-push"
    assert "build-push-approval" not in str(JOBS["launcher"])
