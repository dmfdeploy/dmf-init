"""Release smoke check (G10), run against real images.

The plan section "Release smoke check (G10)" lists four ways an image can fail the check. Each
test builds a small image from the slim image, from the Dockerfiles in `tests/smoke_images/`,
that breaks one rule, and expects the check to fail. Two more tests expect the check to pass
on the two images that CI builds.

The tests need docker and the names of two built images, in `DMF_SMOKE_IMAGE_SLIM` and
`DMF_SMOKE_IMAGE_LAUNCHER`. Without them they skip, so the local suite needs no docker. CI sets
`DMF_SMOKE_REQUIRE=1`, which turns a skip into a failure.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("smoke", ROOT / "scripts/release_smoke_check.py")
smoke = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = smoke
spec.loader.exec_module(smoke)

IMAGES = ROOT / "tests/smoke_images"
SLIM, LAUNCHER = os.environ.get("DMF_SMOKE_IMAGE_SLIM"), os.environ.get("DMF_SMOKE_IMAGE_LAUNCHER")
REQUIRE = os.environ.get("DMF_SMOKE_REQUIRE") == "1"


@pytest.fixture(autouse=True)
def docker_and_images():
    if shutil.which("docker") and SLIM and LAUNCHER:
        return
    message = "needs docker, DMF_SMOKE_IMAGE_SLIM and DMF_SMOKE_IMAGE_LAUNCHER"
    pytest.fail(message) if REQUIRE else pytest.skip(message)


def derive(name: str) -> str:
    """Build the image of `tests/smoke_images/<name>.Dockerfile` on the slim image."""
    tag = f"smoke-{name}:test"
    build = ["docker", "build", "-q", "-t", tag, "--build-arg", f"BASE={SLIM}",
             "-f", str(IMAGES / f"{name}.Dockerfile"), str(IMAGES)]
    subprocess.run(build, check=True, stdout=subprocess.DEVNULL)
    return tag


def passes(entry_point: str, image: str) -> bool:
    return smoke.main([entry_point, image, "--timeout", "60"]) == 0


def test_the_launcher_image_passes():
    assert passes("launcher", LAUNCHER)


def test_the_slim_image_passes_for_both_entry_points():
    assert passes("audit-owner", SLIM)
    assert passes("approval", SLIM)


def test_a_slim_image_without_cryptography_fails_only_at_the_approval_service():
    image = derive("missing-cryptography")
    assert passes("audit-owner", image)  # the default command alone passes this image
    assert not passes("approval", image)


def test_an_entry_point_without_its_configuration_fails():
    assert not passes("audit-owner", derive("no-configuration"))


def test_an_entry_point_that_only_prints_help_text_fails():
    assert not passes("audit-owner", derive("help-only"))


def test_an_entry_point_that_exits_with_status_0_fails():
    assert not passes("audit-owner", derive("early-exit"))
