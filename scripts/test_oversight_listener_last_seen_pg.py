#!/usr/bin/env python3
"""Oversight on the REAL schema: a listening port that stays open keeps its
row's last_seen moving, and a row carries the holder's account and program.

A box writes a line to its findings journal only when a finding opens, changes
or closes, so a store row's last_seen used to stop at the minute the host first
read it. The beat carries the time of the box's last comparison (detect.at)
and the counts per level; the ingest now moves an open listener row's
last_seen to that time while the box still counts a finding at the row's level
and has not closed it.

The whole ingest is run (oversight.run_oversight_ingest) on a fresh clone of
the kernel's schema, with a granted machine-record store row, the beats handed
in through the real narrower (pairing_grants.narrow_detect) and the box's DCN
replies played by a fake that serves one day-file:

  1. the box opens a listener finding carrying user and program: one row, the
     user and program are in its evidence, the title keeps the bind point;
  2. a second beat whose pass still counts it: last_seen moves to that beat's
     detect.at, exactly; first_seen does not move;
  3. a beat older than last_seen does not move it backwards; one from the
     future is clamped to now;
  4. an older box's finding with no user or program picks both up when a later
     journal line for the same fingerprint carries them (same row);
  5. no move when: the machine is offline, listeners were skipped that pass,
     the count at the row's level is zero; and a process finding is never moved;
  6. the box closes it: the row is marked closed (not resolved), and a later
     beat that still counts other findings at that level no longer moves it;
  7. the box re-opens it: the mark is gone and the refresh resumes;
  8. no move on a pass that did not read the machine's journal to its end: the
     store not read this pass, or its read refused while the box's close sits
     unread behind it and another finding keeps the level's count above zero;
  9. no move when the box's process walk failed, though the pass still counts
     the bastion binary's finding at the listener's level;
 10. every close a pass reads is marked in one statement per machine, and only
     on that machine's rows;
 11. a row written before this host read `closed` lines (no box_open_seen_at):
     a listener closed then never moves again, and one still open moves once a
     day's `day_open` list or a new opened/changed line names it; a day_open
     list also clears a close mark a lost re-open left, and never re-opens a
     row a person resolved;
 12. no move on a pass where a write failed;
 13. the refresh can read one machine's open rows through an index
     (migrations/v260) instead of scanning the table.

Needs a test server (TEST_PG_DSN / PEER_TEST_DSN / TEST_DSN), else a throwaway
cseries-postgres through docker.

    python3 scripts/test_oversight_listener_last_seen_pg.py
"""
import asyncio
import base64
import contextlib
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

REPO = Path(os.environ.get("APP_ROOT") or Path(__file__).resolve().parent.parent)
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "brain"))
sys.path.insert(0, str(REPO / "scripts"))

import asyncpg  # noqa: E402

from kernel_schema import kernel_schema_db, throwaway_server  # noqa: E402

SERVER = os.environ.get("TEST_PG_DSN") or os.environ.get("PEER_TEST_DSN") or os.environ.get("TEST_DSN")
if not SERVER and subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
    print("SKIP-LOUD: no test server (TEST_PG_DSN/PEER_TEST_DSN/TEST_DSN) and docker unavailable — "
          "this gate needs a real database to prove the ledger's last_seen.")
    sys.exit(2)

from mastercode.runtime import oversight as ov  # noqa: E402
from mastercode.runtime import oversight_store as osx  # noqa: E402
from server.network import nac_dcn, topology  # noqa: E402
from server.network.pairing_grants import narrow_detect  # noqa: E402

FAILED = 0
ENTITY = 1
BOX = "box-alpha"
FP_LISTEN = "a1" * 16          # invented fingerprints, 32 hex like the box's
FP_OLDBOX = "b2" * 16
FP_PROC = "c3" * 16
BIND = "tcp/127.0.0.1:7341"
EXE = "/usr/bin/exampled"
USER = "svc-example"


def check(label, cond, detail=""):
    global FAILED
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  <- {str(detail)[:400]}"))
    if not cond:
        FAILED += 1


def stamp(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


class Box:
    """The box's side of the governed DCN ops: one day-file that grows."""

    def __init__(self, machine=BOX):
        self.lines = []
        self.day = osx._utc_today()
        self.machine = machine
        self.refuse = False

    def write(self, transition, fp, kind=None, level="warn", user="", exe="", unit=BIND):
        ln = {"at": stamp(now()), "transition": transition, "machine": self.machine,
              "version": "9.9.9", "baseline": "d" * 64}
        if transition == "day_open":
            # The box's opening line of a day-file: what was still open.
            ln.update({"open_count": len(fp), "open_fps": list(fp)})
        elif transition == "closed":
            ln["event"] = {"fp": fp}
        else:
            entry = {"fp": fp, "kind": "listener" if kind.startswith("listener") else "process",
                     "unit": unit, "argv_shape": "exampled", "origin": "socket-table"}
            if user:
                entry["user"] = user
            if exe:
                entry["exe"] = exe
            ln["event"] = {"kind": kind, "level": level, "tier": "unknown", "fp": fp,
                           "entry": entry, "first_seen": stamp(now())}
        self.lines.append(json.dumps(ln))

    def data(self):
        return ("\n".join(self.lines) + "\n").encode() if self.lines else b""

    async def run_dcn_op(self, pool, entity_id, store_id, op, args):
        if op == "stat":
            return {"state": "gone"}
        if self.refuse:
            return {"state": "refused", "reason": "store grant withdrawn"}
        if op == "list":
            return {"state": "ok", "files": [
                {"path": f"findings/{self.day}.jsonl", "size_bytes": len(self.data())}]}
        if op == "read_range":
            d = self.data()[int(args["start_byte"]):int(args["end_byte"])]
            return {"state": "ok", "content_b64": base64.b64encode(d).decode()}
        return {"state": "refused", "reason": op}


def beat(at, *, online=True, warn=1, notice=0, high=0, skipped=None, walk_failed="",
         machine=BOX):
    raw = {"baseline": "ok", "baseline_taken_at": "2026-01-02T03:04:05Z",
           "coverage": "processes=all,schedulers=all,listeners=all",
           "at": stamp(at), "critical": 0, "high": high, "warn": warn, "notice": notice,
           "short_lived": 0, "filtered": 0}
    if skipped:
        raw["skipped"] = skipped
    if walk_failed:
        raw["walk_failed"] = walk_failed
    return {"id": 7, "hostname": machine, "name": machine, "online": online,
            "last_seen_at": stamp(now()), "detect": narrow_detect(raw)}


async def ingest(pool, box, bastion, *, read_store=True):
    async def bastions(_pool, _eid):
        return bastion if isinstance(bastion, list) else [bastion]
    by = {b.machine: b for b in (box if isinstance(box, list) else [box])}

    async def box_op(pool_, entity_id, store_id, op, args):
        server = await pool_.fetchval("SELECT server FROM dcn_stores WHERE id = $1", store_id)
        return await by[server].run_dcn_op(pool_, entity_id, store_id, op, args)

    async def not_due(_pool, _eid):
        return False
    with mock.patch.object(topology, "list_bastions", bastions), \
         mock.patch.object(nac_dcn, "run_dcn_op", box_op), \
         mock.patch.object(osx, "_due_this_pass", not_due):
        # read_store=False is a scheduled pass that is not a store pass.
        return await ov.run_oversight_ingest(pool, ENTITY, force_store=read_store)


async def row(pool, fp):
    r = await pool.fetchrow(
        "SELECT key, first_seen, last_seen, resolved_at, evidence FROM oversight_findings "
        "WHERE key LIKE '%|' || $1", fp)
    if r is None:
        return None
    d = dict(r)
    d["evidence"] = json.loads(d["evidence"]) if isinstance(d["evidence"], str) else d["evidence"]
    return d


async def backdate(pool, fp, hours):
    await pool.execute(
        "UPDATE oversight_findings SET first_seen = now() - make_interval(hours => $2), "
        "last_seen = now() - make_interval(hours => $2) WHERE key LIKE '%|' || $1", fp, hours)


async def before_upgrade(pool, fp):
    """Make a row look as a host that dropped `closed` lines wrote it."""
    await pool.execute(
        "UPDATE oversight_findings SET evidence = evidence - 'box_open_seen_at' "
        "WHERE key LIKE '%|' || $1", fp)


async def run(dsn):
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2)
    try:
        await pool.execute(
            "INSERT INTO dcn_stores (entity_id, class, server, root, purpose, status, approved_at) "
            "VALUES ($1, 'machine', $2, '/var/lib/example/store', 'machine_record', 'granted', now())",
            ENTITY, BOX)
        box = Box()

        # 1. opened, with the holder
        box.write("opened", FP_LISTEN, "listener_new", user=USER, exe=EXE)
        res = await ingest(pool, box, beat(now()))
        r = await row(pool, FP_LISTEN)
        check("1 the listener finding is one row", r is not None, res)
        if r is None:
            return
        check("1 its evidence carries the holder's user and program",
              r["evidence"].get("user") == USER and r["evidence"].get("exe") == EXE, r["evidence"])
        check("1 its title keeps the bind point and names the holder",
              BIND in r["evidence"].get("title", "") and EXE in r["evidence"]["title"]
              and USER in r["evidence"]["title"], r["evidence"].get("title"))

        # The host first read it three hours ago; the socket is still open.
        await backdate(pool, FP_LISTEN, 3)
        before = await row(pool, FP_LISTEN)

        # 2. a second beat that still counts it
        t2 = now() - dt.timedelta(minutes=10)
        res = await ingest(pool, box, beat(t2))
        r = await row(pool, FP_LISTEN)
        check("2 last_seen moves to the second beat's detect.at", r["last_seen"] == t2,
              (r["last_seen"], t2, res.get("listeners_refreshed")))
        check("2 first_seen does not move", r["first_seen"] == before["first_seen"],
              (r["first_seen"], before["first_seen"]))
        check("2 the row stays open", r["resolved_at"] is None, r)

        # 3. never backwards, never past now
        await ingest(pool, box, beat(t2 - dt.timedelta(hours=1)))
        r = await row(pool, FP_LISTEN)
        check("3 an older beat does not move it back", r["last_seen"] == t2, r["last_seen"])
        await ingest(pool, box, beat(now() + dt.timedelta(days=2)))
        r = await row(pool, FP_LISTEN)
        check("3 a beat from the future is clamped to now",
              t2 < r["last_seen"] <= now() + dt.timedelta(seconds=2), r["last_seen"])

        # 4. an older box's finding picks up the holder when a later line carries it
        box.write("opened", FP_OLDBOX, "listener_new", level="notice", unit="tcp/0.0.0.0:7342")
        await ingest(pool, box, beat(now(), notice=1))
        old = await row(pool, FP_OLDBOX)
        check("4 an older box's listener row has no user or program yet",
              old and not old["evidence"].get("user") and not old["evidence"].get("exe"), old)
        box.write("changed", FP_OLDBOX, "listener_new", level="notice", unit="tcp/0.0.0.0:7342",
                  user=USER, exe=EXE)
        await ingest(pool, box, beat(now(), notice=1))
        new = await row(pool, FP_OLDBOX)
        check("4 a later line for it fills user and program on the same row",
              new["evidence"].get("user") == USER and new["evidence"].get("exe") == EXE
              and new["first_seen"] == old["first_seen"], new)

        # 5. the conditions that must hold
        box.write("opened", FP_PROC, "proc_new", unit="")
        await ingest(pool, box, beat(now()))
        for fp in (FP_LISTEN, FP_PROC):
            await backdate(pool, fp, 2)
        frozen = (await row(pool, FP_LISTEN))["last_seen"]
        t5 = now() - dt.timedelta(minutes=5)
        for label, b in (("the machine is offline", beat(t5, online=False)),
                         ("listeners were skipped that pass", beat(t5, skipped=["listener"])),
                         ("the pass counts nothing at the row's level", beat(t5, warn=0, notice=1))):
            await ingest(pool, box, b)
            r = await row(pool, FP_LISTEN)
            check(f"5 no move when {label}", r["last_seen"] == frozen, (r["last_seen"], frozen))
        await ingest(pool, box, beat(t5))
        check("5 a process finding is never moved by the beat",
              (await row(pool, FP_PROC))["last_seen"] < t5, await row(pool, FP_PROC))
        check("5 ...while the listener at the same level is",
              (await row(pool, FP_LISTEN))["last_seen"] == t5, await row(pool, FP_LISTEN))

        # 6. the listener goes away
        box.write("closed", FP_LISTEN)
        await ingest(pool, box, beat(now() - dt.timedelta(minutes=2)))
        r = await row(pool, FP_LISTEN)
        check("6 the box's close is recorded on the row", bool(r["evidence"].get("box_closed_at")),
              r["evidence"])
        check("6 ...and the row is not resolved by it", r["resolved_at"] is None, r)
        stopped = r["last_seen"]
        # The process finding is still warn on the box, so the count stays 1.
        await ingest(pool, box, beat(now()))
        r = await row(pool, FP_LISTEN)
        check("6 a closed listener's last_seen stops moving", r["last_seen"] == stopped,
              (r["last_seen"], stopped))

        # 7. it comes back
        box.write("opened", FP_LISTEN, "listener_new", user=USER, exe=EXE)
        await ingest(pool, box, beat(now()))
        await backdate(pool, FP_LISTEN, 1)
        t7 = now() - dt.timedelta(seconds=30)
        await ingest(pool, box, beat(t7))
        r = await row(pool, FP_LISTEN)
        check("7 re-opened: the close mark is gone", "box_closed_at" not in r["evidence"], r["evidence"])
        check("7 re-opened: last_seen follows the beat again", r["last_seen"] == t7,
              (r["last_seen"], t7))

        # 8. a pass that did not read the journal to its end moves nothing
        await backdate(pool, FP_LISTEN, 1)
        frozen = (await row(pool, FP_LISTEN))["last_seen"]
        t8 = now() - dt.timedelta(seconds=20)
        res = await ingest(pool, box, beat(t8), read_store=False)
        r = await row(pool, FP_LISTEN)
        check("8 no move on a pass that does not read the store", r["last_seen"] == frozen,
              (r["last_seen"], frozen, res.get("store_skipped")))
        # The listener goes away and the box journals the close, but the host
        # cannot read the store; the process finding keeps warn at 1.
        box.write("closed", FP_LISTEN)
        box.refuse = True
        res = await ingest(pool, box, beat(t8))
        r = await row(pool, FP_LISTEN)
        check("8 no move while the store cannot be read and its close sits unread",
              r["last_seen"] == frozen, (r["last_seen"], frozen, res.get("store_problems")))
        box.refuse = False
        await ingest(pool, box, beat(now()))
        r = await row(pool, FP_LISTEN)
        check("8 once the store is read again the close is marked and nothing moved",
              bool(r["evidence"].get("box_closed_at")) and r["last_seen"] == frozen,
              (r["last_seen"], frozen, r["evidence"].get("box_closed_at")))

        # 9. a failed walk compares nothing
        fp_high = "d4" * 16
        box.write("opened", fp_high, "listener_changed", level="high", unit="tcp/0.0.0.0:7343",
                  exe=EXE)
        await ingest(pool, box, beat(now(), high=1))
        await backdate(pool, fp_high, 1)
        frozen = (await row(pool, fp_high))["last_seen"]
        t9 = now() - dt.timedelta(seconds=15)
        # A failed walk still counts the bastion binary's own finding at high.
        await ingest(pool, box, beat(t9, high=1, warn=0, walk_failed="the walk failed"))
        r = await row(pool, fp_high)
        check("9 no move when the process walk failed", r["last_seen"] == frozen,
              (r["last_seen"], frozen))
        await ingest(pool, box, beat(t9, high=1, warn=0))
        check("9 ...and the same pass with a good walk moves it",
              (await row(pool, fp_high))["last_seen"] == t9, await row(pool, fp_high))

        # 10. closes are marked per machine, in one statement each
        other = "box-beta"
        await pool.execute(
            "INSERT INTO dcn_stores (entity_id, class, server, root, purpose, status, approved_at) "
            "VALUES ($1, 'machine', $2, '/var/lib/example/store', 'machine_record', 'granted', now())",
            ENTITY, other)
        box_b = Box(other)
        fps = ["e5" * 16, "f6" * 16, "a7" * 16]
        for i, fp in enumerate(fps):
            box.write("opened", fp, "listener_new", unit=f"tcp/127.0.0.1:{7400 + i}")
        box_b.write("opened", fps[0], "listener_new", unit="tcp/127.0.0.1:7400")
        both = [beat(now()), beat(now(), machine=other)]
        await ingest(pool, [box, box_b], both)
        for fp in fps[:2]:
            box.write("closed", fp)
        calls = []
        real_execute = asyncpg.pool.Pool.execute

        async def counting(self, sql, *args, **kw):
            if "jsonb_build_object('box_closed_at'" in sql:
                calls.append(args[0])
            return await real_execute(self, sql, *args, **kw)
        with mock.patch.object(asyncpg.pool.Pool, "execute", counting):
            await ingest(pool, [box, box_b], both)

        async def has_mark(machine, fp):
            r = await pool.fetchrow("SELECT evidence FROM oversight_findings WHERE key = $1",
                                    ov.finding_key(machine, "detect:listener_new", fp))
            return None if r is None else "box_closed_at" in str(r["evidence"])
        marked = {fp: await has_mark(BOX, fp) for fp in fps}
        check("10 both closes on the machine are marked, the open one is not",
              marked == {fps[0]: True, fps[1]: True, fps[2]: False}, marked)
        b_mark = await has_mark(other, fps[0])
        check("10 the other machine's row with the same fingerprint is not marked",
              b_mark is False, b_mark)
        check("10 one close statement for the machine, not one per close", calls == [BOX], calls)

        # 11. rows written before this host read closes
        fp_gone, fp_open, fp_open2, fp_lost, fp_res = ("1a" * 16, "2b" * 16, "3c" * 16,
                                                         "4d" * 16, "5e" * 16)
        for i, fp in enumerate((fp_gone, fp_open, fp_open2, fp_lost, fp_res)):
            box.write("opened", fp, "listener_new", unit=f"tcp/127.0.0.1:{7500 + i}")
        await ingest(pool, box, beat(now()))
        box.write("closed", fp_gone)

        async def no_marks(_pool, _closed):
            return 0
        with mock.patch.object(ov, "mark_box_closed", no_marks):   # the old host
            await ingest(pool, box, beat(now()))
        for fp in (fp_gone, fp_open, fp_open2):
            await before_upgrade(pool, fp)
            await backdate(pool, fp, 72)
        gone0 = (await row(pool, fp_gone))["last_seen"]
        open0 = (await row(pool, fp_open))["last_seen"]
        t11 = now() - dt.timedelta(seconds=40)
        await ingest(pool, box, beat(t11))      # warn still counted by other rows
        check("11 a listener closed before the upgrade does not move",
              (await row(pool, fp_gone))["last_seen"] == gone0, await row(pool, fp_gone))
        check("11 a listener open since before the upgrade waits for the box's word",
              (await row(pool, fp_open))["last_seen"] == open0, await row(pool, fp_open))
        # The next day-file starts: the box lists what is still open.
        await backdate(pool, fp_lost, 1)
        box.write("closed", fp_lost)
        await ingest(pool, box, beat(now()))
        await backdate(pool, fp_res, 1)
        await pool.execute("UPDATE oversight_findings SET resolved_at = now() "
                           "WHERE key LIKE '%|' || $1", fp_res)
        box.write("day_open", [fp_open, fp_lost, fp_res])
        t11b = now() - dt.timedelta(seconds=30)
        res = await ingest(pool, box, beat(t11b))
        r = await row(pool, fp_open)
        check("11 ...and moves once a day's opening list names it",
              r["last_seen"] == t11b and r["evidence"].get("box_open_seen_at"),
              (r["last_seen"], t11b, res.get("store_listed")))
        check("11 the closed one, not in that list, still does not move",
              (await row(pool, fp_gone))["last_seen"] == gone0, await row(pool, fp_gone))
        r = await row(pool, fp_lost)
        check("11 a list naming a row marked closed clears the mark and moves it",
              "box_closed_at" not in r["evidence"] and r["last_seen"] == t11b, r)
        r = await row(pool, fp_res)
        check("11 a list never re-opens a row a person resolved",
              r["resolved_at"] is not None, r)
        box.write("changed", fp_open2, "listener_new", unit="tcp/127.0.0.1:7502", exe=EXE)
        await backdate(pool, fp_open2, 72)
        await ingest(pool, box, beat(now()))
        await backdate(pool, fp_open2, 2)
        t11c = now() - dt.timedelta(seconds=20)
        await ingest(pool, box, beat(t11c))
        check("11 ...or once a new changed line names it",
              (await row(pool, fp_open2))["last_seen"] == t11c, await row(pool, fp_open2))

        # 12. a failed write moves nothing
        await backdate(pool, fp_open, 1)
        frozen = (await row(pool, fp_open))["last_seen"]
        real_apply = ov.apply_findings

        async def one_failed(pool_, plan):
            w = await real_apply(pool_, plan)
            w["failed"] += 1
            return w
        with mock.patch.object(ov, "apply_findings", one_failed):
            await ingest(pool, box, beat(now() - dt.timedelta(seconds=10)))
        check("12 no move on a pass where a write failed",
              (await row(pool, fp_open))["last_seen"] == frozen, await row(pool, fp_open))

        # 13. the refresh finds one machine's open rows through an index, not
        # a scan of the whole table (the table is small here, so a scan is
        # switched off to ask whether the index can serve the statement).
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL enable_seqscan = off")
                plan = "\n".join(r[0] for r in await conn.fetch(
                    "EXPLAIN " + ov._REFRESH_LISTENER_SQL, BOX, now(), ["x"], ["high"]))
        check("13 the listener refresh reads the machine index on open rows",
              "oversight_findings_machine_open_idx" in plan, plan)
        # ...and so do an agent's reads of one machine (server/agent_access/
        # reads.py: its open findings by severity, and its baseline delta).
        from server.agent_access import reads as _reads
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL enable_seqscan = off")
                plans = {}
                for name, sql, args in (("open", _reads._OPEN_SQL, (BOX,)),
                                        ("delta", _reads._DELTA_SQL, (BOX, "x%"))):
                    plans[name] = "\n".join(r[0] for r in await conn.fetch("EXPLAIN " + sql, *args))
        check("13 an agent's reads of one machine use the machine index too",
              all("oversight_findings_machine_open_idx" in p for p in plans.values()), plans)
    finally:
        await pool.close()


with (contextlib.nullcontext(SERVER) if SERVER else throwaway_server()) as _srv, \
        kernel_schema_db(_srv) as _db:
    asyncio.run(run(_db))
print("RESULT: ALL PASS" if FAILED == 0 else f"RESULT: {FAILED} FAILED")
sys.exit(1 if FAILED else 0)
