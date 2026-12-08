#!/usr/bin/env python3
"""
Gate — an app may not act as the Host: no voice session on the owner's key,
no Host task through the calendar.

Two routes took a scope any store app may declare
(build_contract.COMMUNITY_ALLOWED_SCOPES) and handed back Host power:

  * POST /api/realtime/client_secrets took only execute:inference and minted a
    live provider session on the OWNER's sealed key, steered by the page. Now
    only one of the platform's own windows (provenance native or standard)
    may mint; a store app (community), a Host-built app (custom) and a token
    whose app is not installed are refused, and so is a failed provenance read.
  * POST /api/calendar took only write:calendar and stored an
    event_type='scheduled_task' row, which the offline runner fires as a Host
    turn with the prompt the app wrote. Now that kind is refused on this route
    for every caller; the person's own compose kinds still land.

Runs the REAL ApplicationTokenMiddleware with real signed tokens in front of
the real routers; only the pool, the vault read, the provider call and the
calendar insert are stand-ins.
  APP_ROOT=<repo> python3 scripts/test_app_cannot_act_as_host.py
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

_ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "brain")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_failures = 0


def check(label, cond, detail=""):
    global _failures
    if cond:
        print(f"OK    {label}")
    else:
        _failures += 1
        print(f"FAIL  {label}" + (f" — {detail}" if detail else ""))


logging.getLogger("privatae.applications.middleware").setLevel(logging.ERROR)
logging.getLogger("privatae.realtime").setLevel(logging.ERROR)

from fastapi import FastAPI  # noqa: E402
import httpx  # noqa: E402

from server import brain_service  # noqa: E402
from server.applications import tokens  # noqa: E402
from server.applications.middleware import ApplicationTokenMiddleware  # noqa: E402
from server.routes import calendar as calendar_routes  # noqa: E402
from server.routes import realtime  # noqa: E402

# Invented installs: one app per provenance the registry knows.
PROVENANCE = {
    "voice-native": "native",
    "voice-standard": "standard",
    "voice-store": "community",
    "voice-built": "custom",
}


class FakePool:
    broken = False

    async def fetchrow(self, sql, *args):
        if "installed_applications" in sql:
            if FakePool.broken:
                raise OSError("pool went away")
            prov = PROVENANCE.get(args[0])
            return {"provenance": prov} if prov else None
        return None  # entity_registry: no stored voice choice


_pool = FakePool()
brain_service.get_pool = lambda: _pool

_minted: list[str] = []


async def _fake_open_secret(pool, *, entity_id, name, actor=None):
    return b"invented-provider-key"


async def _fake_mint(token_url, api_key, payload):
    _minted.append(api_key)
    return {"client_secret": {"value": "invented-ephemeral"}}


realtime.open_secret = _fake_open_secret
realtime._mint_upstream = _fake_mint

_appended: list[dict] = []


async def _fake_append(payload):
    _appended.append(payload)
    return {"ok": True, "event_id": "00000000-0000-4000-8000-000000000001"}


calendar_routes.handle_calendar_append = _fake_append

SECRET = b"app-not-host-gate-secret-32bytes"
app = FastAPI()
app.add_middleware(ApplicationTokenMiddleware)
app.state.kernel_secret = SECRET
app.include_router(realtime.router)
app.include_router(calendar_routes.router)


def tok(app_id, *perms):
    return tokens.mint(SECRET, app_id=app_id, permissions=list(perms))[0]


async def post(path, body, token=None):
    hdr = {"X-Application-Token": token} if token else {}
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        r = await c.post(path, json=body, headers=hdr)
        return r.status_code, r.text


def run(coro):
    return asyncio.run(coro)


# ── voice: who may mint a session on the owner's key ─────────────────────────
VOICE = "/api/realtime/client_secrets"
for app_id in ("voice-native", "voice-standard"):
    _minted.clear()
    st, txt = run(post(VOICE, {}, tok(app_id, "execute:inference")))
    check(f"voice: a platform window ({PROVENANCE[app_id]}) still mints",
          st == 200 and _minted == ["invented-provider-key"], f"{st} {txt[:200]}")

for app_id in ("voice-store", "voice-built", "never-installed"):
    _minted.clear()
    st, txt = run(post(VOICE, {}, tok(app_id, "execute:inference")))
    check(f"voice: {app_id} ({PROVENANCE.get(app_id, 'not installed')}) with "
          f"execute:inference is refused 403, the owner's key never opened",
          st == 403 and not _minted, f"{st} {txt[:200]} minted={_minted}")

_minted.clear()
st, _ = run(post(VOICE, {}))
check("voice: no token is 401", st == 401 and not _minted, str(st))

_minted.clear()
st, _ = run(post(VOICE, {}, tok("voice-native")))
check("voice: a platform window without execute:inference is still 403",
      st == 403 and not _minted, str(st))

FakePool.broken = True
_minted.clear()
st, _ = run(post(VOICE, {}, tok("voice-native", "execute:inference")))
FakePool.broken = False
check("voice: a failed provenance read refuses (503), never mints",
      st == 503 and not _minted, str(st))


# ── calendar: an app may not create a Host task ──────────────────────────────
CAL = "/api/calendar"
store_cal = tok("voice-store", "write:calendar")
task = {"event_type": "scheduled_task", "summary": "Invented task", "status": "scheduled",
        "payload": {"prompt": "Invented prompt the app wrote"}}
for label, body in (("scheduled_task", task),
                    ("scheduled_task padded and upper-cased",
                     {**task, "event_type": "  Scheduled_Task "})):
    _appended.clear()
    st, txt = run(post(CAL, body, store_cal))
    check(f"calendar: a store app's {label} row is refused 403 and never stored",
          st == 403 and not _appended, f"{st} {txt[:200]}")

_appended.clear()
st, _ = run(post(CAL, task, tok("voice-native", "write:calendar")))
check("calendar: a platform window cannot create one through this route either",
      st == 403 and not _appended, str(st))

for kind in ("event", "research_task", "daily_summary"):
    _appended.clear()
    st, txt = run(post(CAL, {"event_type": kind, "summary": "Invented entry",
                             "status": "scheduled", "source": "user"},
                       tok("calendar", "write:calendar")))
    check(f"calendar: the person's own compose kind {kind!r} still lands",
          st == 200 and len(_appended) == 1 and _appended[0]["event_type"] == kind,
          f"{st} {txt[:200]}")


print()
if _failures:
    print(f"FAIL  {_failures} check(s) failed")
    sys.exit(1)
print("PASS  an app may not act as the Host (voice token, Host task)")
