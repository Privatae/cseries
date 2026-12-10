#!/usr/bin/env python3
# gate-reads: server/applications/middleware.py — requires_first_party_app
# gate-reads: server/applications/registry.py — installed_first_party
# gate-reads: server/applications/build_contract.py — the store scope allowlist
# gate-reads: server/routes/brain.py — send, nudge and stop a Workbench turn
# gate-reads: server/routes/circles.py — send, nudge and stop a Circles turn
# gate-reads: server/routes/workbench_index.py — the Index's send
# gate-reads: server/routes/decisions.py — a decided question answered by a turn, and where an app may ask one
# gate-reads: server/routes/synaptive.py — minting and revoking an outside agent's MCP token
# gate-reads: server/agent_access/asks.py — taking a connected agent's access away
"""
Gate — an app may not start, steer or stop a turn of the Host.

A turn runs on the owner's key with the Host's whole tool set, whatever scopes
the calling app holds (an app's permissions are audit-only in the tool
dispatcher), and the words it is given are read as the person's. The routes
that start, steer or stop one took a scope and nothing else:

  * POST /api/brain/messages, /api/brain/turns/{id}/nudge and .../cancel took
    write:session, a scope a store app could declare;
  * POST /api/circles/messages, /api/circles/nudge, /api/circles/turns/{id}/cancel
    and /api/workbench/index/send took scopes a Host-built app may declare;
  * POST /api/decisions/{id}/resolve took resolve:decision (store-allowed) and,
    for a decision asked in a conversation, started a Host turn there; for one
    wrapping a platform change, relayed its approve to the platform;
  * DELETE /api/circles/threads/{id} (write:circles) stops the turn running in
    the thread it deletes.

The same holds for what decides who reaches the Host from outside, and for
where an app's question is answered:

  * POST /api/synaptive/tokens and DELETE /api/synaptive/tokens/{id} mint and
    revoke an outside agent's MCP token; POST /api/agent-access/connections/
    {id}/revoke and /api/agent-access/grants/{id}/revoke take a connected
    agent's access away. Each took write:session alone, which a Host-built app
    may declare;
  * POST /api/decisions/propose (write:decision, store-allowed) let an app name
    any conversation for the answer's turn, or wrap a platform change. Now only
    the platform's own apps may; any app still asks a decision answered nowhere.

Now each one admits only the platform's own apps (provenance native or
standard): a store app (community), a Host-built app (custom), a token whose
app is not installed and a failed provenance read are refused 403 before the
handler runs, and the Workbench and Circles windows still get through. A
decision asked nowhere starts no turn and any holder of the scope still
resolves it. write:session is off the store allowlist, so publish refuses it.

Runs the REAL ApplicationTokenMiddleware with real signed tokens in front of
the real routers; the pool, the turn start and the turn registry are stand-ins.
  APP_ROOT=<repo> python3 scripts/test_apps_cannot_run_host_turns.py
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import types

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


for _name in ("privatae.applications.middleware", "privatae.brain", "privatae.circles",
              "privatae.pc.decisions"):
    logging.getLogger(_name).setLevel(logging.CRITICAL)

# server.main is the whole app (it needs /app/dashboard); the routes reach for
# it lazily, so a stand-in module is enough, as other route gates do.
sys.modules.setdefault("server.main", types.ModuleType("server.main"))

from fastapi import FastAPI  # noqa: E402
import httpx  # noqa: E402

from server import brain_service  # noqa: E402
from server.applications import tokens  # noqa: E402
from server.applications.middleware import ApplicationTokenMiddleware  # noqa: E402
from server.routes import brain as brain_routes  # noqa: E402
from server.routes import circles as circles_routes  # noqa: E402
from server.routes import decisions as decisions_routes  # noqa: E402
from server.routes import workbench_index as index_routes  # noqa: E402
from server.routes import synaptive as synaptive_routes  # noqa: E402
from server.agent_access import asks as asks_routes  # noqa: E402

# Invented installs: the two windows that start turns, and one app per other
# provenance the registry knows, each holding every scope the routes take.
PROVENANCE = {
    "workbench": "standard",
    "circles": "standard",
    "settings": "native",
    "store-notes": "community",
    "built-notes": "custom",
}
ASKED_IN_A_THREAD, ASKED_NOWHERE, PLATFORM_CHANGE = 41, 42, 43
# Invented decision rows: where each is answered.
DECISIONS = {
    ASKED_IN_A_THREAD: {"session_id": "s-1", "context": {}},
    ASKED_NOWHERE: {"session_id": None, "context": {}},
    PLATFORM_CHANGE: {"session_id": None, "context": {"cseries_proposal": {"proposal_id": "p-1"}}},
}
THREAD = "6f1c2a52-8d4e-4b7a-9c31-2f0e5d6a7b80"


class FakePool:
    broken = False

    async def fetchrow(self, sql, *args):
        if "installed_applications" in sql:
            if FakePool.broken:
                raise OSError("pool went away")
            prov = PROVENANCE.get(args[0])
            return {"provenance": prov} if prov else None
        if "INSERT INTO decisions" in sql:
            reached.append("propose")
            return {"id": 99, "proposed_at": None}
        if "INSERT INTO mcp_client_tokens" in sql:
            reached.append("mint")
            import datetime
            return {"id": 5, "created_at": datetime.datetime(2026, 1, 1)}
        if "UPDATE mcp_client_tokens" in sql:
            reached.append("revoke token")
            return {"url_handle": "h-1"}
        return None

    async def fetchval(self, sql, *args):
        # Stands in for the guard's own SELECT on the row: answered in a
        # conversation, and (when the query asks) wrapping a platform change.
        if "FROM decisions" in sql:
            d = DECISIONS.get(args[0])
            if d is None:
                return None
            return (d["session_id"] is not None
                    or ("cseries_proposal" in sql and "cseries_proposal" in d["context"]))
        return None

    async def fetch(self, sql, *args):
        return []

    async def execute(self, sql, *args):
        return "OK"


_pool = FakePool()
brain_service.get_pool = lambda: _pool
brain_service._entity_id = 7

# Every way a guarded route reaches the Host, recorded instead of run.
reached: list[str] = []


async def _fake_send_message(**kw):
    reached.append("send_message")
    yield '2:[{"type":"turn","turn_id":"t-1"}]\n'


brain_service.send_message = _fake_send_message


class _FakeRec:
    turn_id = "t-1"
    entity_id = 7
    session_id = "s-1"
    room: dict = {}

    def describe(self):
        return {"turn_id": self.turn_id}


class _FakeRegistry:
    def active_for(self, key):
        return None

    def get(self, turn_id):
        reached.append("registry.get")
        return None  # an unknown turn: the handler answers 404 once reached

    def nudgeable(self, turn_id):
        reached.append("registry.nudgeable")
        return None  # the turn has ended: the handler answers 409 once reached

    async def cancel(self, turn_id):
        reached.append("registry.cancel")
        return {"ok": True}


import server.turn_registry as _tr  # noqa: E402
_tr.get_turn_registry = lambda: _FakeRegistry()


async def _fake_index_send_once(pool, eid, text, **kw):
    reached.append("index_send_once")
    return 200, {"ok": True}


index_routes.index_send_once = _fake_index_send_once
index_routes._ctx = lambda: (_pool, 7)
decisions_routes._self_entity_id = lambda: 7

import server.decisions_service as _ds  # noqa: E402


async def _fake_resolve(pool, entity_id, decision_id, chosen_key, rationale):
    reached.append("resolve")
    return {"ok": True, "decision_id": decision_id}


_ds.resolve_decision_service = _fake_resolve


async def _no_neighbour(*a, **k):
    return None


async def _fake_inbox(*a, **k):
    return "m-1"


decisions_routes._find_pattern_neighbor = _no_neighbour
decisions_routes._write_inbox_for_decision = _fake_inbox
# No embedding call leaves the process: the propose writes its row unembedded.
try:
    import mastercode.memory_engine as _me  # noqa: E402
except Exception:  # noqa: BLE001
    _me = types.ModuleType("mastercode.memory_engine")
    sys.modules["mastercode.memory_engine"] = _me


async def _no_embedding(text):
    return None


_me._get_memory_embedding = _no_embedding


async def _fake_push(action, handle, eid):
    reached.append(f"handle {action}")


synaptive_routes._push_handle_event = _fake_push
asks_routes._pool_eid = lambda: (_pool, 7)


async def _fake_revoke_connection(pool, eid, cid):
    reached.append("revoke connection")
    return True


async def _fake_revoke_grant(pool, eid, gid):
    reached.append("revoke grant")
    return True


asks_routes.store.revoke_connection = _fake_revoke_connection
asks_routes.store.revoke_grant = _fake_revoke_grant

import mastercode.circles_threads as _ct  # noqa: E402


async def _fake_delete_thread(pool, eid, tid):
    reached.append("delete thread")
    return {"cancelled_ids": []}


_ct.delete_thread = _fake_delete_thread

SECRET = b"host-turn-gate-secret-32-bytes!!"
app = FastAPI()
app.add_middleware(ApplicationTokenMiddleware)
app.state.kernel_secret = SECRET
for _r in (brain_routes.router, circles_routes.router, index_routes.router,
           decisions_routes.router, synaptive_routes.router, asks_routes.router):
    app.include_router(_r)

ALL_SCOPES = ("write:session", "write:circles", "write:projects", "read:brain_memory",
              "resolve:decision", "write:decision")


def tok(app_id, *perms):
    return tokens.mint(SECRET, app_id=app_id, permissions=list(perms or ALL_SCOPES))[0]


async def call(method, path, body, token=None):
    hdr = {"X-Application-Token": token} if token else {}
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        r = await c.request(method, path, json=body, headers=hdr)
        return r.status_code, r.text


async def post(path, body, token=None):
    return await call("POST", path, body, token)


def run(coro):
    return asyncio.run(coro)


def refused_as_app(st, txt):
    return st == 403 and "may not" in txt and "your own windows" in txt


# (label, path, body, the windows that use it, proof the handler ran: a
# stand-in it reached, or an answer only the handler itself gives). The two
# Circles bodies are ones the handler refuses on its own (no words, a bad
# client id), so its answer shows the guard let the window through without the
# test standing in for the whole send.
ROUTES = [
    ("Workbench send", "/api/brain/messages", {"message": "Invented words"}, ("workbench",),
     "send_message"),
    ("Workbench nudge", "/api/brain/turns/t-1/nudge", {"text": "Invented words"}, ("workbench",),
     "registry.nudgeable"),
    ("Workbench stop", "/api/brain/turns/t-1/cancel", {}, ("workbench",), "registry.cancel"),
    ("Circles send", "/api/circles/messages", {"kind": "self", "message": ""}, ("circles",),
     '"empty_body"'),
    ("Circles nudge", "/api/circles/nudge",
     {"session_id": "s-1", "text": "Invented words", "client_id": "not ok!"}, ("circles",),
     '"bad_client_id"'),
    ("Circles stop", "/api/circles/turns/t-1/cancel", {}, ("circles",), "registry.cancel"),
    ("Index send", "/api/workbench/index/send",
     {"text": "Invented words", "request_id": "r-1"}, ("workbench",), "index_send_once"),
    ("answer to a decision asked in a thread", f"/api/decisions/{ASKED_IN_A_THREAD}/resolve",
     {"chosen_key": "a"}, ("workbench", "settings"), "resolve"),
    ("answer to a decision wrapping a platform change",
     f"/api/decisions/{PLATFORM_CHANGE}/resolve", {"chosen_key": "a"}, ("settings",), "resolve"),
    ("Circles thread delete", ("DELETE", f"/api/circles/threads/{THREAD}"), None, ("circles",),
     "delete thread"),
    ("outside agent token mint", "/api/synaptive/tokens", {"name": "Invented agent"},
     ("settings",), "mint"),
    ("outside agent token revoke", ("DELETE", "/api/synaptive/tokens/5"), None, ("settings",),
     "revoke token"),
    ("connected agent disconnect", "/api/agent-access/connections/3/revoke", {}, ("settings",),
     "revoke connection"),
    ("connected agent grant take-back", "/api/agent-access/grants/4/revoke", {}, ("settings",),
     "revoke grant"),
    ("decision asked into a conversation", "/api/decisions/propose",
     {"prompt": "Invented question", "options": [{"key": "a", "label": "A"},
                                                 {"key": "b", "label": "B"}],
      "session_id": "s-1"}, ("circles", "settings"), "propose"),
    ("decision wrapping a platform change", "/api/decisions/propose",
     {"prompt": "Invented question", "options": [{"key": "approve", "label": "Approve"},
                                                 {"key": "reject", "label": "Reject"}],
      "context": {"cseries_proposal": {"proposal_id": "p-1"}}}, ("settings",), "propose"),
]


def send(path, body, token=None):
    method, path = path if isinstance(path, tuple) else ("POST", path)
    return run(call(method, path, body, token))


for label, path, body, windows, ran in ROUTES:
    for app_id in ("store-notes", "built-notes", "never-installed"):
        reached.clear()
        st, txt = send(path, body, tok(app_id))
        check(f"{label}: {app_id} ({PROVENANCE.get(app_id, 'not installed')}) holding every "
              f"scope is refused 403 before the handler runs",
              refused_as_app(st, txt) and not reached, f"{st} {txt[:200]} reached={reached}")
    for app_id in windows:
        reached.clear()
        st, txt = send(path, body, tok(app_id))
        check(f"{label}: the {app_id} window ({PROVENANCE[app_id]}) gets through to the handler",
              st not in (401, 403, 500) and (ran in reached or ran in txt),
              f"{st} {txt[:200]} reached={reached}")
    FakePool.broken = True
    reached.clear()
    st, txt = send(path, body, tok(windows[0]))
    FakePool.broken = False
    check(f"{label}: a failed provenance read refuses, never runs",
          refused_as_app(st, txt) and not reached, f"{st} {txt[:200]} reached={reached}")
    st, _ = send(path, body)
    check(f"{label}: no token is 401", st == 401, str(st))

# The window's path runs end to end where the stand-ins allow it.
reached.clear()
st, txt = run(post("/api/brain/messages", {"message": "Invented words"}, tok("workbench")))
check("Workbench send: the window's words start the turn",
      st == 200 and reached == ["send_message"], f"{st} {txt[:200]} reached={reached}")
reached.clear()
st, txt = run(post("/api/brain/turns/t-1/cancel", {}, tok("workbench")))
check("Workbench stop: the window's stop reaches the registry",
      reached == ["registry.cancel"], f"{st} {txt[:200]} reached={reached}")
reached.clear()
st, txt = run(post("/api/circles/turns/t-1/cancel", {}, tok("circles")))
check("Circles stop: the window's stop reaches the registry",
      st == 200 and reached == ["registry.cancel"], f"{st} {txt[:200]} reached={reached}")
reached.clear()
st, txt = run(post("/api/workbench/index/send", {"text": "Invented words", "request_id": "r-1"},
                   tok("workbench")))
check("Index send: the window's send runs",
      st == 200 and reached == ["index_send_once"], f"{st} {txt[:200]} reached={reached}")
reached.clear()
st, txt = run(post(f"/api/decisions/{ASKED_IN_A_THREAD}/resolve", {"chosen_key": "a"},
                   tok("settings")))
check("decision asked in a thread: a platform app resolves it",
      st == 200 and reached == ["resolve"], f"{st} {txt[:200]} reached={reached}")

# A decision asked nowhere starts no turn: any holder of the scope resolves it.
for app_id in ("store-notes", "built-notes"):
    reached.clear()
    st, txt = run(post(f"/api/decisions/{ASKED_NOWHERE}/resolve", {"chosen_key": "a"},
                       tok(app_id, "resolve:decision")))
    check(f"decision asked nowhere: {app_id} still resolves it (no turn starts)",
          st == 200 and reached == ["resolve"], f"{st} {txt[:200]} reached={reached}")

# A decision answered nowhere and wrapping nothing: any holder of write:decision
# still asks it, and its row is written.
for app_id in ("store-notes", "built-notes"):
    reached.clear()
    st, txt = run(post("/api/decisions/propose",
                       {"prompt": "Invented question",
                        "options": [{"key": "a", "label": "A"}, {"key": "b", "label": "B"}],
                        "context": {"note": "invented"}},
                       tok(app_id, "write:decision")))
    check(f"decision asked nowhere: {app_id} still proposes it",
          st == 200 and reached == ["propose"], f"{st} {txt[:200]} reached={reached}")

# The mint from the platform's own window runs to the end and returns a token.
reached.clear()
st, txt = run(post("/api/synaptive/tokens", {"name": "Invented agent"}, tok("settings")))
check("outside agent token mint: the Settings window still gets its token",
      st == 200 and '"token":"mcp_' in txt.replace(" ", "") and reached == ["mint", "handle register"],
      f"{st} {txt[:200]} reached={reached}")

# Scope still comes first: a platform window without the scope is 403 on scope.
for path in ("/api/synaptive/tokens", "/api/agent-access/grants/4/revoke"):
    st, txt = run(post(path, {"name": "x"}, tok("settings", "read:session")))
    check(f"{path}: a platform window without write:session is still refused on scope",
          st == 403 and "did not declare" in txt, f"{st} {txt[:200]}")

st, txt = run(post("/api/brain/messages", {"message": "x"}, tok("workbench", "read:session")))
check("Workbench send: a platform window without write:session is still refused on scope",
      st == 403 and "did not declare" in txt, f"{st} {txt[:200]}")

# Publish: a store app may not declare write:session.
from server.applications.build_contract import COMMUNITY_ALLOWED_SCOPES  # noqa: E402
check("a store app may not declare write:session (off the publish allowlist)",
      "write:session" not in COMMUNITY_ALLOWED_SCOPES)
check("a store app still declares read:session", "read:session" in COMMUNITY_ALLOWED_SCOPES)


print()
if _failures:
    print(f"FAIL  {_failures} check(s) failed")
    sys.exit(1)
print("PASS  an app may not start, steer or stop a Host turn")
