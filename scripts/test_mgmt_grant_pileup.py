#!/usr/bin/env python3
# Covers: server/network/nac_propose.py, nac_commit.py, grant_vocab.py — management grants per machine
"""
Machine permissions do not pile up, and each one can be told apart.

A person trying to remove one permission found many of them, unnumbered, most
of them narrow ones the Host had drafted one per question, some long expired,
and several drafts they had never seen. This holds the four fixes:

  1. each permission carries a short number (its id) and a plain label that
     leads its card: the machine and what it allows, in words
     (grant_vocab.allows_words), with the exact tokens kept beside it
  2. the Host extends a machine's permission instead of drafting another:
     a new ask folds in every grant in force and every waiting draft for that
     machine into ONE draft; the waiting drafts are withdrawn in the same
     transaction; approving it retires the grants it holds in full
     (nac_commit.grant_subsumes, on their SIGNED terms); an ask the machine
     already holds drafts nothing; an approved "do NOT" is never folded away
  3. an unanswered draft lapses after MGMT_DRAFT_TTL_S: it is listed as
     lapsed (not waiting), it is not folded, and approve refuses it
  4. (the app's side, the Ended section, is scripts/test_network_grant_cards.js)

Container-free: APP_ROOT=<repo> python3 scripts/<this>. Stub pools, no DB.
Exit 0 = all pass; exit 1 + [grant-pileup] FAIL lines otherwise.
"""

import asyncio
import datetime as dt
import json
import os
import sys

ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "brain"))

from server.network import grant_vocab, nac_commit, nac_dcn, nac_propose, nac_stepup  # noqa: E402

fail = 0
# Read through getattr so a tree without them reports each check FAIL instead of stopping.
allows_words = getattr(grant_vocab, "allows_words", lambda *a, **k: None)
grant_subsumes = getattr(nac_commit, "grant_subsumes", lambda *a, **k: None)
DRAFT_TTL_S = getattr(nac_commit, "MGMT_DRAFT_TTL_S", 0)
LAPSED_SQL = getattr(nac_commit, "_DRAFT_LAPSED_SQL", "")


def check(name, cond, detail=""):
    global fail
    print(("OK   " if cond else "FAIL ") + "[grant-pileup] " + name
          + ("" if cond else f"  — {detail}"))
    if not cond:
        fail = 1


def run(coro):
    return asyncio.run(coro)


NOW = dt.datetime.now(dt.timezone.utc)
LATER = (NOW + dt.timedelta(days=20)).replace(microsecond=0).isoformat()
EARLIER = (NOW - dt.timedelta(days=2)).replace(microsecond=0).isoformat()
ALL = sorted(nac_dcn.KNOWN_BOX_OPS)


def approved(gid, server, ops, deny=(), expires=LATER, col_expired=False):
    return {"id": gid, "server": server, "ops": json.dumps(list(ops)), "deny": json.dumps(list(deny)),
            "intent": None, "note": None, "proposed_by": "host", "approved_at": NOW,
            "approved_by": "you", "stepup_at": NOW, "expires_at": None,
            "created_at": NOW - dt.timedelta(days=3),
            "signed_terms": json.dumps({"server": server, "ops": list(ops), "deny": list(deny),
                                        "expires": expires}),
            "col_expired": col_expired, "lapsed": False}


def draft_row(gid, server, ops, deny=(), lapsed=False, want=""):
    return {"id": gid, "server": server, "ops": json.dumps(list(ops)), "deny": json.dumps(list(deny)),
            "intent": json.dumps({"want": want, "do_not_want": ""}) if want else None,
            "note": None, "proposed_by": "host", "approved_at": None, "approved_by": None,
            "stepup_at": None, "expires_at": None,
            "created_at": NOW - dt.timedelta(hours=30 if lapsed else 1),
            "signed_terms": None, "col_expired": False, "lapsed": lapsed}


class Conn:
    def __init__(self, pool):
        self.pool = pool

    async def fetchval(self, sql, *a):
        return await self.pool.fetchval(sql, *a)

    async def fetchrow(self, sql, *a):
        self.pool.sql.append(sql)
        return self.pool.one

    async def fetch(self, sql, *a):
        return await self.pool.fetch(sql, *a)

    async def execute(self, sql, *a):
        self.pool.writes.append((sql, a))
        if self.pool.in_tx:
            self.pool.tx_writes.append(sql)
        return "UPDATE 1"

    def transaction(self):
        pool = self.pool

        class _T:
            async def __aenter__(self):
                pool.in_tx += 1

            async def __aexit__(self, *e):
                pool.in_tx -= 1
                return False
        return _T()


class Pool:
    """A machine roster for propose, the grants table for everything else."""

    def __init__(self, rows=(), one=None):
        self.rows, self.one = list(rows), one
        self.inserts, self.writes, self.sql, self.in_tx = [], [], [], 0
        self.tx_inserts, self.tx_writes = [], []

    async def fetch(self, sql, *a):
        self.sql.append(sql)
        if "network_bastion_heartbeat" in sql:
            j = json.dumps
            return [{"hostname": h, "ops": j(ALL), "write_gate": j(True), "second_factor": j(True),
                     "stepup": j(True)} for h in ("build-server", "home-laptop")]
        if "FROM nac_mgmt_grants" not in sql:
            return []   # the approval's host event wakes nothing here
        if "server=$1" in sql:
            server = a[0]
            others = [r for r in self.rows if r["server"] == server]
            if "id<>$2" in sql:
                others = [r for r in others if r["id"] != a[1] and r["approved_at"] is not None]
            return others
        return self.rows

    async def fetchval(self, sql, *a):
        assert sql.startswith("INSERT INTO nac_mgmt_grants"), sql
        self.inserts.append(a)
        if self.in_tx:
            self.tx_inserts.append(a)
        return 100 + len(self.inserts)

    async def execute(self, sql, *a):
        self.writes.append((sql, a))
        return "UPDATE 1"

    def acquire(self):
        conn = Conn(self)

        class _C:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *e):
                return False
        return _C()


def propose(pool, **kw):
    try:
        return run(nac_propose.propose_mgmt_grant(pool, **kw)), None
    except ValueError as e:
        return None, str(e)


# ── 1. a number and a plain label ──────────────────────────────────────────
obs = grant_vocab.PURPOSES["observe"]["ops"]
check("a whole job is named in a few words",
      allows_words(obs) == "watch its health", allows_words(obs))
check("part of a job names the job and the ops it holds",
      allows_words(["observe:disk"]) == "watch its health (only observe:disk)",
      allows_words(["observe:disk"]))
w = allows_words(obs + grant_vocab.PURPOSES["models"]["ops"], ["contain"])
check("two jobs and a do-NOT read as one line",
      w == "watch its health, manage AI models; never contain", w)
w = allows_words(["harness:run", "mode:service", "image:example.org/srv:1"])
check("a server job is named once, the image as itself",
      w == "run a server for you, image:example.org/srv:1", w)
check("deny everything reads as never anything",
      allows_words([], ["*"]) == "never anything")
check("a long tail of ops is cut with a count",
      allows_words(["observe:disk", "observe:net", "observe:host", "observe:kernel"])
      == "watch its health (only observe:host, observe:disk, observe:net and 1 more)",
      allows_words(["observe:disk", "observe:net", "observe:host", "observe:kernel"]))


async def _enrolled(pool):
    return True
nac_stepup.is_enrolled = _enrolled

rows = [approved(3, "build-server", ["uptime"]),
        approved(4, "build-server", ["observe:disk"], deny=["contain"]),
        approved(5, "home-laptop", ["uptime"], expires=EARLIER),
        approved(6, "*", ["uptime"]),
        draft_row(7, "build-server", ["uptime", "observe:disk", "observe:net"], deny=["contain"]),
        draft_row(8, "build-server", ["observe:net"], lapsed=True),
        draft_row(9, "build-server", ["model:list"])]
listed = run(nac_commit.mgmt_grants_list(Pool(rows), 1))["grants"]
by = {g["id"]: g for g in listed}
check("every permission carries its number", all(g.get("number") == g["id"] for g in listed), listed)
check("the label leads with the machine and what it allows",
      by[3]["label"] == "build-server: watch its health (only uptime)"
      and by[4]["label"] == "build-server: watch its health (only observe:disk); never contain"
      and by[6]["label"].startswith("every machine: "), [by[i]["label"] for i in (3, 4, 6)])
check("a draft past its day is listed as lapsed, not waiting",
      by[8]["status"] == "lapsed" and by[7]["status"] == "draft" and by[9]["status"] == "draft",
      [by[i]["status"] for i in (7, 8, 9)])
check("a waiting draft says when it lapses",
      by[7].get("lapses_at", "").startswith(str((NOW - dt.timedelta(hours=1)
                                                 + dt.timedelta(seconds=DRAFT_TTL_S)).date())),
      by[7].get("lapses_at"))
check("a draft names the permissions approving it would replace",
      by[7]["replaces"] == [3, 4] and by[9]["replaces"] == [] and by[8]["replaces"] == [],
      [by[i].get("replaces") for i in (7, 8, 9)])
check("an expired grant is never one a draft replaces; nor one on every machine",
      5 not in by[7]["replaces"] and 6 not in by[7]["replaces"])
check("the list reads the lapse by the database clock", "lapsed" not in listed[0]
      and LAPSED_SQL.split(" AS ")[0].count("now()") == 1)

# ── 3. approve refuses a lapsed draft ──────────────────────────────────────
codes = []


async def _verify(pool, code):
    codes.append(code)
    return code == "123456"


async def _sign(pool, eid, terms):
    return "k1", "sig"
nac_stepup.verify_stepup = _verify
nac_stepup.sign_policy_terms = _sign

p = Pool(rows, one={"id": 8, "server": "build-server", "ops": json.dumps(["observe:net"]),
                    "deny": "[]", "intent": None, "approved_at": None, "lapsed": True})
try:
    run(nac_commit.approve_mgmt_grant(p, 1, 8, stepup_code="123456"))
    check("approve refuses a lapsed draft", False, "it approved")
except nac_commit.CommitError as e:
    check("approve refuses a lapsed draft", e.status == 410 and "lapsed" in e.detail, (e.status, e.detail))
check("... and writes nothing", p.writes == [], p.writes)
check("... and the read asks the database whether it lapsed", any("AS lapsed" in s for s in p.sql), p.sql)

# ── 2b. approving a folded draft retires what it holds in full ─────────────
p = Pool(rows, one={"id": 7, "server": "build-server",
                    "ops": json.dumps(["uptime", "observe:disk", "observe:net"]),
                    "deny": json.dumps(["contain"]), "intent": None, "approved_at": None,
                    "lapsed": False})
res = run(nac_commit.approve_mgmt_grant(p, 1, 7, stepup_code="123456"))
retired = [a[0] for s, a in p.writes if "revoked_at=now()" in s]
check("approving the machine's one permission retires the ones it holds",
      res.get("replaced") == [3, 4] and retired == [3, 4], (res.get("replaced"), retired))
p = Pool(rows, one={"id": 9, "server": "build-server", "ops": json.dumps(["model:list"]),
                    "deny": "[]", "intent": None, "approved_at": None, "lapsed": False})
res = run(nac_commit.approve_mgmt_grant(p, 1, 9, stepup_code="123456"))
check("a grant that does not hold another in full retires nothing",
      res.get("replaced") == [] and not any("revoked_at=now()" in s for s, _ in p.writes), res)
check("retiring is judged on signed terms: a carried do-NOT is required",
      not grant_subsumes(["observe:disk"], [], ["observe:disk"], ["contain"])
      and grant_subsumes(["uptime"], ["contain", "observe:disk"], ["observe:disk"], ["contain"])
      and grant_subsumes([], ["*"], ["uptime"], ["contain"]))

# ── 2. the Host extends a machine's permission ─────────────────────────────
p = Pool(rows)
r, err = propose(p, server="build-server", ops=["observe:host"], want="check the memory")
check("a new ask for a machine is one draft holding everything it has",
      r and r["ops"] == ["uptime", "observe:disk", "observe:net", "model:list", "observe:host"]
      and r["deny"] == ["contain"], err or (r and (r["ops"], r["deny"])))
check("... written once, inside one transaction with the withdrawals",
      len(p.inserts) == 1 and len(p.tx_inserts) == 1, (p.inserts, p.tx_inserts))
withdrawn = [a[0] for s, a in p.writes if "approved_at IS NULL" in s and "revoked_at=now()" in s]
check("... the waiting drafts it takes the place of are withdrawn; a lapsed one is left alone",
      withdrawn == [7, 9], withdrawn)
check("... it says what it extends and what it replaces",
      r and r.get("extends") == [3, 4] and r.get("folded_drafts") == [7, 9]
      and "#3, #4" in r.get("next", "") and f"#{r['grant_id']}" in r.get("next", ""), r and r.get("next"))
check("... the person's new words are the ones read back", r and r["intent"]["want"] == "check the memory")
check("... and the result says a draft lapses", r and "lapses after 24 hours" in r.get("lapses", ""), r)

p = Pool([approved(3, "build-server", ["uptime", "observe:disk"])])
r, err = propose(p, server="build-server", ops=["uptime"])
check("an ask the machine already holds drafts nothing",
      r and r["status"] == "already_granted" and r["covered_by"] == [3] and p.inserts == []
      and "#3" in r["next"], err or r)

p = Pool([approved(4, "build-server", ["uptime"], deny=["contain"])])
r, err = propose(p, server="build-server", ops=["contain"])
check("an approved do-NOT on the machine is never folded away",
      r is None and "#4" in (err or "") and "already forbids contain" in (err or "") and p.inserts == [],
      err or r)

p = Pool([draft_row(9, "build-server", ["uptime"], deny=["contain"])])
r, err = propose(p, server="build-server", ops=["contain"])
check("a waiting draft's never gives way to the newer ask",
      r and r["ops"] == ["uptime", "contain"] and r["deny"] == [], err or r)

p = Pool([approved(5, "home-laptop", ["uptime"], expires=EARLIER),
          draft_row(8, "home-laptop", ["observe:net"], lapsed=True)])
r, err = propose(p, server="home-laptop", ops=["observe:disk"])
check("an expired grant and a lapsed draft are not folded in",
      r and r["ops"] == ["observe:disk"] and "extends" not in r and p.writes == [], err or r)

p = Pool(rows)
r, err = propose(p, server="*", deny=["contain"])
check("a grant for every machine is drafted alone",
      r and r["ops"] == [] and r["deny"] == ["contain"] and "extends" not in r, err or r)

# ── 2c. retiring never ends an approved grant early, and runs one machine at a time ──
p = Pool(rows, one={"id": 7, "server": "build-server",
                    "ops": json.dumps(["uptime", "observe:disk", "observe:net"]),
                    "deny": json.dumps(["contain"]), "intent": None, "approved_at": None,
                    "lapsed": False})
res = run(nac_commit.approve_mgmt_grant(p, 1, 7, stepup_code="123456", ttl_days=1))
retired = [a[0] for s, a in p.writes if "revoked_at=now()" in s]
check("a grant approved for one day retires none that outlast it (#4's do-NOT runs 20 more days)",
      res.get("replaced") == [] and retired == [], (res.get("replaced"), retired))
p = Pool(rows, one={"id": 7, "server": "build-server",
                    "ops": json.dumps(["uptime", "observe:disk", "observe:net"]),
                    "deny": json.dumps(["contain"]), "intent": None, "approved_at": None,
                    "lapsed": False})
run(nac_commit.approve_mgmt_grant(p, 1, 7, stepup_code="123456"))
lock = [(s, a) for s, a in p.writes if "pg_advisory_xact_lock" in s]
check("the approval takes the machine's lock before it writes",
      lock and p.writes[0] == lock[0] and lock[0][1] == ("nac_mgmt_grants:build-server",), p.writes)
approve_sql = [s for s, _ in p.writes if "SET approved_at=now()" in s]
retire_sql = [s for s, _ in p.writes if "revoked_at=now()" in s]
check("... and the approval and what it retires commit in one transaction with it",
      approve_sql and retire_sql and all(s in p.tx_writes for s in approve_sql + retire_sql)
      and lock[0][0] in p.tx_writes, p.tx_writes)

# ── 2d. "already held" means what the gate allows: a harness run's tokens in ONE grant ──
from server.network import nac_mgmt  # noqa: E402
IMG_A, IMG_B = "image:example.org/a:1", "image:example.org/b:1"
split = [approved(3, "build-server", ["harness:run", IMG_A]),
         approved(4, "build-server", ["harness:run", "mode:service", IMG_B])]
gate_rows = [{"server": "build-server", "ops": json.loads(r["ops"]), "deny": []} for r in split]
p = Pool(split)
r, err = propose(p, server="build-server", ops=["harness:run", "mode:service", IMG_A])
check("a harness ask two grants only hold between them is drafted, not 'already held'",
      r and r.get("status") == "draft" and len(p.inserts) == 1
      and not nac_mgmt.harness_image_allowed(gate_rows, 1, "build-server", "example.org/a:1",
                                             mode="service"), err or r)
p = Pool(split)
r, err = propose(p, server="build-server", ops=["harness:run", IMG_A])
check("... one grant holding the whole harness ask is already held",
      r and r["status"] == "already_granted" and r["covered_by"] == [3] and p.inserts == []
      and nac_mgmt.harness_image_allowed(gate_rows, 1, "build-server", "example.org/a:1"), err or r)
p = Pool([approved(3, "build-server", ["uptime"]), approved(4, "build-server", ["observe:disk"])])
r, err = propose(p, server="build-server", ops=["uptime", "observe:disk"])
check("... plain ops still count across grants, as the gate counts them",
      r and r["status"] == "already_granted" and p.inserts == [], err or r)

sys.exit(fail)
