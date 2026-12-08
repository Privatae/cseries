#!/usr/bin/env python3
"""Gate: a page is made once per create request id.

The Workbench Start box and the Index's "new" mode make a page with
POST /api/projects. A create that timed out in the browser but finished on the
server was made again when the person retried: a second page and a second
Code Repository. The browser now sends the start's request id, and the route
(server/routes/projects.py create_project) makes the page once per
(entity, id):

  C. two creates with one id at the same time make ONE page, and the Code
     Repository is set up once; both answer with that page;
  R. a create repeated after the first finished answers with the same page,
     marked `repeated`, and sets up no repository again;
  S. after a restart (the in-process answers gone) the repeat is answered from
     the page the id is kept on (projects.create_request_id), not made again;
  X. the same id for another page's words is refused (409), and makes nothing,
     after a restart too (projects.create_request_digest);
  P. a page another process made under the id first wins: the page made
     second is removed and the first one's answer is returned;
  B. an id of another shape is a 400; creates without an id still make a page
     each, and two different ids make two pages;
  F. a create that was refused (a repository that cannot be mounted) leaves
     its id free: the same id runs again.

Against the KERNEL's schema (scripts/kernel_schema.py): fresh clone on
TEST_PG_DSN / PEER_TEST_DSN / TEST_DSN, else a throwaway cseries-postgres
through docker. No disk and no git server: the project directory and the
repository setup are stand-ins that count their calls.
"""
import asyncio
import contextlib
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(os.environ.get("APP_ROOT") or pathlib.Path(__file__).resolve().parents[1])
sys.path.insert(0, str(ROOT / "brain"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import asyncpg  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from kernel_schema import kernel_schema_db, throwaway_server  # noqa: E402
import server.routes.projects as P  # noqa: E402

SERVER = os.environ.get("TEST_PG_DSN") or os.environ.get("PEER_TEST_DSN") or os.environ.get("TEST_DSN")
if not SERVER and subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
    print("SKIP-LOUD: no test server (TEST_PG_DSN/PEER_TEST_DSN/TEST_DSN) and docker unavailable — "
          "this gate needs a real database to count the pages made.")
    sys.exit(2)

FAILED = 0
E = 1
REPO_CALLS = []


def check(label, cond, detail=""):
    global FAILED
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  <- {detail}"))
    if not cond:
        FAILED += 1


async def _slow_repo(pool, pid, name):
    # Slow enough that a second request arrives while the first still runs.
    REPO_CALLS.append(pid)
    await asyncio.sleep(0.3)
    # Recorded on the page, as the real setup does (ensure_project_repo).
    await pool.execute("UPDATE projects SET repo = $1 WHERE id = $2", f"host/page-{pid}", pid)
    return {"repo": f"host/page-{pid}", "created": True}


def _forget_answers():
    """What a restart does to the in-process answers."""
    getattr(P, "_CREATES", {}).clear()


async def count(pool, name):
    return await pool.fetchval("SELECT count(*) FROM projects WHERE entity_id = $1 AND name = $2", E, name)


async def create(**kw):
    try:
        return 200, await P.create_project(P.CreateProject(**kw))
    except HTTPException as e:
        return e.status_code, e.detail


async def main(dsn):
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    P._pool = lambda: pool
    P._eid = lambda: E
    P.ensure_project_dir = lambda pid: None
    P.ensure_project_repo = _slow_repo
    try:
        # C. two at once, one id
        (s1, a), (s2, b) = await asyncio.gather(
            create(name="Garden shed", description="plan the shed", request_id="start-c1"),
            create(name="Garden shed", description="plan the shed", request_id="start-c1"))
        n = await count(pool, "Garden shed")
        check("C: two creates with one id at once make one page", n == 1 and s1 == s2 == 200, (n, s1, s2, a, b))
        check("C: both answer with that page", isinstance(a, dict) and isinstance(b, dict)
              and a.get("id") == b.get("id"), (a, b))
        check("C: the Code Repository is set up once", len(REPO_CALLS) == 1, REPO_CALLS)

        # R. repeated after it finished
        s, r = await create(name="Garden shed", description="plan the shed", request_id="start-c1")
        check("R: a repeat after it finished answers with the same page", s == 200 and isinstance(r, dict)
              and r.get("id") == a.get("id"), (s, r))
        check("R: and sets up no repository again", len(REPO_CALLS) == 1 and await count(pool, "Garden shed") == 1,
              (REPO_CALLS,))

        # S. after a restart
        _forget_answers()
        s, r = await create(name="Garden shed", description="plan the shed", request_id="start-c1")
        check("S: after a restart the repeat is answered from the page, marked repeated",
              s == 200 and isinstance(r, dict) and r.get("id") == a.get("id") and r.get("repeated") is True
              and r.get("repo") == f"host/page-{a.get('id')}", (s, r))
        check("S: no page and no repository made again",
              await count(pool, "Garden shed") == 1 and len(REPO_CALLS) == 1, REPO_CALLS)

        # X. one id, other words
        s, r = await create(name="Kitchen tiles", description="pick the tiles", request_id="start-x1")
        s2, r2 = await create(name="Bathroom tiles", description="pick the tiles", request_id="start-x1")
        check("X: the same id for another page is refused with 409", s == 200 and s2 == 409, (s, s2, r2))
        check("X: and makes nothing", await count(pool, "Bathroom tiles") == 0)
        _forget_answers()
        s3, r3 = await create(name="Bathroom tiles", description="pick the tiles", request_id="start-x1")
        check("X: after a restart the id is still refused for other words (the page keeps its "
              "digest), and never makes a new page",
              s3 == 409 and await count(pool, "Bathroom tiles") == 0, (s3, r3))

        # P. another process made a page under the id first
        first = await pool.fetchval(
            "INSERT INTO projects (entity_id, name, description, create_request_id) "
            "VALUES ($1, 'Fence posts', '', 'start-p1') RETURNING id", E)
        second = await pool.fetchval(
            "INSERT INTO projects (entity_id, name, description) VALUES ($1, 'Fence posts', '') RETURNING id", E)
        won = await P._claim_request_id(pool, E, second, "start-p1")
        left = [r["id"] for r in await pool.fetch(
            "SELECT id FROM projects WHERE entity_id = $1 AND name = 'Fence posts'", E)]
        check("P: the page made first under the id wins; the second is removed",
              isinstance(won, dict) and won.get("id") == first and left == [first], (won, left))

        # B. shapes, no id, different ids
        s, r = await create(name="Bad id", description="", request_id="has spaces/and slash")
        check("B: an id of another shape is a 400 and makes nothing",
              s == 400 and await count(pool, "Bad id") == 0, (s, r))
        await create(name="No id page", description="")
        await create(name="No id page", description="")
        check("B: creates without an id still make a page each", await count(pool, "No id page") == 2)
        await create(name="Two ids", description="", request_id="start-b1")
        await create(name="Two ids", description="", request_id="start-b2")
        check("B: two different ids make two pages", await count(pool, "Two ids") == 2)

        # F. a refused create leaves its id free
        async def _refuse(pool_, eid, repo, fork=False):
            raise P.ProjectsError(404, "The Host can't see that Code Repository.")
        real_plan = P.plan_repo_mount
        P.plan_repo_mount = _refuse
        s, r = await create(name="Mounted", description="", repo="someone/unseen", request_id="start-f1")
        P.plan_repo_mount = real_plan
        s2, r2 = await create(name="Mounted", description="", request_id="start-f1")
        check("F: a refused create makes nothing and leaves its id free to run again",
              s == 404 and s2 == 200 and await count(pool, "Mounted") == 1,
              (s, r, s2, r2))
    finally:
        await pool.close()
    return 1 if FAILED else 0


with (contextlib.nullcontext(SERVER) if SERVER else throwaway_server()) as _srv, kernel_schema_db(_srv) as _db:
    rc = asyncio.run(main(_db))
print("test_project_create_once_pg: " + ("FAILED" if rc else "ok"))
sys.exit(rc)
