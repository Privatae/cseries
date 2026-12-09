#!/usr/bin/env python3
# gate-reads: server/applications/installer.py — the install refusal for a platform-owned id
# gate-reads: server/applications/registry.py — installed_first_party and token_app_in
# gate-reads: server/routes/applications.py — the ship path and app_runtime
# gate-reads: server/routes/tickets.py — the person's surfaces
# gate-reads: server/routes/approvals.py — the person's approvals
# gate-reads: server/routes/limits.py — the person's limits
# gate-reads: server/routes/brain.py — the memory audience
# gate-reads: server/routes/circles.py — the thread allowance and turn defaults
# gate-reads: brain/mastercode/runtime/root_turn.py — words into the root thread
"""An app id the platform owns stays the platform's.

THE DEFECT. Provenance is fixed by who signed a bundle (installer.install_bundle:
a Host's own key, entity_signing, may sign `custom` only; the store's community
key `community` only; the platform's key `native`/`standard`). The app ID is
not: it is whatever the manifest says, and install_bundle then replaced any
install of the same id. So a Host-built app declaring id 'network' or 'circles'
replaced the platform's own window, and every route that trusted a token by
its app id alone handed it what that id is given: deciding the person's
tickets (routes/tickets.py PERSON_SURFACES), the person's passkey approvals,
the person's limits, words into the root thread, a kernel app's whole memory,
the App Store's control over other apps' backends.

WHAT THIS PROVES, against the real functions (only the pool, the trust-store
lookup and the signature check are stubbed):

  1. install_bundle refuses a custom or community app whose id is the
     platform's: image-baked (scripts/image_baked_apps.txt), in a first-party
     bundle the image carries, or installed here as native/standard. The
     refusal says what to do.
  2. a custom app updating its own earlier custom install still installs, and
     a platform-signed app of that id still installs over anything.
  3. a token with app id circles/workbench (or settings, oracle, app-store) is
     trusted only when that app is installed with a first-party provenance.

Container-free: no DB, no network.
Run: APP_ROOT=<repo> python3 scripts/test_first_party_ids_stay_first_party.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

_ROOT = Path(os.environ.get("APP_ROOT") or Path(__file__).resolve().parent.parent)
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "brain"))

from server import brain_service  # noqa: E402
from server.applications import installer  # noqa: E402

FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global FAILED
    print(("  ok    " if cond else "  FAIL  ") + name)
    if not cond:
        FAILED += 1
        if detail:
            for line in str(detail).strip().splitlines():
                print("          " + line)


class _Conn:
    def __init__(self, rows: dict[str, str]) -> None:
        self.rows = rows

    async def fetchrow(self, sql: str, *args):
        if "installed_applications" in sql and args:
            prov = self.rows.get(args[0])
            return None if prov is None else {"provenance": prov}
        return None

    async def fetch(self, sql: str, *args):
        return []


class _Acquire:
    def __init__(self, conn) -> None:
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *exc):
        return False


class FakePool:
    """installed_applications as {id: provenance}; nothing else."""

    def __init__(self, rows: dict[str, str] | None = None) -> None:
        self.conn = _Conn(dict(rows or {}))

    def acquire(self):
        return _Acquire(self.conn)

    async def fetchrow(self, sql: str, *args):
        return await self.conn.fetchrow(sql, *args)


# ── 1/2. the installer ────────────────────────────────────────────────────────

class _Key:
    def __init__(self, allowed: set[str]) -> None:
        self.public_key = b"k"
        self.fingerprint = "fp"
        self.publisher = "test"
        self.provenance_allowed = allowed


class _Contents:
    def __init__(self, app_id: str, provenance: str) -> None:
        self.manifest_yaml = (
            f"id: {app_id}\nname: Test app\nentrypoint: index.html\n"
            f'version: "1.0.0"\nprovenance: {provenance}\n').encode()


SENTINEL = "target_entities"  # the gate after the one under test


def install(app_id: str, provenance: str, rows: dict[str, str] | None = None) -> str:
    """Run the REAL install_bundle up to the per-entity scope gate (forced to
    refuse, so reaching it proves every earlier gate let the bundle through).
    Returns the InstallError text."""
    saved = (installer.trust_store.list_active_keys, installer.bundles.verify_any,
             installer.installs_on_this_entity)

    async def _keys(_pool):
        return [_Key({provenance})]

    installer.trust_store.list_active_keys = _keys
    installer.bundles.verify_any = lambda b, trusted_keys: (_Contents(app_id, provenance), b"k")
    installer.installs_on_this_entity = lambda _m: False
    try:
        asyncio.run(installer.install_bundle(FakePool(rows), b"stub", source="self",
                                             check_entitlement=False))
        return "<no error>"
    except installer.InstallError as e:
        return str(e)
    except Exception as e:  # noqa: BLE001
        return f"<unexpected {type(e).__name__}: {e}>"
    finally:
        (installer.trust_store.list_active_keys, installer.bundles.verify_any,
         installer.installs_on_this_entity) = saved


def refused(err: str) -> bool:
    return "comes with this Host" in err


print("1. a custom or community app cannot take an id the platform owns")
for app_id in ("circles", "workbench", "network", "keys", "settings"):
    err = install(app_id, "custom")
    check(f"custom {app_id!r} is refused", refused(err), err)
err = install("circles", "custom")
check("the refusal tells the Host what to do", "id of its own" in err and "app.yaml" in err, err)
err = install("network", "community")
check("a community 'network' is refused too", refused(err), err)
err = install("my-tracker", "custom", {"my-tracker": "standard"})
check("an id installed here as standard (not in any list) is refused", refused(err), err)

# The store-lane first-party ids (browser, security, app-store...) are in the
# image's factory-bundles, not in the baked list. Point the installer at this
# repo's copy of that directory, as the image has it at /app/factory-bundles.
_saved_dir, _saved_cache = installer.LEGACY_FACTORY_BUNDLE_DIR, installer._FIRST_PARTY_IMAGE_IDS
installer.LEGACY_FACTORY_BUNDLE_DIR = _ROOT / "factory-bundles"
installer._FIRST_PARTY_IMAGE_IDS = None
try:
    err = install("browser", "custom")
    check("custom 'browser' (store-lane, not installed here) is refused", refused(err), err)
finally:
    installer.LEGACY_FACTORY_BUNDLE_DIR = _saved_dir
    installer._FIRST_PARTY_IMAGE_IDS = _saved_cache

print("2. what must keep working")
err = install("my-tracker", "custom", {"my-tracker": "custom"})
check("a custom app updating its own custom install passes", SENTINEL in err, err)
err = install("my-tracker", "custom")
check("a new custom app with an id of its own passes", SENTINEL in err, err)
err = install("circles", "standard", {"circles": "custom"})
check("the platform's own 'circles' installs over a custom one", SENTINEL in err, err)


# ── 3. tokens trusted by app id ───────────────────────────────────────────────

class _Tok:
    def __init__(self, app_id: str) -> None:
        self.app_id = app_id
        self.permissions = ["read:brain_memory"]


class _Req:
    def __init__(self, app_id: str) -> None:
        self.state = type("S", (), {"app_token": _Tok(app_id)})()
        self.headers = {}


def with_pool(rows: dict[str, str], coro_fn):
    saved = brain_service.get_pool
    brain_service.get_pool = lambda: FakePool(rows)
    try:
        return asyncio.run(coro_fn())
    finally:
        brain_service.get_pool = saved


print("3. a token's app id is trusted only as the platform signed that app")
from server.routes import tickets  # noqa: E402

for app_id in ("circles", "workbench"):
    got = with_pool({app_id: "custom"}, lambda: tickets._route_actor(_Req(app_id)))
    check(f"tickets: a custom {app_id!r} token is not the person", got == f"app:{app_id}", got)
    got = with_pool({app_id: "standard"}, lambda: tickets._route_actor(_Req(app_id)))
    check(f"tickets: the platform's {app_id!r} token is the person", got == "user", got)
got = with_pool({}, lambda: tickets._route_actor(_Req("circles")))
check("tickets: no installed row is not the person", got == "app:circles", got)

from server.routes import limits  # noqa: E402

got = with_pool({"settings": "custom"}, lambda: limits._person(_Req("settings")))
check("limits: a custom 'settings' token does not write the person's limits", got is False, str(got))
got = with_pool({"settings": "native"}, lambda: limits._person(_Req("settings")))
check("limits: the platform's Settings does", got is True, str(got))

from server.routes import approvals  # noqa: E402
from fastapi import HTTPException  # noqa: E402


async def _approvals_person():
    try:
        await approvals._person(_Req("workbench"))
        return "passed"
    except HTTPException as e:
        return e.status_code


got = with_pool({"workbench": "custom"}, _approvals_person)
check("approvals: a custom 'workbench' token is refused before any passkey step", got == 403, str(got))

from mastercode.runtime import root_turn  # noqa: E402

got = asyncio.run(root_turn.person_request(_Req("circles"), FakePool({"circles": "custom"})))
check("root thread: a custom 'circles' token is not the person's words", got is False, str(got))
got = asyncio.run(root_turn.person_request(_Req("circles"), FakePool({"circles": "standard"})))
check("root thread: the platform's Circles is", got is True, str(got))

from server.routes import brain as brain_routes  # noqa: E402

got = with_pool({"oracle": "custom"}, lambda: brain_routes._memory_audience(_Req("oracle")))
check("memory: a custom 'oracle' token is scoped like any app", got is not None, str(got))
got = with_pool({"oracle": "native"}, lambda: brain_routes._memory_audience(_Req("oracle")))
check("memory: the platform's oracle reads the whole corpus", got is None, str(got))

from server.routes import applications as app_routes  # noqa: E402


async def _drive_other():
    try:
        await app_routes.app_runtime("my-tracker", _Req("app-store"))
        return "passed"
    except HTTPException as e:
        return e.status_code


got = with_pool({"app-store": "custom"}, _drive_other)
check("runtime: a custom 'app-store' may not drive another app's backend", got == 403, str(got))
got = with_pool({"app-store": "standard"}, _drive_other)
check("runtime: the platform's App Store gets past the caller check "
      "(what follows needs a running supervisor)", got not in (403, "<none>"), str(got))



# ── 4. a failed read is "not first-party" ─────────────────────────────────────

class BrokenPool(FakePool):
    """Every read raises, as a pool does when the database is gone."""

    async def fetchrow(self, sql: str, *args):
        raise ConnectionError("the database is not answering")


from server.applications import registry  # noqa: E402

print("4. a failed read never makes a token the person")
got = asyncio.run(registry.installed_first_party(BrokenPool(), "circles"))
check("installed_first_party: a failed read is False", got is False, str(got))
got = asyncio.run(registry.token_app_in(BrokenPool(), _Tok("circles"), frozenset({"circles"})))
check("token_app_in: a failed read is False", got is False, str(got))
got = asyncio.run(registry.installed_first_party(None, "circles"))
check("installed_first_party: no pool is False", got is False, str(got))
_saved_get_pool = brain_service.get_pool
brain_service.get_pool = lambda: BrokenPool()
try:
    got = asyncio.run(tickets._route_actor(_Req("circles")))
finally:
    brain_service.get_pool = _saved_get_pool
check("tickets: a 'circles' token is not the person when the read fails",
      got == "app:circles", got)


# ── 5. a restore holding a Host-built app under a reserved id ─────────────────
#
# A backup from before this rule may hold a Host-built app under an id the
# platform now owns. The restore installs it again through the real ship path
# (host_restore._reinstall_apps -> ship_project_service -> _pack_and_sign_
# project); that app must come back marked "needs reinstall" with the reason,
# and the restore carry on to the next app.

class ProjectPool(FakePool):
    """FakePool plus the one project the ship reads."""

    def __init__(self, rows: dict[str, str]) -> None:
        super().__init__(rows)
        base = self.conn.fetchrow

        async def fetchrow(sql: str, *args):
            if "FROM projects" in sql:
                return {"id": args[0], "entity_id": 1, "name": "tracker", "status": "complete"}
            return await base(sql, *args)
        self.conn.fetchrow = fetchrow

    async def fetchval(self, sql: str, *args):
        return 0 if "COUNT" in sql else None


import tempfile  # noqa: E402

from server import host_restore  # noqa: E402

print("5. a restore skips a Host-built app under a reserved id, with the reason")
with tempfile.TemporaryDirectory() as _tmp:
    _proj = Path(_tmp)
    (_proj / "app.yaml").write_text(
        "id: telegram\nname: My Telegram\nentrypoint: index.html\n"
        'version: "1.0.0"\nprovenance: custom\n', encoding="utf-8")
    (_proj / "index.html").write_text("<p>hi</p>\n", encoding="utf-8")

    async def _module_dir_for(pool, project_id, module, allowed, action):
        return _proj

    async def _project_for_app(pool, app_id):
        return {"id": 7, "name": "tracker", "module": None}

    saved = (app_routes._module_dir_for, host_restore._project_for_app,
             host_restore._write_plan, installer.LEGACY_FACTORY_BUNDLE_DIR,
             installer._FIRST_PARTY_IMAGE_IDS, installer._IMAGE_BAKED_IDS)
    app_routes._module_dir_for = _module_dir_for
    host_restore._project_for_app = _project_for_app
    host_restore._write_plan = lambda plan: None
    installer.LEGACY_FACTORY_BUNDLE_DIR = _ROOT / "factory-bundles"
    installer._FIRST_PARTY_IMAGE_IDS = None
    # The image's baked set is native-bundles (an app restored from there
    # never ships from a project); the store-lane telegram is not in it.
    installer._IMAGE_BAKED_IDS = frozenset()
    plan = {"apps_reinstall": [
        {"app_id": "telegram", "state": host_restore.APPS_PENDING, "built_here": True}]}
    try:
        asyncio.run(host_restore._reinstall_apps(ProjectPool({}), plan))
        outcome = "returned"
    except Exception as e:  # noqa: BLE001
        outcome = f"raised {type(e).__name__}: {e}"
    finally:
        (app_routes._module_dir_for, host_restore._project_for_app,
         host_restore._write_plan, installer.LEGACY_FACTORY_BUNDLE_DIR,
         installer._FIRST_PARTY_IMAGE_IDS, installer._IMAGE_BAKED_IDS) = saved
    a = plan["apps_reinstall"][0]
    check("the restore carries on past the app", outcome == "returned", outcome)
    check("the app is marked to reinstall", a.get("state") == host_restore.APPS_NEEDS_REINSTALL,
          str(a))
    check("its reason is the reserved id, in words the owner can act on",
          refused(str(a.get("error") or "")) and "id of its own" in str(a.get("error")), str(a))

print("RESULT: ALL PASS" if FAILED == 0 else f"RESULT: {FAILED} FAILED")
sys.exit(1 if FAILED else 0)
