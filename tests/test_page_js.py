"""Run the page's JavaScript tests under Node (D8-1: the copy format and the checks).

The page's modules use WebCrypto only, so Node imports them unchanged. The test fails, and never
skips, when Node is missing or too old: a green run must mean that the vectors ran.
Python builds the fixture (`page_fixture`), the Node tests read it and check the page's code
against the service's bytes and against the literals of G3 and G9.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import page_fixture

PAGE_TESTS = Path(__file__).parent / "page"
MIN_NODE = (22, 12)  # the first 22.x that imports an ES module from a `.js` file unflagged


def node_version(node: str) -> tuple[int, ...]:
    text = subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout
    return tuple(int(part) for part in re.findall(r"\d+", text)[:2])


def test_the_pages_javascript_passes_under_node(tmp_path):
    node = shutil.which("node")
    assert node, "Node 22.12 or later is required to run the page's tests"
    assert node_version(node) >= MIN_NODE, "Node 22.12 or later is required"
    fixture = tmp_path / "service-fixture.json"
    page_fixture.write(fixture)
    files = sorted(str(p) for p in PAGE_TESTS.glob("*.test.mjs"))
    assert files, "no page tests found"
    run = subprocess.run([node, "--test", *files], capture_output=True, text=True,
                         env={**os.environ, "DMF_SERVICE_FIXTURE": str(fixture)})
    (tmp_path / "node-test.out").write_text(run.stdout + run.stderr)
    assert run.returncode == 0, run.stdout[-4000:] + run.stderr[-2000:]
