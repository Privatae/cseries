#!/usr/bin/env python3
"""Gate: what real Chromium sends for a page load, read the way the Host reads
it (server/middleware/owner_session.user_navigation).

A page the person opens (a click on a link, typing the address) restarts the
session's idle hour; a page a script opens by itself, a frame and a fetch do
not. This serves a page on loopback and records the fetch metadata Chromium
sends for each:

  - a click on a link (real input)                 -> counts
  - the address opened directly (goto, Site none)  -> counts
  - a navigation a timer starts, no user input     -> does not
  - an iframe, a fetch                              -> do not

Needs Playwright + Chromium; no pod, no DB. Run:

  python3 scripts/test_page_load_use_chromium.py
"""
from __future__ import annotations

import http.server
import socket
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server.middleware.owner_session import user_navigation  # noqa: E402

SEEN: dict[str, list] = {}
PAGES = {
    "/start": '<a id="go" href="/clicked">go</a>',
    "/timer": "<script>setTimeout(() => { location.href = '/scripted'; }, 50)</script>",
    "/framer": '<iframe src="/framed"></iframe><script>fetch("/fetched")</script>',
}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        SEEN.setdefault(self.path, []).append(
            [(k.lower().encode(), v.encode()) for k, v in self.headers.items()])
        body = PAGES.get(self.path, "ok").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def counts(path):
    return [user_navigation({"type": "http", "method": "GET", "path": path, "headers": h})
            for h in SEEN.get(path, [])]


def main() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))      # loopback on purpose: the only client is this process's Chromium
        port = s.getsockname()[1]
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page()
        pg.goto(base + "/start")
        pg.click("#go")
        pg.wait_for_url(base + "/clicked")
        pg.goto(base + "/timer")
        pg.wait_for_url(base + "/scripted")
        pg.goto(base + "/framer")
        pg.wait_for_function("document.querySelector('iframe').contentDocument.readyState === 'complete'")
        pg.wait_for_timeout(300)
        b.close()
    srv.shutdown()
    want = {"/start": [True], "/clicked": [True], "/scripted": [False], "/framed": [False], "/fetched": [False]}
    fails = 0
    for path, expect in want.items():
        got = counts(path)
        ok = got == expect
        fails += not ok
        print(("  ok    " if ok else "  FAIL  ") + f"{path}: counts as use {expect}" + ("" if ok else f" — got {got}"))
    print("PASS page_load_use" if not fails else f"FAIL page_load_use: {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
