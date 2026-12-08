#!/usr/bin/env python3
"""Gate: a desktop document that reloads itself keeps a working desktop, and a
forged hello still never gets the bridge's port.

The shell (dashboard/base/js/desktop-surface.js) binds the bridge's first
`desktop:hello` per frame. A document that runs location.reload() gets a new
bridge with a new port; the old port's far end died with the old document.
Before, the second hello was ignored and every launch went nowhere until the
next remount. Now the bridge says `desktop:goodbye` through its port on a
trusted pagehide, every hello carries the frame's nonce, and the shell binds
exactly the next nonce-carrying hello after the goodbye.

This runs the REAL desktop-surface.js and the REAL bridge source it injects
(taken from the frame's srcdoc) in node, with a stand-in shell page and a
stand-in frame window per document. No browser: the MessageChannel, the
MessagePort.prototype.postMessage and the MessageEvent `data` getter the
bridge captures are node's own. Pins:
  - first load: hello binds, a launch after a trusted press reaches the shell;
  - reload: goodbye, the new document's hello binds, its launch reaches it;
  - a new document's hello that arrives BEFORE the old goodbye still binds;
  - a script-dispatched (untrusted) pagehide sends no goodbye;
  - the bridge removes its own <script> element (the nonce is not left in
    the document for its scripts to read);
  - a hello without the nonce, or with a wrong one, never binds — neither
    while a port is bound nor after a goodbye (a document that navigated
    itself to a data:/blob: URL), and its port's launches go nowhere.

Skips (prints SKIP, exits 0) when node is not installed.

Run: python3 scripts/test_desktop_rehello.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SURFACE = ROOT / "dashboard" / "base" / "js" / "desktop-surface.js"

fails: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(name)


HARNESS = r"""
'use strict';
const vm = require('node:vm');
const fs = require('node:fs');
const SRC = fs.readFileSync(process.argv[2], 'utf8');
const out = {};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ── The shell page, stand-in ──────────────────────────────────────────
const launched = [];
const winListeners = {};
const docListeners = {};
const classList = () => ({ toggle() {}, add() {}, remove() {}, contains() { return false; } });
let frame = null;
const contentWindow = {};          // one WindowProxy for the frame's whole life
const desk = {
  classList: classList(),
  firstChild: null,
  insertBefore(f) { frame = f; },
};
function makeFrame() {
  const ls = {};
  return {
    classList: classList(), contentWindow, srcdoc: '',
    setAttribute() {}, remove() {},
    addEventListener(t, fn) { (ls[t] = ls[t] || []).push(fn); },
  };
}
const shellWindow = {
  innerWidth: 1280, innerHeight: 800,
  addEventListener(t, fn) { (winListeners[t] = winListeners[t] || []).push(fn); },
  AppRunner: { launch(id) { launched.push(id); } },
  CSeriesSandbox: { withSandboxCsp: (h) => h },
  matchMedia: () => ({ matches: false }),
};
const shellDocument = {
  visibilityState: 'hidden',
  documentElement: { style: { setProperty() {} } },
  body: { classList: classList() },
  addEventListener(t, fn) { (docListeners[t] = docListeners[t] || []).push(fn); },
  dispatchEvent() {},
  getElementById(id) { return id === 'desktop' ? desk : null; },
  createElement(t) { return t === 'iframe' ? makeFrame() : {}; },
  querySelectorAll() { return []; },
  querySelector() { return null; },
};
const HTML = '<!DOCTYPE html><html><head><meta name="cseries-desktop" content="desktop"></head><body></body></html>';
const APPS = [{ id: 'circles', name: 'Circles', system: true }, { id: 'settings', name: 'Settings', system: true },
              { id: 'notes', name: 'Notes', system: true }, { id: 'files', name: 'Files', system: true }];
async function fakeFetch(url) {
  const ok = (body, text) => ({ ok: true, status: 200, json: async () => body, text: async () => text });
  if (url === '/api/applications') return ok({ applications: APPS });
  if (url === '/d.html') return ok(null, HTML);
  return { ok: false, status: 503, json: async () => ({}), text: async () => '' };
}
const shell = vm.createContext({
  window: shellWindow, document: shellDocument, fetch: fakeFetch, console,
  setTimeout, clearTimeout, setInterval, clearInterval, crypto, CustomEvent,
  MutationObserver: undefined, Uint8Array, Promise, Map, Set, Array, JSON, Date, Math, Number, String,
});
vm.runInContext(SRC, shell, { filename: 'desktop-surface.js' });
const DS = shellWindow.DesktopSurface;

// Window-level postMessage from the frame to the shell: async, like a browser.
function toShell(data, ports) {
  setTimeout(() => {
    for (const fn of winListeners.message || []) fn({ source: contentWindow, data, ports: ports || [] });
  }, 0);
}

// ── One document in the frame: runs the bridge the shell injected ──────
function loadDocument(srcdoc) {
  const m = /<script data-cseries-desktop>([\s\S]*?)<\/script>/.exec(srcdoc);
  const ls = {};
  let removed = false;
  const script = { parentNode: { removeChild() { removed = true; } } };
  const doc = {
    readyState: 'complete', currentScript: script,
    addEventListener() {}, dispatchEvent() {},
    querySelectorAll() { return []; }, querySelector() { return null; },
    createElement() { return { setAttribute() {}, style: {} }; },
    body: { appendChild() {} }, documentElement: { appendChild() {} },
  };
  const w = {
    parent: { postMessage(data, _origin, ports) { toShell(JSON.parse(JSON.stringify(data)), ports); } },
    addEventListener(t, fn) { (ls[t] = ls[t] || []).push(fn); },
  };
  const ctx = vm.createContext({
    window: w, document: doc, performance, MessageChannel, MessagePort, MessageEvent,
    Reflect, Object, Array, String, setTimeout, clearTimeout, setInterval, clearInterval,
    CustomEvent, console,
  });
  vm.runInContext(m[1], ctx, { filename: 'bridge.js' });
  const fire = (t, ev) => { for (const fn of ls[t] || []) fn(ev); };
  return {
    get api() { return w.CSeriesDesktop; },
    get scriptRemoved() { return removed; },
    press() { fire('pointerdown', { isTrusted: true, target: {} }); },
    pagehide(trusted) { fire('pagehide', { isTrusted: trusted }); },
    launch(id) { this.press(); return w.CSeriesDesktop.launch(id); },
  };
}

(async () => {
  for (const fn of docListeners.DOMContentLoaded || []) fn();
  DS.apply({ wallpaper: 'html', desktop_html_url: '/d.html', desktop_updated_at: 's1' });
  await sleep(50);
  out.mounted = !!frame;
  const srcdoc = frame.srcdoc;
  out.nonce_in_srcdoc = /nonce:"[0-9a-f]{32}"/.test(srcdoc);

  // 1. First load.
  const d1 = loadDocument(srcdoc);
  await sleep(150);
  out.first_bound = DS.bound;
  out.first_script_removed = d1.scriptRemoved;
  d1.launch('circles');
  await sleep(350);
  out.first_launch = launched.includes('circles');

  // 2. A script-dispatched pagehide is not a goodbye.
  d1.pagehide(false);
  await sleep(50);
  out.untrusted_pagehide_keeps_port = DS.bound;
  d1.launch('notes');
  await sleep(350);
  out.untrusted_pagehide_launch = launched.includes('notes');

  // 3. A forged hello (no nonce, then a wrong one) while bound: ignored.
  const forged1 = new MessageChannel();
  toShell({ type: 'desktop:hello' }, [forged1.port2]);
  const forged2 = new MessageChannel();
  toShell({ type: 'desktop:hello', nonce: '0'.repeat(32) }, [forged2.port2]);
  await sleep(50);
  forged1.port1.postMessage({ type: 'desktop:launch', app_id: 'files' });
  forged2.port1.postMessage({ type: 'desktop:launch', app_id: 'files' });
  await sleep(350);
  out.forged_while_bound_launch = launched.includes('files');

  // 4. The document reloads itself: goodbye, then the new bridge's hello.
  d1.pagehide(true);
  const d2 = loadDocument(srcdoc);
  await sleep(150);
  out.reload_bound = DS.bound;
  d2.launch('settings');
  await sleep(350);
  out.reload_launch = launched.includes('settings');

  // 5. The next reload's hello lands BEFORE the old document's goodbye.
  const before = launched.length;
  const d3 = loadDocument(srcdoc);
  await sleep(50);
  d2.pagehide(true);
  await sleep(150);
  out.early_hello_bound = DS.bound;
  d3.launch('circles');
  await sleep(350);
  out.early_hello_launch = launched.length === before + 1 && launched[launched.length - 1] === 'circles';

  // 6. The document navigates itself away (a data:/blob: URL): goodbye, and
  //    the new document has no bridge — its forged hellos never bind.
  d3.pagehide(true);
  await sleep(50);
  const forged3 = new MessageChannel();
  toShell({ type: 'desktop:hello' }, [forged3.port2]);
  const forged4 = new MessageChannel();
  toShell({ type: 'desktop:hello', nonce: 'ff'.repeat(16) }, [forged4.port2]);
  await sleep(150);
  out.forged_after_goodbye_bound = DS.bound;
  forged3.port1.postMessage({ type: 'desktop:launch', app_id: 'files' });
  forged4.port1.postMessage({ type: 'desktop:launch', app_id: 'files' });
  await sleep(350);
  out.forged_after_goodbye_launch = launched.includes('files');

  // 7. A fresh mount gets a different nonce.
  DS.apply({ wallpaper: 'html', desktop_html_url: '/d.html', desktop_updated_at: 's2' });
  await sleep(50);
  const n1 = /nonce:"([0-9a-f]{32})"/.exec(srcdoc);
  const n2 = /nonce:"([0-9a-f]{32})"/.exec(frame.srcdoc);
  out.fresh_nonce_per_frame = !!(n1 && n2 && n1[1] !== n2[1]);

  process.stdout.write(JSON.stringify(out) + '\n');
  process.exit(0);
})().catch((e) => { process.stdout.write(JSON.stringify({ error: String(e && e.stack || e) }) + '\n'); process.exit(0); });
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP desktop re-hello: node is not installed")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "rehello.cjs"
        harness.write_text(HARNESS, encoding="utf-8")
        r = subprocess.run([node, str(harness), str(SURFACE)], capture_output=True, text=True, timeout=60)
    last = (r.stdout.strip().splitlines() or [""])[-1]
    try:
        out = json.loads(last)
    except ValueError:
        check("the harness ran", False, (r.stdout + r.stderr)[-800:])
        return 1
    if "error" in out:
        check("the harness ran", False, out["error"][-800:])
        return 1

    check("the desktop document mounts", out.get("mounted") is True)
    check("the bridge source carries a 128-bit nonce", out.get("nonce_in_srcdoc") is True)
    check("first load: the hello binds", out.get("first_bound") is True)
    check("the bridge removes its own <script> element", out.get("first_script_removed") is True)
    check("first load: a launch reaches the shell", out.get("first_launch") is True)
    check("an untrusted pagehide sends no goodbye (port stays bound)",
          out.get("untrusted_pagehide_keeps_port") is True and out.get("untrusted_pagehide_launch") is True)
    check("a forged hello while bound gets no launch through", out.get("forged_while_bound_launch") is False)
    check("after a reload: the new bridge's hello binds", out.get("reload_bound") is True)
    check("after a reload: a launch reaches the shell", out.get("reload_launch") is True)
    check("a reload whose hello beats the goodbye still binds", out.get("early_hello_bound") is True)
    check("a reload whose hello beats the goodbye: its launch reaches the shell",
          out.get("early_hello_launch") is True)
    check("after a goodbye, a forged hello (no or wrong nonce) never binds",
          out.get("forged_after_goodbye_bound") is False)
    check("after a goodbye, a forged port's launches go nowhere",
          out.get("forged_after_goodbye_launch") is False)
    check("each mounted frame gets a fresh nonce", out.get("fresh_nonce_per_frame") is True)

    if fails:
        print(f"FAILED: {len(fails)} check(s)")
        return 1
    print("OK: a reloaded desktop document re-handshakes; a forged hello never binds")
    return 0


if __name__ == "__main__":
    sys.exit(main())
