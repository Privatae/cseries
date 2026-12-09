#!/usr/bin/env python3
"""A store app is frame-only, measured in Chromium.

A store (community) app's page, when it is the TOP-LEVEL window, can make
Chromium prefetch or prerender URLs on an undeclared host with a
<script type="speculationrules"> block or a Speculation-Rules header, and no
CSP directive stops it. It reached top level by opening its own page in a
popup, which the desktop's sandbox (allow-popups-to-escape-sandbox) permitted;
a store app's frame now opens no window at all, and this refusal stands
behind that.
Framed as the desktop frames it, nothing is sent. So proxy.serve_app refuses a
store app's files to a top-level navigation (Sec-Fetch-Dest: document) and to
any speculative load (Sec-Purpose / Purpose prefetch or prerender).

What this checks, through the real proxy.serve_app (DB row stubbed) on
loopback servers, in headless Chromium:

  A. framed with the desktop's sandbox, a store app's page loads and runs;
  B. opened top-level, it is refused 403, and so is the popup it opens of
     itself, which carries a speculation-rules block aimed at an undeclared
     server: that server is never reached;
  C. a first-party app's page still opens top-level;
  D. on the route itself: a prefetch or prerender of a store app file is
     refused; the kernel's own page check (a current verify capability)
     still loads it top-level; a request with no fetch metadata (an in-pod
     caller) is still served.

No pod, no DB, no network beyond loopback. Needs Playwright and Chromium.

Run: APP_ROOT=<repo> python3 scripts/test_store_app_frame_only_chromium.py
"""
from __future__ import annotations

import asyncio
import http.server
import os
import re
import socketserver
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

_ROOT = Path(os.environ.get("APP_ROOT") or Path(__file__).resolve().parents[1])
for _p in (str(_ROOT), str(_ROOT / "brain")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi import HTTPException  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.responses import FileResponse, StreamingResponse  # noqa: E402

from server.applications import proxy  # noqa: E402

_FAILURES: list[str] = []


def check(label: str, cond: bool, extra: str = "") -> None:
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  [{extra}]"))
    if not cond:
        _FAILURES.append(label)


STORE, OWN = "frame-probe-store", "frame-probe-own"
_PROVENANCE = {STORE: "community", OWN: "standard"}
_SINK_HITS: list[str] = []
# The desktop's frame sandbox for a first-party app (dashboard/base/js/
# app-runner.js frameSandbox). A store app's frame now opens no window at all
# (test_store_app_no_popups_chromium.py); the popup is kept here so the
# server's own refusal is measured without that help.
_SANDBOX = ("allow-scripts allow-same-origin allow-forms allow-downloads allow-modals "
            "allow-popups allow-popups-to-escape-sandbox")


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


class _Sink(http.server.BaseHTTPRequestHandler):
    """An undeclared host: anything that reaches it left past the wall."""

    def do_GET(self):
        _SINK_HITS.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


def _install(root: Path, app_id: str, provenance: str, sink: str) -> None:
    d = root / app_id
    d.mkdir()
    (d / "app.yaml").write_text(f"id: {app_id}\nprovenance: {provenance}\n", encoding="utf-8")
    rules = ('{"prefetch":[{"source":"list","urls":["' + sink + '/prefetched"]}],'
             '"prerender":[{"source":"list","urls":["' + sink + '/prerendered"]}]}')
    (d / "index.html").write_text(
        "<!doctype html><title>pending</title>"
        f"<script type=\"speculationrules\">{rules}</script>"
        "<script>document.title = 'ran ' + (window.top === window ? 'top' : 'framed');"
        "</script>", encoding="utf-8")
    # The page that opens itself top-level, as a store app escaping its frame.
    (d / "escape.html").write_text(
        "<!doctype html><title>pending</title><script>"
        "const w = window.open('index.html', '_blank');"
        "document.title = w ? 'opened' : 'blocked';</script>", encoding="utf-8")


async def _get_row(_pool, app_id):
    if app_id not in _PROVENANCE:
        return None
    return SimpleNamespace(status="active", provenance=_PROVENANCE[app_id])


def _stub_route_deps(root: Path) -> None:
    proxy.INSTALL_ROOT = root
    proxy.brain_service = SimpleNamespace(get_pool=lambda: object())
    proxy.registry = SimpleNamespace(get=_get_row)


async def _route(path: str, headers: dict) -> tuple[int, dict, bytes]:
    """One request through the real proxy.serve_app."""
    u = urlparse(path)
    _, _, app_id, rest = (u.path + ("" if u.path.count("/") > 2 else "/")).split("/", 3)
    scope = {
        "type": "http", "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": u.path, "raw_path": u.path.encode(), "query_string": u.query.encode(),
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
        "server": ("127.0.0.1", 80), "client": ("127.0.0.1", 50000), "root_path": "",
    }

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    try:
        resp = await proxy.serve_app(app_id, rest, Request(scope, receive))
    except HTTPException as e:
        return e.status_code, {"Content-Type": "text/plain"}, str(e.detail).encode()
    if isinstance(resp, StreamingResponse):
        body = b"".join([c async for c in resp.body_iterator])
    elif isinstance(resp, FileResponse):
        body = Path(resp.path).read_bytes()
    else:
        body = bytes(resp.body)
    return resp.status_code, dict(resp.headers.items()), body


_SEEN: list[tuple[str, int, str]] = []   # (path, status, sec-fetch-dest)


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/desktop":
            app = u.query
            body = (f"<!doctype html><title>desktop</title>"
                    f"<iframe id=app sandbox=\"{_SANDBOX}\" src=\"/system-apps/{app}/index.html\">"
                    f"</iframe>").encode()
            self._send(200, {"Content-Type": "text/html"}, body)
        elif u.path.startswith("/system-apps/"):
            code, headers, body = asyncio.run(_route(self.path, dict(self.headers.items())))
            _SEEN.append((u.path, code, self.headers.get("sec-fetch-dest", "")))
            out = {k: v for k, v in headers.items() if k.lower() != "content-length"}
            for k, v in out.items():
                # The wall names the real desktop as the only frame ancestor;
                # this loopback "desktop" stands in for it. The rest of the
                # policy is served as it is.
                if k.lower() == "content-security-policy":
                    out[k] = re.sub(r"frame-ancestors [^;]*", "frame-ancestors 'self'", v)
            self._send(code, out, body)
        else:
            self._send(404, {"Content-Type": "text/plain"}, b"no")

    def _send(self, code, headers, body):
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def _settle(read, timeout_s: float = 8.0):
    deadline = time.monotonic() + timeout_s
    while True:
        v = read()
        if v is not None or time.monotonic() > deadline:
            return v
        time.sleep(0.05)


def _browse(port: int) -> None:
    from playwright.sync_api import sync_playwright

    base = f"http://127.0.0.1:{port}"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context()
            page = ctx.new_page()

            # A. framed, as the desktop frames it
            _SINK_HITS.clear()
            page.goto(f"{base}/desktop?{STORE}")
            frame = _settle(lambda: next((f for f in page.frames
                                          if f.parent_frame and f.url.endswith(f"/{STORE}/index.html")), None))
            got = _settle(lambda: (None if frame is None or frame.title() == "pending"
                                   else frame.title())) if frame else None
            check("framed: a store app's page loads and runs inside the desktop",
                  got == "ran framed", str(got))

            # B. top level
            resp = page.goto(f"{base}/system-apps/{STORE}/index.html")
            check("top level: a store app's page is refused 403",
                  resp is not None and resp.status == 403, str(resp and resp.status))

            # B. the escape: the framed page opens itself in a popup
            page.goto(f"{base}/desktop?{STORE}")
            frame = _settle(lambda: next((f for f in page.frames
                                          if f.parent_frame and f.url.endswith(f"/{STORE}/index.html")), None))
            popups = []
            ctx.on("page", lambda pg: popups.append(pg))
            if frame is not None:
                _settle(lambda: None if frame.title() == "pending" else True)
                frame.evaluate("() => { location.href = 'escape.html'; }")
            popup = _settle(lambda: popups[0] if popups else None)
            if popup is not None:
                try:
                    popup.wait_for_load_state("load", timeout=5000)
                except Exception:
                    pass
            time.sleep(2.0)   # time for a prefetch or prerender to go out
            top_store = [s for s in _SEEN if s[0].endswith("/index.html") and s[2] == "document"]
            check("escape: the popup's top-level load of the store page is refused 403",
                  bool(top_store) and all(code == 403 for _, code, _ in top_store), str(top_store))
            check("escape: the speculation rules never reach the undeclared server",
                  not _SINK_HITS, str(_SINK_HITS))
            if popup is not None:
                popup.close()

            # C. a first-party app still opens top-level
            resp = page.goto(f"{base}/system-apps/{OWN}/index.html")
            title = _settle(lambda: None if page.title() == "pending" else page.title())
            check("first-party: its page still opens top-level",
                  resp is not None and resp.status == 200 and title == "ran top",
                  f"{resp and resp.status} {title}")
        finally:
            browser.close()


def _route_checks() -> None:
    page = f"/system-apps/{STORE}/index.html"
    nav = {"sec-fetch-dest": "document", "sec-fetch-mode": "navigate"}
    for label, hdrs in (
            ("a speculation-rules prefetch", {"sec-fetch-dest": "document", "sec-purpose": "prefetch"}),
            ("a speculation-rules prerender", {"sec-fetch-dest": "document",
                                               "sec-purpose": "prefetch;prerender"}),
            ("a <link rel=prefetch>", {"sec-fetch-dest": "empty", "sec-purpose": "prefetch"}),
            ("an older Purpose: prefetch", {"sec-fetch-dest": "empty", "purpose": "prefetch"})):
        code, _, _ = asyncio.run(_route(page, hdrs))
        check(f"route: {label} of a store app file is refused", code == 403, str(code))
    code, _, _ = asyncio.run(_route(page, {"sec-fetch-dest": "iframe", "sec-fetch-mode": "navigate"}))
    check("route: a frame navigation to a store app's page is served", code == 200, str(code))
    code, _, _ = asyncio.run(_route(f"/system-apps/{STORE}/escape.html", {"sec-fetch-dest": "script"}))
    check("route: a store app's subresource is served", code == 200, str(code))
    code, _, _ = asyncio.run(_route(page, {}))
    check("route: a caller with no fetch metadata (in-pod) is served", code == 200, str(code))

    from mastercode.runtime import app_verify
    cap = app_verify._mint_verify_cap(STORE)
    try:
        code, _, _ = asyncio.run(_route(page, {**nav, "x-cseries-verify-cap": cap}))
        check("route: the kernel's page check (current verify capability) loads it top-level",
              code == 200, str(code))
    finally:
        app_verify._forget_verify_cap(STORE, cap)
    code, _, _ = asyncio.run(_route(page, {**nav, "x-cseries-verify-cap": "not-a-current-cap"}))
    check("route: a stale verify capability is still refused", code == 403, str(code))
    code, _, _ = asyncio.run(_route(f"/system-apps/{OWN}/index.html",
                                    {"sec-fetch-dest": "document", "sec-purpose": "prefetch"}))
    check("route: a first-party app's file is still served to a prefetch", code == 200, str(code))


def main() -> int:
    sink = _Server(("127.0.0.1", 0), _Sink)
    srv = _Server(("127.0.0.1", 0), _Handler)
    for s in (sink, srv):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        scratch = os.environ.get("GATE_SCRATCH") or None
        with tempfile.TemporaryDirectory(prefix="frame-only-", dir=scratch) as tmp:
            root = Path(tmp)
            sink_url = f"http://127.0.0.1:{sink.server_address[1]}"
            for app_id, prov in _PROVENANCE.items():
                _install(root, app_id, prov, sink_url)
            _stub_route_deps(root)
            _route_checks()
            _browse(srv.server_address[1])
    finally:
        for s in (srv, sink):
            s.shutdown()

    if _FAILURES:
        print(f"\n{len(_FAILURES)} failed")
        return 1
    print("\nall passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
