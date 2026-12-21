#!/usr/bin/env python3
"""Pairing a bastion on a Host whose server keeps the pairing port shut:
the owner's passkey check reaches the setup request the way a browser
carries it.

The route's other test (test_remote_pairing_unit.py) fakes live_session to
return the very token that stepped up. Here nothing about the session is
faked: real owner_login sessions in a store standing in for owner_sessions,
the session cookie in the request's own Cookie header, the real
live_session, session_email and fresh_step_up. Only the database rows, the
pairing helper (a unix socket) and minting are stand-ins.

  1. Desktop: a session on the desktop's name, a passkey check noted on it
     (what owner_passkeys.step_up records), then POST /bastions/setup on the
     desktop carrying that cookie: the window opens. Without the check: 403,
     and the refusal carries the header the Network card reads
     (routes/network.py PAIRING_CHECK_HEADER) with "passkey".
  2. App origin: a session joined from the desktop session (an app window on
     apps-<key>-<handle>), the check noted on the DESKTOP session, the setup
     request on the app origin carrying the child cookie: the window opens
     (fresh_step_up reads the joined desktop session).
  3. A sign-in on a cloud machine's unlock page (a BOX check) does not open
     the port: it may have been the recovery key, a typed secret.
  4. A Host with no passkey of its own: 403 with "add-passkey" and words
     saying the unlock page's passkey is the machine's, not the Host's. A
     Host whose passkeys were all made on its remote address: 403 with no
     check named (a check here cannot use them, and adding one asks a check
     first), in words saying so; the /passkey page offers the same: no
     Confirm there, the recovery-code way and Add for this address.
  5. No session: 403, and no header (there is nothing to check on a card).

Run:  python3 scripts/test_pairing_passkey_chain_unit.py   (from the repo root)
"""

import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, timezone

os.environ["CSERIES_URL"] = "https://home.box.example"
os.environ.pop("CSERIES_TRUSTED_PROXIES", None)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from server import owner_login as L  # noqa: E402
from server import owner_passkeys as P  # noqa: E402
from server.applications import app_origin as AO  # noqa: E402
from server.network import local_bastion as LB  # noqa: E402

HOST = "home.box.example"
APP = AO.app_host("network", HOST)
PROXY = "10.88.0.1"
PUBLIC = "40.160.88.174"
HEADER = "x-cseries-step-up"


def _invented_ca() -> str:
    """A CA certificate made here (the pairing code takes its fingerprint over real DER)."""
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Host CA invented")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(key, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode()


FAKE_CA = _invented_ca()

failed = 0


def check(cond, what, detail=""):
    global failed
    if cond:
        print(f"OK    {what}")
    else:
        failed = 1
        print(f"FAIL  {what} {detail}")


class Env:
    """Set environment variables for one block, then put them back."""

    def __init__(self, **values):
        self.values = values
        self.saved = {}

    def __enter__(self):
        for k, v in self.values.items():
            self.saved[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class Helper:
    """A stand-in for the server's pairing helper on a unix socket."""

    def __init__(self, path):
        self.path = path
        self.lines = []
        self.server = None

    async def _serve(self, reader, writer):
        self.lines.append(await reader.readline())
        writer.write((json.dumps({"ok": True, "expires_in": 900}) + "\n").encode())
        await writer.drain()
        writer.close()

    async def start(self):
        self.server = await asyncio.start_unix_server(self._serve, path=self.path)

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()


class Store:
    """owner_sessions and the owner's passkey count, as the queries read them."""

    def __init__(self):
        self.owner = {"email": "owner@example.com", "cookie_suffix": "0a1b2c3d"}
        self.sessions = {}
        self.passkeys = 1      # on any address
        self.here = 1          # on the desktop's own (rp_id filtered)

    async def fetchrow(self, sql, *a):
        if "FROM owner_sessions s" in sql:
            return self.sessions.get(a[0])
        if "FROM owner_account" in sql:
            return self.owner
        raise AssertionError(f"unexpected fetchrow: {sql}")

    async def fetchval(self, sql, *a):
        if sql.startswith("SELECT count(*) FROM owner_passkeys"):
            return self.here if "rp_id" in sql else self.passkeys
        if sql.startswith("SELECT count(*) FROM owner_recovery_codes"):
            return 9
        raise AssertionError(f"unexpected fetchval: {sql}")

    async def fetch(self, sql, *a):
        if "FROM owner_passkeys" in sql:
            return []
        raise AssertionError(f"unexpected fetch: {sql}")

    async def execute(self, sql, *a):
        if sql.startswith("UPDATE owner_sessions") or sql.startswith("DELETE FROM owner_sessions"):
            return "UPDATE 1"
        raise AssertionError(f"unexpected execute: {sql}")


DB = Store()


def desktop_session() -> str:
    token = "desk-" + os.urandom(8).hex()
    now = datetime.now(timezone.utc)
    DB.sessions[L._token_hash(token)] = {"last_seen_at": now, "expires_at": now + L.SESSION_MAX,
                                         "origin": HOST, "parent": None, "parent_seen": None,
                                         "parent_expires": None}
    return token


def app_session(parent: str) -> str:
    """An app origin's session joined from the desktop session `parent`, as
    owner_login.finish_join writes it."""
    token = "app-" + os.urandom(8).hex()
    now = datetime.now(timezone.utc)
    DB.sessions[L._token_hash(token)] = {"last_seen_at": now, "expires_at": now + L.SESSION_MAX,
                                         "origin": APP, "parent": L._token_hash(parent),
                                         "parent_seen": now, "parent_expires": now + L.SESSION_MAX}
    return token


def request(host, token):
    """POST /api/network/bastions/setup as the browser sends it: the session
    cookie in the Cookie header, through the trusted proxy."""
    from starlette.requests import Request
    sent = [False]

    async def receive():
        if not sent[0]:
            sent[0] = True
            return {"type": "http.request", "body": b"{}", "more_body": False}
        return {"type": "http.disconnect"}
    hdrs = [(b"content-type", b"application/json"), (b"host", host.encode()),
            (b"x-forwarded-for", PUBLIC.encode())]
    if token:
        hdrs.append((b"cookie", f"other=1; {L.cookie_name(host)}={token}".encode()))
    return Request({"type": "http", "method": "POST", "path": "/api/network/bastions/setup",
                    "headers": hdrs, "client": (PROXY, 40000), "server": ("10.88.0.5", 8800),
                    "scheme": "http", "query_string": b"", "root_path": ""}, receive)


async def passkey_page(token):
    """GET /passkey on the desktop, signed in: the page's HTML."""
    from starlette.requests import Request
    from server.routes import owner as OR

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    hdrs = [(b"host", HOST.encode()), (b"accept", b"text/html"),
            (b"cookie", f"{L.cookie_name(HOST)}={token}".encode())]
    resp = await OR.passkey_page(Request({"type": "http", "method": "GET", "path": "/passkey",
                                          "headers": hdrs, "client": (PROXY, 40000),
                                          "server": ("10.88.0.5", 8800), "scheme": "http",
                                          "query_string": b"", "root_path": ""}, receive))
    return resp.body.decode()


async def setup(NR, host, token):
    """(status, header, detail, answer): what setup_bastion answered."""
    from fastapi import HTTPException
    try:
        ans = await NR.setup_bastion(request(host, token))
        return 200, None, None, ans
    except HTTPException as e:
        hdr = {k.lower(): v for k, v in (e.headers or {}).items()}.get(HEADER)
        return e.status_code, hdr, str(e.detail), None


def fresh():
    L._pool = lambda: DB
    L._owner_email, L._cookie_suffix, L._setup_code = DB.owner["email"], DB.owner["cookie_suffix"], None
    L._cache.clear()
    P._step_ups.clear()
    DB.passkeys = DB.here = 1


async def main():
    from server import brain_service
    from server.network import bastion_enroll, host_ca
    from server.routes import network as NR

    minted = []

    async def fake_handle(eid):
        return "home"

    async def fake_mint(pool, *, entity_id, handle, name):
        minted.append(name)
        return {"token": "skb_inventedtoken", "expires_in_s": 900, "name": name or "bastion",
                "run": {"install": "the install line", "pair": "privatae-bastion pair skb_inventedtoken"}}

    async def fake_ensure(pool):
        return None

    async def fake_ca(pool):
        return FAKE_CA

    brain_service.get_pool = lambda: object()
    bastion_enroll.mint_pairing_token = fake_mint
    bastion_enroll.resolve_self_handle = fake_handle
    host_ca.ensure, host_ca.ca_cert_pem = fake_ensure, fake_ca
    LB.standalone = lambda: True

    with tempfile.TemporaryDirectory() as d:
        h = Helper(os.path.join(d, "door.sock"))
        await h.start()
        try:
            with Env(CSERIES_LANE_HOST=HOST, CSERIES_DOOR_HELPER=h.path, CSERIES_TRUSTED_PROXIES=PROXY,
                     CSERIES_ENROLL_PORT=None, CSERIES_LANE_PORT=None):
                # 1. The desktop.
                fresh()
                desk = desktop_session()
                st, hdr, detail, _ = await setup(NR, HOST, desk)
                check(st == 403 and hdr == "passkey" and not h.lines and not minted,
                      "desktop, no check yet: 403 naming the passkey check, port shut, nothing minted",
                      (st, hdr, detail))
                check(detail and "Confirm with your passkey" in detail and "/passkey" in detail,
                      "the words say to confirm with the passkey here (and name /passkey)", detail)
                P._note_step_up(desk, P.PASSKEY)   # what owner_passkeys.step_up records
                st, hdr, detail, ans = await setup(NR, HOST, desk)
                check(st == 200 and ans and ans.get("pairing_window", {}).get("address") == PUBLIC
                      and len(h.lines) == 1,
                      "desktop: a passkey check on the same session opens the window", (st, detail))

                # 2. An app origin, joined from the desktop session.
                fresh()
                h.lines.clear()
                minted.clear()
                desk = desktop_session()
                child = app_session(desk)
                P._note_step_up(desk, P.PASSKEY)
                st, hdr, detail, ans = await setup(NR, APP, child)
                check(st == 200 and ans and len(h.lines) == 1,
                      "app origin: the check on the desktop session counts for the session joined from it",
                      (st, hdr, detail))
                fresh()
                h.lines.clear()
                desk, other = desktop_session(), desktop_session()
                child = app_session(desk)
                P._note_step_up(other, P.PASSKEY)
                st, hdr, detail, _ = await setup(NR, APP, child)
                check(st == 403 and hdr == "passkey" and not h.lines,
                      "app origin: a check on ANOTHER desktop session does not count", (st, detail))

                # 3. The unlock page's sign-in is not a passkey check.
                fresh()
                h.lines.clear()
                desk = desktop_session()
                P.note_box_sign_in(desk)
                st, hdr, detail, _ = await setup(NR, HOST, desk)
                check(st == 403 and hdr == "passkey" and not h.lines,
                      "a fresh sign-in on the machine's unlock page does not open the port", (st, detail))

                # 4. No passkey of the Host's own.
                fresh()
                DB.passkeys = DB.here = 0
                desk = desktop_session()
                P.note_box_sign_in(desk)
                st, hdr, detail, _ = await setup(NR, HOST, desk)
                check(st == 403 and hdr == "add-passkey" and not h.lines,
                      "no Host passkey: 403 asking to add one", (st, hdr))
                check(detail and "has none yet" in detail and "belongs to the machine" in detail,
                      "the words say the unlock page's passkey is the machine's, not this Host's", detail)
                # The first passkey ends every other session (owner_passkeys.register,
                # end_other_sessions), as /passkey says before it is added: the card
                # that adds it says so too, before the tap.
                check(detail and "every other browser signed in to this Host is signed out" in detail,
                      "the words say adding the first passkey signs out every other browser", detail)

                # 4b. Passkeys only on the remote address: a check here cannot
                #     use them, and adding one here asks a check first, so the
                #     card is offered neither; the words say what works.
                fresh()
                h.lines.clear()
                DB.passkeys, DB.here = 1, 0
                desk = desktop_session()
                st, hdr, detail, _ = await setup(NR, HOST, desk)
                check(st == 403 and hdr is None and not h.lines,
                      "passkeys only on the remote address: 403 naming no check the card would fail at",
                      (st, hdr))
                check(detail and "remote address" in detail and "recovery codes" in detail,
                      "the words say they work only there, and to sign in with a recovery code", detail)

                # 4c. The /passkey page offers only what this address takes:
                #     Confirm when it has a passkey, Add when the Host has none,
                #     and with passkeys only on the remote address no Confirm,
                #     the recovery-code way in words, and Add for this address.
                fresh()
                desk = desktop_session()
                page = await passkey_page(desk)
                check('id="confirm"' in page, "/passkey with a passkey on this address: Confirm is offered")
                DB.passkeys, DB.here = 0, 0
                page = await passkey_page(desk)
                check('id="confirm"' not in page and 'id="add"' in page,
                      "/passkey with no passkey anywhere: Add, no Confirm")
                DB.passkeys, DB.here = 2, 0
                page = await passkey_page(desk)
                check('id="confirm"' not in page and 'id="add"' in page and "remote address" in page
                      and "recovery codes" in page,
                      "/passkey with passkeys only on the remote address: no Confirm, the recovery-code way, Add",
                      page[:400])

                # 5. No session.
                fresh()
                st, hdr, detail, _ = await setup(NR, HOST, None)
                check(st == 403 and hdr is None and not h.lines,
                      "no session: 403 and no check to run on a card", (st, hdr))
                check(detail and "signed in" in detail and "five minutes" not in detail,
                      "no session: its own words, not the five-minute check's", detail)
        finally:
            await h.stop()


asyncio.run(main())
sys.exit(failed)
