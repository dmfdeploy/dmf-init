"""The page's proposed passkey name must pass the service's own label rule (case 53).

Node runs the page's `proposeLabel` over user agents, and Python checks each answer with
`check_label`, so the two copies of the rule can't drift apart unseen.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dmf_init.approval.approve_flow import FlowRefused
from dmf_init.approval.enrollment import check_label

PAGE = Path(__file__).parent.parent / "src" / "dmf_init" / "approval" / "page"
WEBKIT = "AppleWebKit/605.1.15"
BLINK = "AppleWebKit/537.36"
AGENTS = [
    f"Mozilla/5.0 (iPad; CPU OS 17_5 like Mac OS X) {WEBKIT} Version/17.5 Mobile/15E148",
    f"Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) {WEBKIT} CriOS/126.0 Mobile/15E148",
    f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) {WEBKIT} Version/17.5 Safari/605.1.15",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:127.0) Gecko/20100101 Firefox/127.0",
    f"Mozilla/5.0 (Linux; Android 14; SM-S918B) {BLINK} SamsungBrowser/25.0 Chrome/121.0",
    f"Mozilla/5.0 (Linux; Android 14; SM-S918B) {BLINK} Chrome/126.0.0.0 Mobile Safari/537.36",
    f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) {BLINK} Chrome/126.0.0.0 Safari/537.36 Edg/126.0",
    "Mozilla/5.0 (X11; Linux x86_64; rv:127.0) Gecko/20100101 Firefox/127.0",
    "", "curl/8.0",
]


def test_every_proposed_label_passes_check_label():
    node = shutil.which("node")
    assert node, "Node 22.12 or later is required to run the page's tests"
    script = (f"import {{ proposeLabel }} from {json.dumps((PAGE / 'label.js').as_uri())};"
              "const now = new Date(2026, 8, 29, 23, 59);"  # the widest day and time
              "const agents = JSON.parse(process.argv[1]);"
              "console.log(JSON.stringify(agents.map((agent) => proposeLabel(agent, now))));")
    out = subprocess.run([node, "--input-type=module", "-e", script, json.dumps(AGENTS)],
                         capture_output=True, text=True, check=True).stdout
    proposals = json.loads(out)
    assert len(proposals) == len(AGENTS)
    assert "This device, 29 Sep 23.59" in proposals and len(set(proposals)) > 5
    for label in proposals:
        assert check_label(label) == label


def test_the_services_rule_refuses_what_the_page_refuses():
    for wrong in ["", " Mac", ",Mac", "x" * 41, "Mac_Safari", "Mäc"]:
        with pytest.raises(FlowRefused):
            check_label(wrong)
