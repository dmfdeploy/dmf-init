"""The page's files and how the public listener serves them (D8): headers, content types, no
third-party resource and no browser storage, and the place outside the launcher's mount."""

import re
from pathlib import Path

import pytest
from approval_service_support import Harness

from dmf_init import main
from dmf_init.approval.public_http import PAGE_DIR, PAGE_HEADERS

FILES = sorted(p for p in PAGE_DIR.iterdir() if p.is_file())
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# What the page's own code never uses: another origin, dynamic code, and any place a secret
# could rest or travel (storage, cookies, the address bar, a beacon, an HTML sink).
FORBIDDEN = [r"https?://", r"(?<![\w.])//[a-z]", r"\bimport\(", r"XMLHttpRequest", r"localStorage",
             r"sessionStorage", r"indexedDB", r"document\.cookie", r"\beval\(", r"new Function",
             r"innerHTML", r"outerHTML", r"insertAdjacentHTML", r"sendBeacon", r"WebSocket",
             r"\bconsole\.(log|info|warn|error|debug)\(", r"pushState",
             r"location\.(search|href|assign|replace)"]


def test_the_page_sits_outside_the_launchers_static_app_mount():
    assert PAGE_DIR.is_dir() and main.STATIC_APP_DIR not in (PAGE_DIR, *PAGE_DIR.parents)
    assert PAGE_DIR not in main.STATIC_APP_DIR.parents
    assert {p.name for p in FILES} >= {"index.html", "page.css", "main.js"}


def test_the_files_are_packaged_with_the_slim_image():
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert '"approval/page/*"' in pyproject


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_no_file_loads_a_resource_or_uses_storage(path):
    text = path.read_text()
    for pattern in FORBIDDEN:
        assert not re.search(pattern, text), (path.name, pattern)
    if path.suffix == ".html":
        assert "style=" not in text and not re.search(r"<script(?![^>]*\bsrc=)", text)


def test_the_headers_are_the_plans_and_the_refusal_bytes_are_untouched():
    assert f"Content-Security-Policy: {CSP}" in PAGE_HEADERS
    assert "Referrer-Policy: no-referrer" in PAGE_HEADERS
    assert "'unsafe-inline'" not in PAGE_HEADERS and "'unsafe-eval'" not in PAGE_HEADERS


def test_every_file_is_served_with_its_type_and_the_headers(tmp_path):
    harness = Harness(tmp_path)
    try:
        harness.service.public.static_dir = PAGE_DIR.resolve()
        harness.create()  # a live session, so the static files answer
        types = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
        for path in FILES:
            raw = harness.call("GET", f"/{path.name}")
            head, _, body = raw.partition(b"\r\n\r\n")
            lines = head.decode().split("\r\n")
            assert lines[0] == "HTTP/1.1 200 OK", path.name
            assert f"Content-Type: {types[path.suffix]}" in "\r\n".join(lines), path.name
            for header in ("X-Content-Type-Options: nosniff", "Referrer-Policy: no-referrer",
                           f"Content-Security-Policy: {CSP}"):
                assert header in lines, (path.name, header)
            assert body == path.read_bytes()
        assert harness.call("GET", "/").startswith(b"HTTP/1.1 200 OK")  # index.html
    finally:
        harness.close()


def test_a_successful_session_call_carries_the_headers_and_a_refusal_does_not(tmp_path):
    harness = Harness(tmp_path)
    try:
        session = harness.create()["session"]
        raw = harness.call("POST", "/v1/approve/begin", b'{"session": "%s"}' % session.encode())
        assert raw.startswith(b"HTTP/1.1 200 OK")
        assert f"Content-Security-Policy: {CSP}".encode() in raw
        assert b"Referrer-Policy: no-referrer" in raw
        refused = harness.call("POST", "/v1/approve/begin", b'{"session": "%s"}' % (b"x" * 22))
        assert refused.startswith(b"HTTP/1.1 404") and b"Content-Security-Policy" not in refused
    finally:
        harness.close()
