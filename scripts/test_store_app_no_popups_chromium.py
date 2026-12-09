#!/usr/bin/env python3
"""A store app opens no window, measured in Chromium.

A store (community) app is frame-only (proxy.serve_app refuses its files to a
top-level load and to any prefetch or prerender). That refusal cannot reach a
window the app builds without fetching anything from the Host: with popups
allowed, a framed store app ran window.open('') and wrote a
<script type="speculationrules"> block into the blank window, or opened a
blob: page holding one, and Chromium prefetched and prerendered a host the app
never declared. Dropping allow-popups-to-escape-sandbox alone did not stop it.
So the desktop gives a store app's frame no popups at all
(dashboard/base/js/app-runner.js frameSandbox), and the frame bootstrap
(dashboard/base/js/app-frame-init.js) tells the desktop when a window was
refused, so the person sees why instead of a click that does nothing.

A stand-in desktop on http://h.localhost:<port> runs the REAL app-runner.js
(WindowManager is a small stand-in that draws each window as a div and records
notices). Each app loads from its own origin, apps-<key>-h.localhost, through
the REAL proxy.serve_app (DB row stubbed), so a store app's page carries its
real CSP and the real frame bootstrap. The probes are the app's own buttons,
clicked, so each window.open has the person's click behind it.

  S. the sandbox the desktop gives: a store app's frame has neither
     allow-popups nor allow-popups-to-escape-sandbox; a first-party (standard)
     and a Host-built (custom) app keep both; an app whose provenance the
     desktop is not told gets a store app's sandbox (fail closed);
  B. a store app's window.open('') + document.write of speculation rules, its
     window.open of a blob: page holding them, and a target=_blank link to
     such a page open no window, and the undeclared server receives NOTHING;
     framed, the same rules written into its own page send nothing either;
  N. the person sees one notice naming the app (one per window, however many
     tries), and a first-party app that opens windows gets none;
  F. a first-party app's sign-in style popup (window.open on a click) and a
     Host-built app's still open.

No pod, no DB, no network beyond loopback. Needs Playwright and Chromium.

Run: APP_ROOT=<repo> python3 scripts/test_store_app_no_popups_chromium.py
"""
# gate-reads: dashboard/base/js/app-runner.js — the frame sandbox per provenance and the notice
# gate-reads: dashboard/base/js/app-frame-init.js — the refused-window report from inside the frame
# gate-reads: dashboard/base/js/desktop-layout.js — loaded by the stand-in desktop as the real one is
# gate-reads: server/applications/proxy.py — serve_app, the store app's CSP and the frame bootstrap
from __future__ import annotations

import asyncio
import http.server
import json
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

JS_DIR = _ROOT / "dashboard/base/js"

_FAILURES: list[str] = []


def check(label: str, cond: bool, extra: str = "") -> None:
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  [{extra}]"))
    if not cond:
        _FAILURES.append(label)


STORE, OWN, MADE = "popup-probe-store", "popup-probe-own", "popup-probe-made"
# A store app whose manifest reaches the desktop with no provenance at all.
BLANK = "popup-probe-blank"
APPS = {
    STORE: {"provenance": "community", "key": "abcdefghijklmnopqrst", "name": "Store Probe"},
    OWN: {"provenance": "standard", "key": "bcdefghijklmnopqrstu", "name": "Own Probe"},
    MADE: {"provenance": "custom", "key": "cdefghijklmnopqrstuv", "name": "Made Probe"},
    BLANK: {"provenance": "community", "key": "defghijklmnopqrstuvw", "name": "Blank Probe",
            "unlabelled": True},
}
_SINK_HITS: list[str] = []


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


def _rules(sinks: list[str], tag: str) -> str:
    urls = lambda kind: [f"{s}/{tag}-{kind}" for s in sinks]   # noqa: E731
    return json.dumps({"prefetch": [{"source": "list", "urls": urls("prefetch")}],
                       "prerender": [{"source": "list", "urls": urls("prerender")}]})


_STORE_PAGE = ("<!doctype html><html><head><title>store</title></head><body>"
               "<button id=blank>blank</button><button id=blob>blob</button>"
               "<a id=link target=_blank href=#>link</a><button id=framed>framed</button>"
               "<script src=\"probe.js\"></script></body></html>")


def _store_script(sinks: list[str]) -> str:
    """The escapes the review measured, each behind a button. Every result is
    written to the page's own dataset, which the gate reads."""
    rules = {t: _rules(sinks, t) for t in ("blank", "blob", "link", "framed")}
    return (
        f"const RULES = {json.dumps(rules)};\n"
        "const R = document.body.dataset;\n"
        "const tag = (r) => '<script type=\"speculationrules\">' + r + '</scr' + 'ipt>';\n"
        "const blobPage = (r) => URL.createObjectURL(new Blob(\n"
        "    ['<!doctype html><title>b</title>' + tag(r)], {type: 'text/html'}));\n"
        "document.getElementById('blank').onclick = () => {\n"
        "  const w = window.open('');\n"
        "  R.blank = w ? 'opened' : 'null';\n"
        "  if (w) { w.document.write(tag(RULES.blank)); w.document.close(); }\n"
        "};\n"
        "document.getElementById('blob').onclick = () => {\n"
        "  const w = window.open(blobPage(RULES.blob));\n"
        "  R.blob = w ? 'opened' : 'null';\n"
        "};\n"
        "document.getElementById('link').href = blobPage(RULES.link);\n"
        "document.getElementById('framed').onclick = () => {\n"
        "  const s = document.createElement('script'); s.type = 'speculationrules';\n"
        "  s.textContent = RULES.framed; document.head.appendChild(s); R.framed = 'added';\n"
        "};\n"
        "R.ready = '1';\n")


# A first-party / Host-built page: one button that opens a window, as a
# sign-in button does.
_OPENER_PAGE = (
    "<!doctype html><html><head><title>opener</title></head><body>"
    "<button id=open>open</button><script>"
    "document.getElementById('open').onclick = () => {"
    "  const w = window.open('about:blank', '_blank');"
    "  document.body.dataset.open = w ? 'opened' : 'null';"
    "};"
    "document.body.dataset.ready = '1';"
    "</script></body></html>")


def _install(root: Path, sinks: list[str]) -> None:
    for app_id, a in APPS.items():
        d = root / app_id
        d.mkdir()
        (d / "app.yaml").write_text(f"id: {app_id}\nprovenance: {a['provenance']}\n", encoding="utf-8")
        if a["provenance"] == "community":
            (d / "index.html").write_text(_STORE_PAGE, encoding="utf-8")
            (d / "probe.js").write_text(_store_script(sinks), encoding="utf-8")
        else:
            (d / "index.html").write_text(_OPENER_PAGE, encoding="utf-8")


async def _get_row(_pool, app_id):
    if app_id not in APPS:
        return None
    return SimpleNamespace(status="active", provenance=APPS[app_id]["provenance"])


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


DESKTOP = """<!doctype html><html><head><meta charset="utf-8"><title>desktop</title></head><body>
<div id="wins"></div>
<script>
window.__notes = [];
window.WindowManager = (function () {
  const wins = new Map();
  return {
    create(o) {
      if (wins.has(o.id)) return o.id;
      const el = document.createElement('div');
      el.className = 'win'; el.id = o.id; el.style.cssText = 'width:900px;height:600px';
      el.innerHTML = o.content;
      document.getElementById('wins').appendChild(el);
      wins.set(o.id, { id: o.id, minimized: false, el, onClose: o.onClose });
      if (o.onInit) o.onInit(el);
      return o.id;
    },
    getAll() { return Array.from(wins.values()); },
    focus() {}, restore() {}, minimize() {},
    notify(title, body, level) { window.__notes.push({ title, body, level }); },
    close(id) { const w = wins.get(id); if (!w) return; wins.delete(id); w.el.remove(); if (w.onClose) w.onClose(); },
  };
})();
</script>
<script src="/js/desktop-layout.js"></script>
<script src="/js/app-runner.js"></script>
</body></html>"""


def _manifest(app_id: str) -> dict:
    a = APPS[app_id]
    m = {"id": app_id, "name": a["name"], "window": {"width": 900, "height": 600},
         "url": f"/system-apps/{app_id}/index.html", "isolated": True, "sdk_managed": True,
         "provenance": a["provenance"], "origin_key": a["key"], "system": False}
    if a.get("unlabelled"):
        del m["provenance"]
    return m


_STATE = {"desktop": ""}


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, body, ctype="application/json", extra: dict | None = None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in (extra or {}).items():
            if k.lower() not in ("content-length", "content-type"):
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _app_of_host(self) -> str | None:
        host = (self.headers.get("Host") or "").split(":")[0]
        if host == "h.localhost":
            return ""
        m = re.match(r"^apps-([a-z2-7]{20})-h\.localhost$", host)
        if m:
            return next((k for k, a in APPS.items() if a["key"] == m.group(1)), None)
        return None

    def do_POST(self):
        path = self.path.split("?")[0]
        m = re.match(r"^/api/applications/([a-z0-9-]+)/(launch|frame-token|window-beat|close)$", path)
        if m:
            return self._send(200, {"token": "t", "window_id": "w-" + m.group(1), "window_beat_s": 0})
        return self._send(404, {"detail": "not mocked"})

    def do_GET(self):
        app = self._app_of_host()
        path = self.path.split("?")[0].split("#")[0]
        if app is None:
            return self._send(404, {"detail": "unknown host"})
        if path.startswith("/js/"):
            p = JS_DIR / path[4:]
            if not p.is_file():
                return self._send(404, {"detail": "not found"})
            return self._send(200, p.read_bytes(), "application/javascript")
        if path == "/__host/renew":
            return self._send(204, b"", "text/plain")
        if path == "/api/appearance":
            return self._send(200, {"desktop_layout": {}})
        m = re.match(r"^/api/applications/([a-z0-9-]+)$", path)
        if m and m.group(1) in APPS:
            return self._send(200, _manifest(m.group(1)))
        if path.startswith("/api/"):
            return self._send(404, {"detail": "not mocked"})
        if app == "":
            if path == "/":
                return self._send(200, DESKTOP, "text/html")
            return self._send(404, {"detail": "not found"})
        if not path.startswith(f"/system-apps/{app}/"):
            return self._send(404, {"detail": "not this app's origin"})
        # The app's own origin: the real serve_app. Host is left out so the
        # route takes this as a no-zone caller; the origin was checked above.
        hdrs = {k: v for k, v in self.headers.items() if k.lower() != "host"}
        code, headers, body = asyncio.run(_route(self.path, hdrs))
        for k in list(headers):
            if k.lower() == "content-security-policy":
                # The wall names the real desktop as the only frame ancestor;
                # this loopback desktop stands in for it. The rest of the
                # policy is served as it is.
                headers[k] = re.sub(r"frame-ancestors [^;]*",
                                    f"frame-ancestors {_STATE['desktop']}", headers[k])
        ctype = next((v for k, v in headers.items() if k.lower() == "content-type"), "text/plain")
        self._send(code, body, ctype, headers)


def _settle(read, timeout_s: float = 15.0):
    deadline = time.monotonic() + timeout_s
    while True:
        v = read()
        if v is not None or time.monotonic() > deadline:
            return v
        time.sleep(0.05)


def _frame_of(page, app_id: str):
    return _settle(lambda: next((f for f in page.frames
                                 if f.parent_frame and f"/system-apps/{app_id}/" in f.url), None))


def _ready(frame) -> bool:
    return _settle(lambda: True if frame.evaluate("() => document.body && document.body.dataset.ready")
                   == "1" else None) is True


def _browse(port: int) -> None:
    from playwright.sync_api import sync_playwright

    base = f"http://h.localhost:{port}"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context()
            popups = []
            ctx.on("page", lambda pg: popups.append(pg))
            page = ctx.new_page()
            page.goto(base + "/")
            for app_id in APPS:
                page.evaluate("(id) => window.AppRunner.launch(id)", app_id)

            # S. the sandbox each frame got
            sandbox = {}
            for app_id in APPS:
                sandbox[app_id] = set((page.evaluate(
                    "(id) => { const f = document.querySelector("
                    "`.app-frame-host[data-app-id=\"${id}\"] iframe`);"
                    " return f ? f.getAttribute('sandbox') : null; }", app_id) or "").split())
            popup_tokens = {"allow-popups", "allow-popups-to-escape-sandbox"}
            check("sandbox: a store app's frame may not open a window (no allow-popups, "
                  "no allow-popups-to-escape-sandbox)",
                  bool(sandbox[STORE]) and not (sandbox[STORE] & popup_tokens), str(sandbox[STORE]))
            for app_id, what in ((OWN, "a first-party"), (MADE, "a Host-built")):
                check(f"sandbox: {what} app's frame keeps its popups",
                      popup_tokens <= sandbox[app_id], str(sandbox[app_id]))
            check("sandbox: an app with no provenance gets a store app's sandbox (fail closed)",
                  sandbox[BLANK] == sandbox[STORE] and bool(sandbox[BLANK]), str(sandbox[BLANK]))
            check("sandbox: the rest of the frame's sandbox is the same for every app",
                  sandbox[STORE] == sandbox[OWN] - popup_tokens == sandbox[MADE] - popup_tokens,
                  str(sandbox))

            # B. the store app's escapes
            store = _frame_of(page, STORE)
            check("store app: its page loads and runs in its frame",
                  store is not None and _ready(store), str(store and store.url))
            _SINK_HITS.clear()
            n_popups = len(popups)
            if store is not None:
                for sel in ("#blank", "#blob", "#link", "#framed"):
                    try:
                        store.click(sel, timeout=3000)
                    except Exception as e:   # noqa: BLE001 — recorded below
                        print(f"  (click {sel}: {e})")
                    time.sleep(0.3)
            time.sleep(4.0)   # time for a prefetch or prerender to go out
            got = store.evaluate("() => Object.assign({}, document.body.dataset)") if store else {}
            check("store app: window.open('') is refused (returns null)",
                  got.get("blank") == "null", str(got))
            check("store app: window.open of a blob: page is refused (returns null)",
                  got.get("blob") == "null", str(got))
            opened = [pg.url for pg in popups[n_popups:]]
            check("store app: no window opened (blank, blob: page, target=_blank link)",
                  not opened, str(opened))
            escaped = [h for h in _SINK_HITS if not h.startswith("/framed")]
            check("store app: the speculation rules from a blank window, a blob: page and a "
                  "link never reach the undeclared server", not escaped, str(_SINK_HITS))
            check("store app: framed, the same rules added to its own page send nothing",
                  got.get("framed") == "added" and not [h for h in _SINK_HITS if h.startswith("/framed")],
                  f"{got} {_SINK_HITS}")

            # N. the notice
            notes = page.evaluate("() => window.__notes.slice()")
            store_notes = [n for n in notes if APPS[STORE]["name"] in (n.get("title") or "")]
            check("notice: the person is told the store app can't open a window, once for "
                  "three tries", len(store_notes) == 1, json.dumps(notes))

            # F. first-party and Host-built popups
            for app_id, what in ((OWN, "a first-party"), (MADE, "a Host-built")):
                fr = _frame_of(page, app_id)
                before = len(popups)
                if fr is not None and _ready(fr):
                    fr.click("#open", timeout=3000)
                res = _settle(lambda: fr.evaluate("() => document.body.dataset.open") if fr else None)
                new = _settle(lambda: popups[before:] or None, 5.0) or []
                check(f"{what} app: its popup (window.open on a click) still opens",
                      res == "opened" and len(new) == 1, f"{res} {[pg.url for pg in new]}")
                for pg in new:
                    pg.close()
            notes = page.evaluate("() => window.__notes.slice()")
            check("notice: none for an app that may open windows",
                  not [n for n in notes if APPS[STORE]["name"] not in (n.get("title") or "")],
                  json.dumps(notes))
        finally:
            browser.close()


def main() -> int:
    sink = _Server(("127.0.0.1", 0), _Sink)
    srv = _Server(("127.0.0.1", 0), _Handler)
    for s in (sink, srv):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    _STATE["desktop"] = f"http://h.localhost:{srv.server_address[1]}"
    try:
        scratch = os.environ.get("GATE_SCRATCH") or None
        with tempfile.TemporaryDirectory(prefix="no-popups-", dir=scratch) as tmp:
            root = Path(tmp)
            sp = sink.server_address[1]
            # Same-site with the store app's own origin (a name under it) and
            # cross-site (another address): both are hosts it never declared.
            _install(root, [f"http://sink.apps-{APPS[STORE]['key']}-h.localhost:{sp}",
                            f"http://127.0.0.1:{sp}"])
            _stub_route_deps(root)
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
