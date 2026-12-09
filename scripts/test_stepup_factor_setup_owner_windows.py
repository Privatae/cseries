#!/usr/bin/env python3
"""Only the owner's own windows set up the second factor
(server/routes/network.py, POST /api/network/nac/stepup/enroll and /confirm).

Enroll answers with the factor's secret, whether or not a factor is already
set up, and confirm arms it. Both used to ask for a scope and nothing else,
and an app the Host builds (provenance custom) may declare any scope. So a
Host-built page holding write:network could read the secret at any time and
then answer every code check itself, and with resolve:decision it could arm a
factor whose secret it holds while the person has none yet.

Now both routes also need the caller to be one of the owner's code-asking
windows as the platform signed them (nac_stepup.is_owner_window: the app id
is one of OWNER_UI_APP_IDS and its installed provenance is native or
standard). This script drives the real routes through FastAPI with a stand-in
database and checks:

  - a Host-built app with the scopes is refused (403) on both, and gets no
    secret and arms nothing;
  - a Host-built app that took an owner window's id ("network") is refused;
  - a community app is refused;
  - Network and Keys, as the platform signed them, still enroll and confirm;
  - no token is still a 401, and a token without the scope still a 403.

The first three fail on the code before the fix.

    python3 scripts/test_stepup_factor_setup_owner_windows.py
"""
import os
import sys
import warnings

warnings.filterwarnings("ignore")

ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "brain"))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from server import brain_service  # noqa: E402
from server.applications import tokens  # noqa: E402
from server.network import bastion_enroll  # noqa: E402
from server.network import nac_stepup as S  # noqa: E402
from server.routes import network  # noqa: E402

FAILED = []


def check(label, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  [{detail}]"))
    if not cond:
        FAILED.append(label)


# installed_applications: app id -> provenance, as the installer records it.
INSTALLED = {}


class Conn:
    def __init__(self, store):
        self.s = store

    async def execute(self, sql, *a):
        if sql.startswith("INSERT INTO kernel_secrets") and a[0] not in self.s:
            self.s[a[0]] = a[1]
        return "OK"                 # the schema block

    async def fetchrow(self, sql, *a):
        if "FROM kernel_secrets" in sql:
            v = self.s.get(a[0])
            if "SELECT 1" in sql:
                return None if v is None else {"?column?": 1}
            return None if v is None else {"secret": v}
        if "FROM installed_applications" in sql:
            p = INSTALLED.get(a[0])
            return None if p is None else {"provenance": p}
        raise AssertionError(sql)


class Pool:
    def __init__(self):
        self.s = {}

    def acquire(self):
        conn = Conn(self.s)

        class A:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *a):
                return False
        return A()


POOL = Pool()
brain_service.get_pool = lambda: POOL


async def _handle(_eid):
    return "test-host"
bastion_enroll.resolve_self_handle = _handle

app = FastAPI()


@app.middleware("http")
async def _token(request: Request, call_next):
    """Stands in for ApplicationTokenMiddleware: the app id and scopes the
    test names become the request's verified app token."""
    app_id = request.headers.get("x-test-app")
    if app_id:
        perms = [p for p in (request.headers.get("x-test-perms") or "").split(",") if p]
        request.state.app_token = tokens.AppToken(app_id=app_id, permissions=perms,
                                                  window_id="w", iat=0)
    return await call_next(request)


app.include_router(network.router)
client = TestClient(app)
BOTH = "write:network,resolve:decision"


def call(path, app_id=None, perms=BOTH, body=None):
    h = {"x-test-app": app_id, "x-test-perms": perms} if app_id else {}
    return client.post("/api/network/nac/stepup/" + path, json=body or {}, headers=h)


def reset():
    POOL.s.clear()
    INSTALLED.clear()
    INSTALLED.update({"network": "standard", "keys": "standard", "settings": "native",
                      "my-tracker": "custom", "store-notes": "community"})


def enrolled():
    return S._TOTP_ENROLLED_ID in POOL.s


def a_right_code():
    """A right code for the factor's secret, made on the server's side, as
    an authenticator would make it."""
    import asyncio
    return S.current_code(asyncio.run(S.ensure_stepup_secret(POOL)))


print("a Host-built app cannot read or arm the second factor")
reset()
r = call("enroll", "my-tracker")
check("enroll from a Host-built app is refused (403)", r.status_code == 403, r.status_code)
check("...and its answer carries no secret", "secret" not in r.text, r.text[:120])
r = call("confirm", "my-tracker", body={"code": a_right_code()})
check("confirm from a Host-built app is refused (403), even with a right code",
      r.status_code == 403, r.status_code)
check("...and no factor is armed", not enrolled())

print("a Host-built app that took an owner window's id is refused")
reset()
INSTALLED["network"] = "custom"
r = call("enroll", "network")
check("enroll as a Host-built 'network' is refused (403)", r.status_code == 403, r.status_code)
r = call("confirm", "network", body={"code": a_right_code()})
check("confirm as a Host-built 'network' is refused (403)", r.status_code == 403, r.status_code)
check("...and no factor is armed", not enrolled())

print("a community app is refused")
reset()
r = call("enroll", "store-notes")
check("enroll from a community app is refused (403)", r.status_code == 403, r.status_code)

print("the owner's own windows still set up the factor")
for owner_app in ("network", "keys"):
    reset()
    r = call("enroll", owner_app)
    body = r.json() if r.status_code == 200 else {}
    check(f"{owner_app}: enroll answers 200 with the secret and its QR link",
          r.status_code == 200 and body.get("secret") and
          str(body.get("otpauth_uri", "")).startswith("otpauth://"), (r.status_code, r.text[:120]))
    check(f"{owner_app}: not enrolled before confirm", body.get("enrolled") is False, body)
    r = call("confirm", owner_app, body={"code": S.current_code(body.get("secret", "A" * 32))})
    check(f"{owner_app}: confirm with a right code arms the factor",
          r.status_code == 200 and enrolled(), (r.status_code, r.text[:120]))
reset()
r = call("confirm", "network", body={"code": "000000"})
check("network: a wrong code is still refused (401)", r.status_code == 401 and not enrolled(),
      r.status_code)

print("the scope checks still run first")
reset()
r = call("enroll")
check("no token: 401", r.status_code == 401, r.status_code)
r = call("enroll", "network", perms="read:topology")
check("an owner window without write:network: 403", r.status_code == 403, r.status_code)
r = call("confirm", "network", perms="write:network", body={"code": a_right_code()})
check("an owner window without resolve:decision cannot confirm: 403",
      r.status_code == 403 and not enrolled(), r.status_code)

if FAILED:
    print(f"\n{len(FAILED)} FAILED")
    sys.exit(1)
print("\nall passed")
