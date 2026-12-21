#!/usr/bin/env python3
"""Gate: C-Series fits a phone. Headless Chromium as an iPhone (375 x 812,
390 x 844 and 430 x 932 at device pixel ratio 3, touch, a mobile viewport),
and the same widths at the height Safari leaves under its own bars.

Container-free, always:

  A. every app a phone owner reaches first (PHONE_APPS) renders at the phone's
     own width (window.mobile: responsive in its app.yaml). Without it the
     shell draws the app at its desktop width and shrinks the whole frame to
     fit (dashboard/base/js/app-runner.js), and its text comes out too small
     to read without zooming.
  B. the pages before the desktop (server/routes/owner.py: set up, sign in,
     the remote address's sign-in, passkeys with recovery codes, this
     machine; the remote address's offline page) and a cloud machine's unlock
     page, each of its views in turn: a mobile viewport, nothing wider than
     the screen, text a phone can read, inputs a phone does not zoom into,
     and the desktop's dark look (not a bare white page).
  C. the desktop's stylesheets on a phone: the launcher, the icons and the
     taskbar, laid out by the shell's own CSS with as many icons as a Host
     ships: every icon and the whole launcher inside the screen.

Against a running test Host, when CSERIES_PHONE_HOST names one (for example
the compose file's, http://home.cseries.localhost:8800, never a real Host):

  D. the desktop, the launcher and each of PHONE_APPS opened on it: nothing
     past the screen's right edge, each app's frame laid out at the
     screen's width, and at least three whole icons in the taskbar's dock.
     CSERIES_PHONE_SETUP_CODE sets the test Host up with an invented owner
     the first time; later runs sign in as that owner.
  E. with CSERIES_PHONE_SEED=<host container>,<database container>: the
     views a fresh Host has nothing in, filled with invented content through
     `docker exec` (a Workbench project page with a finished and a running
     run card, a Circles conversation; a long word, a long address, a code
     block, a table): nothing past the right edge, nothing cut off inside
     its boxes, a run card's words wrapping and its status line clear of its
     buttons, the content's words at least 12px.

  CSERIES_PHONE_ONLY=390 limits D and E to one width (scripts/smoke_test.sh
  runs them that way); CSERIES_PHONE_SHOTS=<dir> saves a screenshot of each
  view in E.

  python3 scripts/test_phone_layout_browser.py
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(os.environ.get("APP_ROOT") or Path(__file__).resolve().parents[1])
for p in (str(ROOT / "brain"), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

PHONES = [(375, 812, 635), (390, 844, 664), (430, 932, 746)]   # width, screen height, under Safari's bars
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1")
PHONE_APPS = ["circles", "workbench", "calendar", "orchestrator", "network", "backups", "settings", "keys",
              "getting-started"]
INK = "rgb(10, 14, 15)"          # --cseries-ink, the desktop's own background
MIN_TEXT_PX = 12                 # smallest text the pages before the desktop may use
EMAIL, PASSWORD = "owner@example.test", "correct horse battery staple 42"   # invented

failed = 0


def check(cond, what, detail=""):
    global failed
    if cond:
        print(f"  ok    {what}")
    else:
        failed += 1
        print(f"  FAIL  {what}  [{str(detail)[:400]}]")


# What sticks out sideways, read in the page. An element inside a box that
# clips or scrolls sideways, and that box itself inside the screen, is that
# box's business (a row of tabs that scrolls), not the page's.
MEASURE = r"""() => {
  const vw = document.documentElement.clientWidth;
  const meta = document.querySelector('meta[name="viewport"]');
  const clipped = (el) => {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (/(hidden|auto|scroll|clip)/.test(getComputedStyle(p).overflowX)) {
        const r = p.getBoundingClientRect();
        if (r.right <= vw + 1 && r.left >= -1) return true;
      }
    }
    return false;
  };
  const out = {vw, scrollWidth: document.scrollingElement.scrollWidth, innerWidth: innerWidth,
               meta: meta ? meta.content : '', wide: [], small: [], zoomInputs: [],
               bg: getComputedStyle(document.body).backgroundColor,
               htmlBg: getComputedStyle(document.documentElement).backgroundColor};
  for (const el of document.querySelectorAll('body *')) {
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden') continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
      (typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().split(/\s+/)[0] : '');
    if ((r.right > vw + 1 || r.left < -1) && !clipped(el)) out.wide.push(name + ' ' + Math.round(r.left) + '..' + Math.round(r.right));
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (own && parseFloat(s.fontSize) < %MIN%) out.small.push(name + ' ' + s.fontSize);
    if (/^(input|select|textarea)$/i.test(el.tagName) && parseFloat(s.fontSize) < 16) out.zoomInputs.push(name);
  }
  return out;
}""".replace("%MIN%", str(MIN_TEXT_PX))


# The same, in an app's frame holding the invented content: what sticks out,
# and which of the content's own words (the conversation, the run cards)
# are set smaller than a phone can read. The app's own small labels are its
# design, not the content.
MIN_CONTENT_PX = 12
CONTENT_MEASURE = MEASURE.replace("out.small.push(name + ' ' + s.fontSize);", """
      if (/Pneumono|example\\.test|reorder|Resin batch|Catalyst|what-if|planning/i.test(el.textContent))
        out.small.push(name + ' ' + s.fontSize + ' ' + el.textContent.trim().slice(0, 30));""").replace(
    "%MIN%", str(MIN_CONTENT_PX)).replace("return out;", """
  out.shown = document.body.innerText.includes('Reorder point');
  out.cards = document.querySelectorAll('[data-run-card]').length;
  // Cut off: past the right side of a box that hides what sticks out (the
  // nearest one; a box that scrolls sideways keeps it reachable), unless
  // that box ends its line in an ellipsis on purpose.
  const label = (e) => e.tagName.toLowerCase() + (typeof e.className === 'string' && e.className.trim()
    ? '.' + e.className.trim().split(/\\s+/).slice(0, 2).join('.') : '');
  out.cut = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const ps = getComputedStyle(p);
      if (/(auto|scroll)/.test(ps.overflowX)) break;
      if (!/(hidden|clip)/.test(ps.overflowX)) continue;
      const pr = p.getBoundingClientRect();
      if (ps.textOverflow !== 'ellipsis' && r.right > pr.right + 2 && r.left < pr.right)
        out.cut.push(label(el) + ' ' + Math.round(r.right - pr.right) + 'px past ' + label(p));
      break;
    }
  }
  // A run card's words that need a sideways scroll, and its footer's line
  // drawn under its buttons.
  out.sideways = [];
  out.overlap = [];
  for (const card of document.querySelectorAll('[data-run-card]')) {
    for (const box of card.querySelectorAll('*')) {
      if (/(auto|scroll)/.test(getComputedStyle(box).overflowX) && box.scrollWidth > box.clientWidth + 1
          && !box.closest('pre'))
        out.sideways.push(label(box) + ' ' + box.scrollWidth + '>' + box.clientWidth);
    }
    const foot = card.querySelector('footer');
    if (!foot) continue;
    const buttons = [...foot.querySelectorAll('button')].map((b) => b.getBoundingClientRect());
    for (const el of foot.querySelectorAll('*')) {
      if (el.closest('button')) continue;
      const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()) || el.tagName === 'svg';
      if (!own) continue;
      const r = el.getBoundingClientRect();
      if (r.width && buttons.some((b) => r.left < b.right - 1 && r.right > b.left + 1 && r.top < b.bottom && r.bottom > b.top))
        out.overlap.push(label(el) + ' ' + (el.textContent || '').trim().slice(0, 20));
    }
  }
  return out;""")


def phone_context(browser, w, h):
    return browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=3,
                               is_mobile=True, has_touch=True, user_agent=UA)


# ── A ─────────────────────────────────────────────────────────────────────
def check_manifests():
    print("A. apps a phone owner reaches first render at the phone's width")
    for app in PHONE_APPS:
        with open(ROOT / "system-apps" / app / "app.yaml", encoding="utf-8") as f:
            win = (yaml.safe_load(f) or {}).get("window") or {}
        check(win.get("mobile") == "responsive", f"{app}: window.mobile is responsive", win.get("mobile"))


# ── B ─────────────────────────────────────────────────────────────────────
def owner_pages() -> dict[str, str]:
    from server.routes import owner, remote_access
    codes = "".join(f"<li>{'abcd-efgh-' + str(i).zfill(4)}</li>" for i in range(10))   # invented
    long_url = "https://unlock-example.k7x2m9.cloud.example.test/a/very/long/path/that/does/not/break/" * 2
    pages = {
        "setup": owner._page("Set up C-Series", '<p class="note">Create the owner account. To get the setup '
                             "code, run <code>npx cseries open</code> on the machine this Host runs on; with "
                             "Docker Compose it is in this Host's log (<code>docker compose logs host</code>).</p>",
                             owner._form_html("/api/owner/setup", '<label for="code">Setup code</label><input '
                                              'id="code" name="code">' + owner._EMAIL + '<label for="password">'
                                              'Password</label><input id="password" type="password">',
                                              "Create owner")),
        "login": owner._page("Sign in to C-Series", "", '<button id="passkey" type="button">Sign in with a '
                             'passkey</button>' + owner._RECOVERY_FORM.replace("<details>", "<details open>")),
        "passkey": owner._page("Passkeys", '<p class="note">This Host has 2 passkeys and 10 unused recovery '
                               'codes.</p>', '<button id="confirm" type="button">Confirm with your passkey'
                               '</button><div id="codes"><p>Your recovery codes.</p><ol id="code-list" '
                               f'class="codes">{codes}</ol></div><ul class="keys"><li>Passkey made '
                               '2026-12-01 on this address<br><button type="button" data-remove="x">Remove'
                               '</button></li></ul><p><a href="/">Continue to C-Series</a></p>'),
        "machine": owner._page("This machine", "", f'<p>Its disk is locked to keys only you hold. After every '
                               f'restart it waits for you to unlock it at <a href="{long_url}">{long_url}</a>.'
                               '</p><button id="restart" type="button">Restart now</button><h2>Access log</h2>'
                               '<ul class="keys"><li>2026-12-01 10:00:00 UTC · Privatae<br>Restarted for '
                               'security updates</li></ul>'),
    }
    pages = {k: v.body.decode() for k, v in pages.items()}
    pages["offline"] = remote_access.OFFLINE_HTML
    return pages


def serve(directory: Path, extra: dict[str, Path]):
    class H(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def translate_path(self, path):
            p = path.split("?", 1)[0]
            if p in extra:
                return str(extra[p])
            return super().translate_path(path)

        def do_GET(self):
            if self.path.startswith("/api/"):
                self.send_response(503)
                self.end_headers()
                return
            super().do_GET()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(directory)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def check_page(page, label, *, branded=True):
    m = page.evaluate(MEASURE)
    check("width=device-width" in m["meta"], f"{label}: a mobile viewport", m["meta"])
    check(m["scrollWidth"] <= m["vw"] and not m["wide"], f"{label}: nothing wider than the screen",
          (m["scrollWidth"], m["vw"], m["wide"][:5]))
    check(not m["small"], f"{label}: text at least {MIN_TEXT_PX}px", m["small"][:5])
    check(not m["zoomInputs"], f"{label}: inputs at 16px, so the phone does not zoom into them", m["zoomInputs"])
    if branded:
        check(INK in (m["bg"], m["htmlBg"]) or m["bg"].startswith("rgba(0, 0, 0, 0)") and m["htmlBg"] == INK,
              f"{label}: the desktop's dark background, not a bare white page", (m["bg"], m["htmlBg"]))


def check_first_run(browser):
    print("B. the pages before the desktop, and a cloud machine's unlock page")
    pages = owner_pages()
    for w, h, _ in PHONES:
        ctx = phone_context(browser, w, h)
        page = ctx.new_page()
        for name, html in pages.items():
            page.set_content(html, wait_until="load")
            check_page(page, f"{name} at {w}")
        ctx.close()
    unlock = ROOT / "vm/cloud/overlay/usr/share/cseries-cloud/unlock"
    srv = serve(unlock, {"/qrcode.js": ROOT / "dashboard/base/js/qrcode.js",
                         "/first-run.css": ROOT / "dashboard/base/css/first-run.css"})
    url = f"http://127.0.0.1:{srv.server_address[1]}/index.html"
    views = re.findall(r'<section id="([^"]+)"', (unlock / "index.html").read_text(encoding="utf-8"))
    try:
        for w, h, _ in PHONES:
            ctx = phone_context(browser, w, h)
            page = ctx.new_page()
            page.goto(url, wait_until="load")
            for v in views:
                page.evaluate("""(v) => {
                  document.querySelectorAll('main > section').forEach((s) => { s.hidden = s.id !== v; });
                  document.querySelectorAll('details').forEach((d) => { d.open = true; });
                  const k = document.getElementById('recovery-text');
                  if (k) k.textContent = 'AGE-SECRET-KEY-1' + 'EXAMPLEKEY'.repeat(6);
                  document.getElementById('err').textContent = 'The passkey was not used.';
                }""", v)
                check_page(page, f"unlock page, {v} at {w}")
            ctx.close()
    finally:
        srv.shutdown()


# ── C ─────────────────────────────────────────────────────────────────────
DEFAULT_PINNED = re.findall(r"'([a-z-]+)'", re.search(
    r"DEFAULT_PINNED = \[(.*?)\]", (ROOT / "dashboard/base/js/desktop-layout.js").read_text(encoding="utf-8"),
    re.S).group(1))
SHELL_CSS = ["tokens.css", "motion.css", "cseries-components.css", "theme.css", "desktop.css", "dock-menu.css",
             "floating-apps.css"]


def shell_page(n_icons: int) -> str:
    """The shell's own markup for the icons, the launcher and the taskbar
    (dashboard/base/index.html, dock-menu.js), styled by its own sheets."""
    css = "".join(f'<link rel="stylesheet" href="/css/{c}">' for c in SHELL_CSS)
    icon = ('<div class="desktop-icon"><div class="icon-image"><span class="icon-letter">A</span></div>'
            '<div class="icon-label">App {i}</div></div>')
    tile = ('<button class="dock-tile"><span class="dock-tile-icon"><span class="dock-tile-letter">A</span>'
            '</span><span class="dock-tile-name">Orchestrator</span></button>')
    # The dock as js/taskbar.js draws it, with every default pin
    # (js/desktop-layout.js), and the machine chip as js/tray-status.js
    # writes it: the memory in use, then the rest.
    dock = ('<button class="dock-item"><span class="dock-item-icon"><span class="dock-tile-letter">A</span>'
            '</span><span class="dock-item-dot"></span></button>')
    return (f'<!doctype html><html><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1.0">'
            f'{css}</head><body><div id="desktop"><div id="desktop-icons">'
            + "".join(icon.format(i=i) for i in range(n_icons))
            + '</div><div id="presence-line" class="presence-line visible">C-Series is idle</div></div>'
            '<div id="dock-menu" class="dock-menu"><div class="dock-head"><div class="dock-brand">'
            '<div class="dock-brand-text"><div class="dock-brand-title">Host</div></div></div>'
            '<input id="dock-search" class="cseries-input" placeholder="Search apps..."></div>'
            '<div class="dock-grid-wrap"><div class="dock-grid">' + tile * n_icons + '</div></div>'
            '<div class="dock-footer"><div class="dock-footer-left"><span class="label-sys">Ready</span></div>'
            '</div></div><div id="taskbar"><div id="taskbar-left"><button id="btn-menu" class="taskbar-btn">'
            '=</button></div><div id="taskbar-center">' + dock * len(DEFAULT_PINNED) + '</div>'
            '<div id="taskbar-right"><span id="entity-status" class="entity-indicator"><span '
            'class="status-dot"></span><span id="entity-name">C-Series</span></span><button '
            'id="tray-resources" class="taskbar-btn tray-chip"><span class="tray-used">1.2G</span><span '
            'class="tray-more"> of 4.0G · 0.8%</span></button><button id="btn-support" '
            'class="taskbar-btn">?</button><button id="btn-show-desktop" class="taskbar-btn">D</button></div>'
            '</div></body></html>')


SHELL_GEOMETRY = r"""() => {
  const vw = document.documentElement.clientWidth;
  const out = (sel) => [...document.querySelectorAll(sel)].filter((e) => {
    const r = e.getBoundingClientRect(); return r.right > vw + 1 || r.left < -1; }).length;
  const center = document.getElementById('taskbar-center').getBoundingClientRect();
  const tray = document.getElementById('taskbar-right').getBoundingClientRect();
  // Dock icons shown whole: inside the dock's own box, and clear of the tray.
  const whole = [...document.querySelectorAll('#taskbar-center .dock-item')].filter((e) => {
    const r = e.getBoundingClientRect();
    return r.left >= center.left - 1 && r.right <= center.right + 1 && r.right <= tray.left + 1; }).length;
  return {vw, icons: document.querySelectorAll('.desktop-icon').length, iconsOut: out('.desktop-icon'),
          menuOut: out('#dock-menu'), tilesOut: out('.dock-tile'), taskbarOut: out('#taskbar *'),
          dockRoom: Math.round(center.width), wholeDockIcons: whole,
          chip: Math.round(document.getElementById('tray-resources').getBoundingClientRect().width)};
}"""


SHELL_DOCK = r"""() => {
  const center = document.getElementById('taskbar-center').getBoundingClientRect();
  const tray = document.getElementById('taskbar-right').getBoundingClientRect();
  const items = [...document.querySelectorAll('#taskbar-center .dock-item')];
  return {items: items.length, dockRoom: Math.round(center.width),
          chip: (document.getElementById('tray-resources') || {}).textContent,
          whole: items.filter((e) => { const r = e.getBoundingClientRect();
            return r.left >= center.left - 1 && r.right <= center.right + 1 && r.right <= tray.left + 1; }).length};
}"""


def check_shell(browser):
    print("C. the desktop's own stylesheets on a phone: icons, launcher, taskbar")
    base = ROOT / "dashboard/base"
    srv = serve(base, {})
    try:
        port = srv.server_address[1]
        base_html = shell_page(20)
        for w, h, visible in PHONES:
            for height in (h, visible):
                ctx = phone_context(browser, w, height)
                page = ctx.new_page()
                page.route(f"http://127.0.0.1:{port}/shell.html",
                           lambda r: r.fulfill(body=base_html, content_type="text/html"))
                page.goto(f"http://127.0.0.1:{port}/shell.html", wait_until="load")
                g = page.evaluate(SHELL_GEOMETRY)
                where = f"{w} x {height}"
                check(g["iconsOut"] == 0, f"{where}: all {g['icons']} desktop icons inside the screen", g)
                check(g["menuOut"] == 0 and g["tilesOut"] == 0, f"{where}: the launcher inside the screen", g)
                check(g["taskbarOut"] == 0, f"{where}: the taskbar inside the screen", g)
                check(g["wholeDockIcons"] >= 3,
                      f"{where}: at least three whole dock icons, none slipping under the tray", g)
                ctx.close()
    finally:
        srv.shutdown()


# ── D ─────────────────────────────────────────────────────────────────────
def host_cookies(host: str) -> list[dict]:
    import http.cookiejar
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    # Chromium sends every *.localhost name to this machine on its own; the
    # resolver Python uses may not know them (a CI container without
    # nss-myhostname), so such a Host is reached on 127.0.0.1 under its own
    # name, and its cookie is handed to the browser under that name.
    u = urllib.parse.urlsplit(host)
    local = (u.hostname or "").endswith(".localhost")
    base = f"{u.scheme}://127.0.0.1:{u.port or 80}" if local else host

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Origin": host,
                                              **({"Host": u.netloc} if local else {})})
        try:
            return op.open(req, timeout=20).status
        except urllib.error.HTTPError as e:
            return e.code

    code = os.environ.get("CSERIES_PHONE_SETUP_CODE", "")
    if not (code and post("/api/owner/setup", {"code": code, "email": EMAIL, "password": PASSWORD}) == 200):
        post("/api/owner/login", {"email": EMAIL, "password": PASSWORD})
    return [{"name": c.name, "value": c.value, "domain": u.hostname if local else c.domain, "path": c.path}
            for c in jar]


def check_host(browser, host: str, phones) -> list[dict]:
    print(f"D. a running test Host: {host}")
    cookies = host_cookies(host)
    check(bool(cookies), "signed in as the invented owner")
    if not cookies:
        return []
    for w, h, visible in phones:
        ctx = phone_context(browser, w, visible)
        ctx.add_cookies(cookies)
        page = ctx.new_page()
        page.goto(host + "/", wait_until="load")
        page.wait_for_selector("#desktop-icons .desktop-icon", timeout=30000)
        page.wait_for_timeout(1500)
        page.evaluate("() => document.querySelectorAll('.window .window-close, .window [data-action=close]')"
                      ".forEach((b) => b.click())")
        page.wait_for_timeout(500)
        g = page.evaluate(MEASURE)
        icons = page.evaluate("() => [...document.querySelectorAll('.desktop-icon')].filter((e) => "
                              "e.getBoundingClientRect().right > document.documentElement.clientWidth + 1).length")
        check(icons == 0 and not g["wide"], f"desktop at {w} x {visible}: every icon inside the screen",
              (icons, g["wide"][:5]))
        g = page.evaluate(SHELL_DOCK)
        check(g["whole"] >= 3, f"taskbar at {w} x {visible}: at least three whole dock icons, none under the tray", g)
        page.click("#btn-menu")
        page.wait_for_timeout(700)
        g = page.evaluate(MEASURE)
        check(not g["wide"], f"launcher at {w} x {visible}: inside the screen", g["wide"][:5])
        ctx.close()
        for app in PHONE_APPS:
            ctx = phone_context(browser, w, h)
            ctx.add_cookies(cookies)
            page = ctx.new_page()
            page.goto(f"{host}/?open={app}", wait_until="load")
            frame = None
            for _ in range(60):
                frame = next((f for f in page.frames if f"/system-apps/{app}/" in f.url), None)
                if frame:
                    break
                page.wait_for_timeout(250)
            check(frame is not None, f"{app} at {w}: opens")
            if frame is None:
                ctx.close()
                continue
            frame.wait_for_load_state("load")
            page.wait_for_timeout(2500)
            m = frame.evaluate(MEASURE)
            check(m["vw"] <= w, f"{app} at {w}: laid out at the screen's width, not shrunk from a desktop's",
                  m["vw"])
            check(m["scrollWidth"] <= m["vw"] and not m["wide"], f"{app} at {w}: nothing past the right edge",
                  (m["scrollWidth"], m["vw"], m["wide"][:5]))
            ctx.close()
    return cookies


# ── E ─────────────────────────────────────────────────────────────────────
# Invented content for a test Host that has none: a Workbench project whose
# conversation holds a long word, a long address, a code block and a table,
# with a finished and a running coding run card (frames in the shape the
# harness runtime writes, as workbench-web/test/run-steps.test.ts has them),
# and a Circles topic with the same words. Written straight into the test
# Host's database and its review-sessions directory through `docker exec`,
# marked so a later run replaces it. Never a real Host.
FIXTURE_TAG = "phone-layout-fixture"
LONG_WORD = "Pneumonoultramicroscopicsilicovolcanoconiosis" * 2
LONG_URL = ("https://docs.example.test/inventory/planning/a-very-long-path/that-keeps-going/"
            "with-more-segments/and-still-more/index.html?plant=north&material=resin-batch-0042")
CODE = ("```python\ndef reorder_points(rows: list[dict[str, float]], service_level: float = 0.95, "
        "lead_time_days: int = 14) -> dict[str, float]:\n    return {r['material']: r['daily_use'] * "
        "lead_time_days * service_level for r in rows if r.get('daily_use')}\n```")
TABLE = ("| Material | Plant | On hand | Reorder point | Lead time (days) | Supplier |\n"
         "|---|---|---|---|---|---|\n"
         "| Resin batch 0042 | North | 12,400 kg | 9,000 kg | 14 | Example Polymers Ltd |\n"
         "| Catalyst C-7 | South | 310 kg | 400 kg | 21 | Sample Chemicals Inc |")
ANSWER = (f"Here is the reorder plan. The setting is `{LONG_WORD}` and the notes are at {LONG_URL}\n\n"
          f"{CODE}\n\n{TABLE}\n\nEvery row above is under its reorder point or close to it.")
QUESTION = f"Can you check the reorder points? The tag on the batch reads {LONG_WORD}."
RUNS = {"factory-build-90001": ("done", "Build the inventory dashboard with a reorder table"),
        "factory-build-90002": ("running", "Add a what-if panel for lead times")}


def _frames(done: bool, t0: float) -> str:
    fr = [("status", {"state": "running", "detail": "started"}),
          ("thinking", {"text": f"I'll read the planning module first. {LONG_WORD}"}),
          ("tool_call", {"tool": "Bash", "args": {"command": "ls -la src/planning/" + "very-long-directory-name/" * 4}}),
          ("tool_result", {"tool": "", "status": "ok", "result": "reorder.py\nwhat_if.py\n" + LONG_URL}),
          ("tool_call", {"tool": "Read", "args": {"file_path": "/var/lib/cseries/projects/inventory/" + "src/planning/" * 4
                                                  + "reorder_points_with_a_long_name.py"}}),
          ("tool_result", {"tool": "", "status": "ok", "result": "1\tdef reorder_points(rows):"}),
          ("text", {"text": f"Added the reorder table. {LONG_URL}"})]
    if done:
        fr.append(("status", {"state": "complete", "detail": "finished"}))
    return "".join(json.dumps({"seq": i, "ts": t0 + i * 3, "kind": k, "payload": p}) + "\n"
                   for i, (k, p) in enumerate(fr))


def seed_host(spec: str) -> dict:
    """spec: '<host container>,<database container>'. Returns the project id
    and the Circles topic the content went into."""
    import subprocess
    import time
    import uuid
    host_c, pg_c = [x.strip() for x in spec.split(",", 1)]

    def sql(q: str) -> str:
        return subprocess.run(["docker", "exec", "-i", pg_c, "psql", "-h", "/var/run/postgresql", "-U", "entity",
                               "-d", "hostmem", "-v", "ON_ERROR_STOP=1", "-qAt"], input=q, text=True,
                              capture_output=True, check=True).stdout.strip()

    def lit(v) -> str:
        return "'" + (v if isinstance(v, str) else json.dumps(v)).replace("'", "''") + "'"

    topic = str(uuid.uuid5(uuid.NAMESPACE_URL, FIXTURE_TAG))
    sql(f"DELETE FROM entity_memory WHERE metadata->>'fixture' = {lit(FIXTURE_TAG)};"
        f"DELETE FROM projects WHERE config->>'fixture' = {lit(FIXTURE_TAG)};"
        f"INSERT INTO circles_threads (id, entity_id, title) VALUES ({lit(topic)}, 1, 'Reorder points')"
        " ON CONFLICT (id) DO NOTHING;")
    pid = int(sql("INSERT INTO projects (entity_id, name, description, status, config) VALUES (1, "
                  f"'Inventory dashboard', 'Reorder points and what-if lead times', 'active', "
                  f"{lit({'fixture': FIXTURE_TAG})}) RETURNING id;").splitlines()[-1])
    chips = [{"tool": "build", "task_id": int(s.rsplit("-", 1)[1]), "status": "ok", "args_summary": prompt}
             for s, (_, prompt) in RUNS.items()]
    rows = [("user", QUESTION, {}), ("assistant", ANSWER, {"tool_calls": chips})]
    values = []
    for i, (role, text, extra) in enumerate(rows):
        wb = {"role": role, "app_id": "workbench", "fixture": FIXTURE_TAG, **extra}
        cc = {"role": role, "app_id": "circles", "fixture": FIXTURE_TAG,
              "source_context": {"kind": "thread", "ref": topic}}
        at = f"now() - interval '{10 - i} minutes'"
        values.append(f"(1, {lit(text)}, 'turn', {lit(wb)}::jsonb, {pid}, {at})")
        values.append(f"(1, {lit(text)}, 'turn', {lit(cc)}::jsonb, NULL, {at})")
    sql("INSERT INTO entity_memory (entity_id, content, memory_type, metadata, project_id, created_at) VALUES "
        + ", ".join(values) + ";")
    now = time.time()
    for sid, (state, prompt) in RUNS.items():
        done = state == "done"
        manifest = {"prompt": prompt, "harnesses": ["claude-code"], "project_id": pid,
                    "started_at": now - 600 if done else now - 60}
        if done:
            manifest["completed_at"] = now - 400
        d = f"/var/lib/cseries/review-sessions/{sid}"
        script = (f"rm -rf {d} && mkdir -p {d} && cat > {d}/manifest.json <<'J'\n{json.dumps(manifest)}\nJ\n"
                  f"cat > {d}/claude-code.events.jsonl <<'J'\n{_frames(done, manifest['started_at'])}J\n")
        subprocess.run(["docker", "exec", "-i", host_c, "sh", "-s"], input=script, text=True, check=True)
    return {"project": pid, "topic": topic}


def frame_of(page, app: str):
    for _ in range(80):
        f = next((f for f in page.frames if f"/system-apps/{app}/" in f.url), None)
        if f:
            return f
        page.wait_for_timeout(250)
    return None


def close_others(page, app: str):
    """A fresh test Host opens its Getting started tour over everything:
    close every window but the app's own, so the screen shows the app."""
    page.evaluate("""(app) => document.querySelectorAll('.window').forEach((w) => {
      const f = w.querySelector('iframe');
      if (f && f.src.includes('/system-apps/' + app + '/')) return;
      const b = w.querySelector('.window-close, [data-action=close]');
      if (b) b.click();
    })""", app)
    page.wait_for_timeout(400)


def check_content(browser, host: str, cookies: list[dict], seeded: dict, phones):
    print("E. the views a test Host only shows with content in them")
    views = [("workbench project page with run cards", "workbench", f"project:{seeded['project']}",
              "Reorder point", 2),
             ("circles conversation", "circles", f"thread:{seeded['topic']}", "Reorder point", 0)]
    for w, h, visible in phones:
        for height in (h, visible):
            for label, app, view, needle, cards in views:
                ctx = phone_context(browser, w, height)
                ctx.add_cookies(cookies)
                page = ctx.new_page()
                page.goto(f"{host}/?open={app}&view={urllib.parse.quote(view)}", wait_until="load")
                frame = frame_of(page, app)
                where = f"{label} at {w} x {height}"
                check(frame is not None, f"{where}: opens")
                if frame is None:
                    ctx.close()
                    continue
                frame.wait_for_load_state("load")
                page.wait_for_timeout(1500)
                close_others(page, app)
                if app == "circles":
                    try:
                        frame.get_by_text("Earlier messages").first.click(timeout=15000)
                    except Exception:
                        pass
                try:
                    frame.get_by_text(needle).first.wait_for(timeout=20000)
                except Exception:
                    pass
                page.wait_for_timeout(3000)
                m = frame.evaluate(CONTENT_MEASURE)
                check(m["shown"], f"{where}: the invented conversation is on screen", m["vw"])
                if cards:
                    check(m["cards"] >= cards, f"{where}: both run cards are on screen", m["cards"])
                check(m["vw"] <= w, f"{where}: laid out at the screen's width", m["vw"])
                check(not m["wide"], f"{where}: nothing past the right edge", m["wide"][:6])
                check(not m["cut"], f"{where}: nothing cut off inside its boxes", m["cut"][:6])
                if cards:
                    check(not m["sideways"], f"{where}: a run card's words wrap, no sideways scroll",
                          m["sideways"][:6])
                    check(not m["overlap"], f"{where}: a run card's status line clear of its buttons",
                          m["overlap"][:6])
                check(not m["small"], f"{where}: its words at least {MIN_CONTENT_PX}px", m["small"][:6])
                shot = os.environ.get("CSERIES_PHONE_SHOTS")
                if shot:
                    Path(shot).mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(Path(shot) / f"{app}-{w}x{height}.png"))
                ctx.close()


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("SKIP-LOUD: playwright is not installed")
        sys.exit(0 if os.environ.get("CSERIES_REQUIRE_BROWSER") != "1" else 1)
    check_manifests()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        check_first_run(browser)
        check_shell(browser)
        host = os.environ.get("CSERIES_PHONE_HOST", "").rstrip("/")
        if host:
            only = os.environ.get("CSERIES_PHONE_ONLY", "")
            phones = [p for p in PHONES if not only or str(p[0]) == only]
            cookies = check_host(browser, host, phones)
            spec = os.environ.get("CSERIES_PHONE_SEED", "")
            if cookies and spec:
                check_content(browser, host, cookies, seed_host(spec), phones)
            elif cookies:
                print("E. skipped: set CSERIES_PHONE_SEED=<host container>,<database container> to fill the "
                      "test Host with invented content")
        else:
            print("D. skipped: set CSERIES_PHONE_HOST to a test Host to open the desktop and its apps")
        browser.close()
    print("FAILED" if failed else "PASSED", f"({failed} failing)" if failed else "")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
