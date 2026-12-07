#!/usr/bin/env python3
"""Gate: a restored migration record is aligned to this tree's numbering
(server/host_restore.migration_ledger_fixes, _reconcile_migration_ledger).

The boot (entrypoint.sh) runs a migration file v<NNN>_<name>.sql unless
schema_migrations holds its NUMBER. A backup made by another line of the
Host's code can record a number this tree gives to a different file: the boot
would then skip this tree's file for good, silently. The restore therefore
drops a recorded number this tree uses for another file, records a migration
this tree has under another number under this tree's number, drops a number
this tree has no file for (the restored schema is this tree's, so nothing
outside it was applied, and the row would make a later version skip its own
file of that number), and leaves every row of this tree's own line alone.

Part A is the planner alone (no database). Part B applies it to a real
schema_migrations table on a throwaway server (TEST_PG_DSN / PEER_TEST_DSN /
TEST_DSN, else kernel_schema.throwaway_server). The foreign migration names
here are invented.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from server import host_restore as hr  # noqa: E402

failed = 0


def check(label, ok, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + label + ("" if ok else f"  [{detail}]"))
    if not ok:
        failed += 1


# ── A. the planner ─────────────────────────────────────────────────────
TREE = {1: "v001_base", 239: "v239_mcp_oauth", 240: "v240_owner_passkeys",
        241: "v241_memory_slots", 250: "v250_limit_hits"}

drop, add = hr.migration_ledger_fixes(
    [(1, "v001_base"), (239, "v239_mcp_oauth"), (241, "v241_memory_slots")], TREE)
check("a backup of this tree's own line changes nothing", (drop, add) == ([], []), (drop, add))

drop, add = hr.migration_ledger_fixes(
    [(1, "v001_base"), (239, "v239_another_lines_change"), (240, "v240_another_lines_cleanup")], TREE)
check("a recorded number this tree uses for another file is dropped, so the boot runs this tree's",
      drop == [239, 240] and add == [], (drop, add))

drop, add = hr.migration_ledger_fixes([(1, "v001_base"), (246, "v246_memory_slots")], TREE)
check("the same migration under another number is recorded under this tree's number",
      drop == [246] and add == [(241, "v241_memory_slots")], (drop, add))

drop, add = hr.migration_ledger_fixes(
    [(241, "v241_another_lines_change"), (246, "v246_memory_slots")], TREE)
check("a number dropped as foreign gets this tree's row back when its migration was applied elsewhere",
      drop == [241, 246] and add == [(241, "v241_memory_slots")], (drop, add))

drop, add = hr.migration_ledger_fixes(
    [(241, "v241_memory_slots"), (246, "v246_memory_slots")], TREE)
check("already recorded under this tree's number: the duplicate goes, nothing is added",
      drop == [246] and add == [], (drop, add))

drop, add = hr.migration_ledger_fixes(
    [(1, "v001_base"), (900, "v900_only_the_other_line"), (7, "not a migration name")], TREE)
check("a number this tree has no file for goes, so a later version's file of that number runs",
      drop == [7, 900] and add == [], (drop, add))

real = hr.tree_migrations()
check("this tree's migrations are read by number and stem",
      len(real) > 100 and all(hr._MIGRATION_STEM.fullmatch(s) and int(s[1:].split("_")[0]) == v
                              for v, s in real.items()), len(real))
check("every migration of this tree is unchanged by its own record",
      hr.migration_ledger_fixes(sorted(real.items()), real) == ([], []))


# ── B. on a real schema_migrations ─────────────────────────────────────
from kernel_schema import _with_db, server_reachable, throwaway_server  # noqa: E402

SERVER = os.environ.get("TEST_PG_DSN") or os.environ.get("PEER_TEST_DSN") or os.environ.get("TEST_DSN")


def run_b(server: str) -> None:
    db = "migration_ledger_" + str(os.getpid())
    admin = _with_db(server, "postgres")
    subprocess.run(["psql", admin, "-X", "-q", "-c", f"DROP DATABASE IF EXISTS {db}",
                    "-c", f"CREATE DATABASE {db}"], check=True, capture_output=True, text=True)
    target = _with_db(server, db)

    def fake_psql(*commands, db: str = "postgres", timeout: float = 120):
        args = ["psql", target, "-X", "-v", "ON_ERROR_STOP=1", "-Atq"]
        for c in commands:
            args += ["-c", c]
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)

    saved = hr._psql
    hr._psql = fake_psql
    try:
        tree = hr.tree_migrations()
        # A collision on one of this tree's numbers, this tree's own migration
        # recorded under a number it does not use, an unknown row, and one
        # whose name carries a line break and what reads as another row.
        coll_v = max(v for v in tree if v > 200)
        own_v, own_name = min((v, s) for v, s in tree.items() if v > 200)
        kept_v = sorted(v for v in tree if 1 < v < own_v)[-1]
        moved = (90000, "v90000_" + own_name.split("_", 1)[1])
        rows = [(1, tree.get(1, "v001_x")), (kept_v, tree[kept_v]), (coll_v, f"v{coll_v}_another_lines_change"),
                moved, (90001, "v90001_only_the_other_line"),
                (90002, f"v90002_x\n{kept_v} v{kept_v}_another_lines_change")]
        fake_psql("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
                  "applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
                  *[f"INSERT INTO schema_migrations(version, name) VALUES ({v}, E'{n}')" for v, n in rows])
        line = hr._reconcile_migration_ledger()
        got = dict(tuple(r.split("|", 1)) for r in fake_psql(
            "SELECT version || '|' || name FROM schema_migrations WHERE name !~ '\\n'").stdout.split())
        got = {int(k): v for k, v in got.items()}
        check("B: the colliding number is gone, so the boot runs this tree's file", coll_v not in got, got)
        check("B: this tree's migration applied under another number is recorded under its own",
              got.get(own_v) == own_name and 90000 not in got, got)
        check("B: this tree's matching rows stay", got.get(1) == tree.get(1, "v001_x")
              and got.get(kept_v) == tree[kept_v], got)
        check("B: a name's line break does not read as a row of its own", kept_v in got, got)
        check("B: rows for numbers this tree has no file for are gone",
              not {90001, 90002} & set(got) and fake_psql(
                  "SELECT count(*) FROM schema_migrations WHERE version > 89999").stdout.strip() == "0", got)
        check("B: the change is logged", bool(line) and str(coll_v) in line, line)
        check("B: a second pass changes nothing", hr._reconcile_migration_ledger() is None)
    finally:
        hr._psql = saved
        subprocess.run(["psql", admin, "-X", "-q", "-c", f"DROP DATABASE IF EXISTS {db}"],
                       capture_output=True, text=True)


if SERVER and server_reachable(SERVER):
    run_b(SERVER)
else:
    try:
        with throwaway_server() as srv:
            run_b(srv)
    except Exception as e:  # noqa: BLE001
        print(f"SKIP-LOUD: part B needs a test server ({type(e).__name__}: {str(e)[:200]})")

print(f"{'FAILED: ' + str(failed) if failed else 'PASS'}")
sys.exit(1 if failed else 0)
