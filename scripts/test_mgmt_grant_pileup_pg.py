#!/usr/bin/env python3
"""Gate: machine permissions do not pile up, against the KERNEL's schema.

scripts/test_mgmt_grant_pileup.py holds the rules on stub pools; this runs the
real functions (nac_propose.propose_mgmt_grant, nac_commit.mgmt_grants_list,
nac_commit.approve_mgmt_grant, nac_mgmt.load_mgmt_grants) on a fresh clone of
the kernel schema, so every statement they send is one Postgres accepts:

  F. a second ask on a machine that holds a grant and a waiting draft is ONE
     draft holding all of it; the waiting draft is withdrawn (revoked_at set)
  D. an approved "do NOT" on the machine is refused, never folded away; no row
  L. the list carries each permission's number and plain label, names what a
     draft replaces, and shows an expired grant as expired (the app files it
     under Ended)
  A. approving the folded draft revokes the approved grant it holds in full,
     leaves the one it does not, and the gate (signed terms, real signature
     check) still forbids the "do NOT" and allows the new op
  X. a draft older than a day reads lapsed; approve answers 410 and writes
     nothing; a new ask on that machine does not fold it in

The machine roster (nac_propose._machines) and the person's step-up code are
stood in; the signature is a real Ed25519 one with a key made for this run.
Fresh clone on TEST_PG_DSN / PEER_TEST_DSN / TEST_DSN, else a throwaway
cseries-postgres through docker. Exit 0 ok, 1 failed, 2 no database.
"""
import asyncio
import base64
import contextlib
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(os.environ.get("APP_ROOT") or pathlib.Path(__file__).resolve().parents[1])
sys.path.insert(0, str(ROOT / "brain"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import asyncpg  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from kernel_schema import kernel_schema_db, throwaway_server  # noqa: E402
from server.network import nac_commit, nac_dcn, nac_mgmt, nac_propose, nac_stepup  # noqa: E402

SERVER = os.environ.get("TEST_PG_DSN") or os.environ.get("PEER_TEST_DSN") or os.environ.get("TEST_DSN")
if not SERVER and subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
    print("SKIP-LOUD: no test server (TEST_PG_DSN/PEER_TEST_DSN/TEST_DSN) and docker unavailable — "
          "this gate needs a real database to run the grants' SQL.")
    sys.exit(2)

FAILED = 0
EID = 1
KEY = Ed25519PrivateKey.generate()


def check(label, cond, detail=""):
    global FAILED
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  <- {detail}"))
    if not cond:
        FAILED += 1


async def _machines(pool):
    ops = set(nac_dcn.KNOWN_BOX_OPS)
    return {h: {"ops": ops, "write_gate": True, "can_approve": True, "console_factor": True}
            for h in ("build-server", "home-laptop")}


async def _sign(pool, eid, terms):
    return "test-key", base64.b64encode(KEY.sign(nac_stepup._canonical(terms))).decode()


async def _verify(pool, code):
    return code == "123456"


nac_propose._machines = _machines
nac_stepup.sign_policy_terms = _sign
nac_stepup.verify_stepup = _verify


async def seed_approved(pool, server, ops, deny, expires):
    terms = {"entity": EID, "server": server, "ops": ops, "deny": deny, "intent": None,
             "expires": expires.replace(microsecond=0).isoformat()}
    _, sig = await _sign(pool, EID, terms)
    return await pool.fetchval(
        "INSERT INTO nac_mgmt_grants (server, ops, deny, proposed_by, approved_at, approved_by, "
        "signing_key_id, signed_terms, signature, expires_at) "
        "VALUES ($1,$2::jsonb,$3::jsonb,'host',now(),'you','test-key',$4::jsonb,$5,$6) RETURNING id",
        server, json.dumps(ops), json.dumps(deny), json.dumps(terms), sig, expires)


async def row(pool, gid):
    return await pool.fetchrow("SELECT * FROM nac_mgmt_grants WHERE id=$1", gid)


async def propose(pool, **kw):
    try:
        return await nac_propose.propose_mgmt_grant(pool, **kw), None
    except ValueError as e:
        return None, str(e)


async def main(dsn):
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    now = dt.datetime.now(dt.timezone.utc)
    try:
        held = await seed_approved(pool, "build-server", ["uptime"], ["contain"], now + dt.timedelta(days=20))
        other = await seed_approved(pool, "build-server", ["model:list"], [], now + dt.timedelta(days=20))
        ended = await seed_approved(pool, "build-server", ["observe:host"], [], now - dt.timedelta(days=2))
        # `other` is in force and holds model:list; the folded draft holds it too, so it is
        # contained. Revoke it first: this case wants one grant the draft does NOT contain,
        # and the expired one is that (it is never folded in).
        await pool.execute("UPDATE nac_mgmt_grants SET revoked_at=now() WHERE id=$1", other)

        first, err = await propose(pool, server="build-server", ops=["observe:disk"])
        check("F a first ask on a machine is drafted", first is not None, err)
        second, err = await propose(pool, server="build-server", ops=["observe:net"],
                                    want="watch the network too")
        check("F a second ask is one draft holding what the machine has and both asks",
              second and set(second["ops"]) == {"uptime", "observe:disk", "observe:net"}
              and second["deny"] == ["contain"], err or (second and (second["ops"], second["deny"])))
        r1 = await row(pool, first["grant_id"]) if first else None
        check("F ...the first draft is withdrawn", r1 is not None and r1["revoked_at"] is not None, r1)
        n = await pool.fetchval("SELECT count(*) FROM nac_mgmt_grants WHERE server='build-server' "
                                "AND approved_at IS NULL AND revoked_at IS NULL")
        check("F ...and one draft waits for the machine", n == 1, n)

        before = await pool.fetchval("SELECT count(*) FROM nac_mgmt_grants")
        denied, err = await propose(pool, server="build-server", ops=["contain"])
        after = await pool.fetchval("SELECT count(*) FROM nac_mgmt_grants")
        check("D an approved do-NOT on the machine is refused, not folded away",
              denied is None and err and f"#{held}" in err and before == after, (denied, err, before, after))

        listed = {g["id"]: g for g in (await nac_commit.mgmt_grants_list(pool, EID))["grants"]}
        d = listed.get(second["grant_id"]) if second else None
        check("L each permission carries its number", all(g.get("number") == i for i, g in listed.items()),
              [(i, g.get("number")) for i, g in listed.items()])
        check("L the draft's label is the machine and what it allows",
              d and d.get("label", "").startswith("build-server: watch its health")
              and d["label"].endswith("never contain"), d and d.get("label"))
        check("L the draft names the grant approving it replaces", d and d.get("replaces") == [held],
              d and d.get("replaces"))
        check("L the draft waits, and says when it lapses",
              d and d["status"] == "draft" and d.get("lapses_at"), d)
        check("L an expired grant is listed expired (the app files it under Ended)",
              listed.get(ended, {}).get("expired") is True, listed.get(ended))

        res = await nac_commit.approve_mgmt_grant(pool, EID, second["grant_id"], stepup_code="123456",
                                                  via="ui", approved_by="you")
        check("A approving the folded draft reports the grant it replaces",
              res.get("replaced") == [held], res)
        rh, re_ = await row(pool, held), await row(pool, ended)
        check("A ...the contained grant is revoked", rh["revoked_at"] is not None, rh)
        check("A ...the expired one it does not hold is left alone", re_["revoked_at"] is None, re_)
        grants = await nac_mgmt.load_mgmt_grants(pool, KEY.public_key())
        check("A the gate still forbids the do-NOT and allows the new op",
              nac_mgmt.mgmt_decision(grants, EID, "build-server", "contain") is False
              and nac_mgmt.mgmt_decision(grants, EID, "build-server", "observe:net") is True
              and nac_mgmt.mgmt_decision(grants, EID, "build-server", "uptime") is True, grants)
        check("A one permission is in force on the machine",
              len([g for g in grants if g["server"] == "build-server"]) == 1, grants)

        lone, err = await propose(pool, server="home-laptop", ops=["observe:disk"])
        await pool.execute("UPDATE nac_mgmt_grants SET created_at = now() - interval '25 hours' "
                           "WHERE id=$1", lone["grant_id"])
        listed = {g["id"]: g for g in (await nac_commit.mgmt_grants_list(pool, EID))["grants"]}
        check("X a draft older than a day reads lapsed",
              listed[lone["grant_id"]]["status"] == "lapsed", listed[lone["grant_id"]]["status"])
        snap = dict(await row(pool, lone["grant_id"]))
        try:
            await nac_commit.approve_mgmt_grant(pool, EID, lone["grant_id"], stepup_code="123456", via="ui")
            check("X approve refuses a lapsed draft", False, "it approved")
        except nac_commit.CommitError as e:
            check("X approve refuses a lapsed draft with 410", e.status == 410, (e.status, e.detail))
        check("X ...and writes nothing", dict(await row(pool, lone["grant_id"])) == snap)
        fresh, err = await propose(pool, server="home-laptop", ops=["observe:net"])
        check("X a new ask on that machine does not fold the lapsed draft in",
              fresh and fresh["ops"] == ["observe:net"]
              and (await row(pool, lone["grant_id"]))["revoked_at"] is None, err or fresh)
    finally:
        await pool.close()
    return 1 if FAILED else 0


with (contextlib.nullcontext(SERVER) if SERVER else throwaway_server()) as _srv, kernel_schema_db(_srv) as _db:
    rc = asyncio.run(main(_db))
print("test_mgmt_grant_pileup_pg: " + ("FAILED" if rc else "ok"))
sys.exit(rc)
