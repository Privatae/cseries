"""The desktop's gated polls never leave without the shell's token.

The shell polls three routes that 401 any caller with no app token:
/api/entity/state (presence.js), /api/inbox/unread-count and /api/calendar/list
(floating-apps.js). Their token comes from one mint, GET
/api/applications/shell-token (shell-token.js), whose answer lands AFTER the
polls start at DOMContentLoaded. When the pollers took the token's headers
straight away they got none, so every desktop load and reload sent all three
once with no token and drew three 401s before retrying; each 401 also made the
session keeper ask the router whether the session still lived.

This loads the REAL shell modules, unmodified, into a page whose kernel holds
the mint's answer back for a while, and pins:

  - while the mint is pending, no gated request is sent at all;
  - once it lands, every gated request carries the token and none is refused;
  - a mint that fails sends no gated request, and the next poll mints again;
  - a token gone stale (the kernel secret rotated) is minted again once and the
    read is sent again with the new one.

Skips rather than passes when Chromium is unavailable.

Run: pytest tests/test_shell_token_first_poll_js.py
"""
from __future__ import annotations

import json
import pathlib
from urllib.parse import urlsplit

import pytest

playwright_api = pytest.importorskip(
    "playwright.sync_api", reason="playwright not available to drive the shell JS"
)

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_JS = _ROOT / "dashboard" / "base" / "js"
ORIGIN = "http://shell.test"
APPS = [{"id": "circles", "name": "Circles", "system": True},
        {"id": "calendar", "name": "Calendar", "system": True}]
GATED = ("/api/entity/state", "/api/inbox/unread-count", "/api/calendar/list")

_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div id="desktop"><div id="window-layer"></div></div>
<div id="presence-line"></div>
<div id="floating-dock"></div>
<div id="taskbar"><div id="taskbar-left"></div><div id="taskbar-center"></div>
  <div id="taskbar-right"><button id="btn-show-desktop"></button></div></div>
<script>
  window.WindowManager = { getAll: () => [], focus() {}, minimize() {}, restore() {}, close() {} };
  window.AppRunner = { launch() {} };
</script>
%(scripts)s
</body></html>"""

# In the shell's own order (dashboard/base/index.html).
_MODULES = ["shell-token.js", "icons.js", "desktop-layout.js", "taskbar.js",
            "presence.js", "floating-apps.js"]


class Kernel:
    """The mint and the three gated reads, as the kernel answers them.

    `hold` keeps the mint's answer back until release() — the window in which
    the polls used to go out bare. `tokens` is what successive mints hand out;
    `valid` is the token the kernel accepts (a rotation changes it)."""

    def __init__(self, tokens=("tok-1",), valid="tok-1", hold=True, mint_status=200):
        self.tokens = list(tokens)
        self.valid = valid
        self.hold = hold
        self.mint_status = mint_status
        self.held: list = []
        self.mints = 0
        self.gated: list[tuple[str, str | None, int]] = []

    def _answer_mint(self, route):
        if self.mint_status != 200:
            return route.fulfill(status=self.mint_status, body="")
        tok = self.tokens[min(self.mints - 1, len(self.tokens) - 1)]
        return route.fulfill(status=200, content_type="application/json",
                             body=json.dumps({"token": tok}))

    def release(self):
        self.hold = False
        held, self.held = self.held, []
        for r in held:
            self._answer_mint(r)

    def serve(self, route):
        req = route.request
        url = req.url
        if url.rstrip("/") == ORIGIN:
            body = _PAGE % {"scripts": "\n".join(f'<script src="/js/{m}"></script>' for m in _MODULES)}
            return route.fulfill(status=200, content_type="text/html", body=body)
        path = urlsplit(url).path
        if path.startswith("/js/"):
            return route.fulfill(status=200, content_type="application/javascript",
                                 body=(_JS / path[len("/js/"):]).read_text())
        if path == "/api/applications":
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"applications": APPS}))
        if path == "/api/applications/shell-token":
            self.mints += 1
            if self.hold:
                self.held.append(route)
                return None
            return self._answer_mint(route)
        if path in GATED:
            tok = req.headers.get("x-application-token")
            ok = tok is not None and tok == self.valid
            self.gated.append((path, tok, 200 if ok else 401))
            if not ok:
                return route.fulfill(status=401, content_type="application/json",
                                     body=json.dumps({"detail": "application token required"}))
            if path == "/api/entity/state":
                body = {"activity": "idle", "sentence": "Resting"}
            elif path == "/api/inbox/unread-count":
                body = {"ok": True, "unread": 2}
            else:
                body = {"ok": True, "events": [], "count": 0, "next_offset": None}
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
        return route.fulfill(status=404, body="")


@pytest.fixture()
def browser():
    with playwright_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as exc:  # no browser binary installed
            pytest.skip(f"chromium unavailable: {exc}")
        yield b
        b.close()


def _open(browser, kernel):
    ctx = browser.new_context()
    ctx.set_default_timeout(15_000)
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.route(f"{ORIGIN}/**", kernel.serve)
    pg.goto(f"{ORIGIN}/")
    pg.wait_for_function("window.ShellToken && window.Presence && window.FloatingApps")
    return pg, errors


def _all_three_read(kernel):
    return {p for p, _, s in kernel.gated if s == 200} == set(GATED)


def test_no_gated_poll_leaves_before_the_token_and_none_is_refused(browser):
    kernel = Kernel(hold=True)
    pg, errors = _open(browser, kernel)
    # The polls have started (DOMContentLoaded) and the mint has not answered.
    pg.wait_for_timeout(800)
    assert kernel.mints == 1
    assert kernel.gated == [], f"sent before the token existed: {kernel.gated}"
    kernel.release()
    pg.wait_for_function("document.getElementById('presence-line').textContent === 'Resting'")
    pg.wait_for_timeout(300)
    assert _all_three_read(kernel), kernel.gated
    assert [g for g in kernel.gated if g[1] != "tok-1" or g[2] != 200] == [], kernel.gated
    assert kernel.mints == 1
    assert errors == []


def test_a_failed_mint_sends_nothing_and_the_next_poll_mints_again(browser):
    kernel = Kernel(hold=False, mint_status=503)
    pg, errors = _open(browser, kernel)
    pg.wait_for_timeout(800)
    assert kernel.mints >= 1
    assert kernel.gated == [], kernel.gated
    # The mint works again; the presence line's next poll (8 s) mints and reads.
    kernel.mint_status = 200
    pg.evaluate("Presence.refresh()")
    pg.wait_for_function("document.getElementById('presence-line').textContent === 'Resting'")
    assert kernel.gated and all(t == "tok-1" and s == 200 for _, t, s in kernel.gated), kernel.gated
    assert errors == []


def test_a_stale_token_is_minted_again_once_and_the_read_sent_again(browser):
    # The first mint hands out a token the kernel no longer accepts (its
    # secret rotated); the second hands out the good one.
    kernel = Kernel(tokens=("old", "tok-1"), valid="tok-1", hold=False)
    pg, errors = _open(browser, kernel)
    pg.wait_for_function("document.getElementById('presence-line').textContent === 'Resting'")
    pg.wait_for_timeout(300)
    assert _all_three_read(kernel), kernel.gated
    # Every refusal was of the stale token, never of a request with none.
    assert all(t is not None for _, t, _ in kernel.gated), kernel.gated
    assert all(t == "old" for _, t, s in kernel.gated if s == 401), kernel.gated
    assert errors == []
