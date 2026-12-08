#!/usr/bin/env python3
# Covers: server/routes/projects.py create_project — one request id, one start's words
"""
A create's request id names one start, wherever the repeat lands.

POST /api/projects makes a page once per (entity, request id). A repeat with
the same id and OTHER words is refused (409) by the in-process map; this holds
that the page the id is kept on refuses it too, so a repeat that arrives after
a restart (or at another process) is not answered with a page made for other
words. The page keeps the digest it was made with (projects.create_request_digest,
v257); a page kept without one (made before the digest was kept) is answered
as before. The same words after a restart still get the first page.

Container-free: APP_ROOT=<repo> python3 scripts/<this>. A stub pool stands in
for the projects table; scripts/test_project_create_once_pg.py runs the route
on the kernel schema. Exit 0 = all pass, 1 otherwise.
"""
import asyncio
import os
import sys

ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "brain"))

from fastapi import HTTPException  # noqa: E402

import server.routes.projects as P  # noqa: E402

fail = 0


def check(name, cond, detail=""):
    global fail
    print(("OK   " if cond else "FAIL ") + "[create-digest] " + name + ("" if cond else f"  — {detail}"))
    if not cond:
        fail = 1


class Pool:
    """The projects table, as the create route reads and writes it."""

    def __init__(self):
        self.rows, self.next_id = [], 40

    async def fetchrow(self, sql, *a):
        if "create_request_id = $2" in sql:
            eid, rid = a
            for r in self.rows:
                if r["entity_id"] == eid and r.get("create_request_id") == rid:
                    return {"id": r["id"], "name": r["name"], "status": "planning", "repo": r.get("repo"),
                            "create_request_digest": r.get("create_request_digest")}
            return None
        assert "INSERT INTO projects" in sql, sql
        self.next_id += 1
        row = {"id": self.next_id, "entity_id": a[0], "name": a[1], "status": "planning"}
        self.rows.append(row)
        return row

    async def execute(self, sql, *a):
        if sql.startswith("UPDATE projects SET create_request_id"):
            rid, pid, _eid = a[0], a[1], a[2]
            digest = a[3] if len(a) > 3 else None
            for r in self.rows:
                if r["id"] == pid:
                    r["create_request_id"] = rid
                    r["create_request_digest"] = digest
        return "UPDATE 1"


async def _repo(pool, pid, name):
    return {"repo": f"host/page-{pid}"}


async def create(**kw):
    try:
        return 200, await P.create_project(P.CreateProject(**kw))
    except HTTPException as e:
        return e.status_code, e.detail


def restart():
    getattr(P, "_CREATES", {}).clear()


pool = Pool()
P._pool = lambda: pool
P._eid = lambda: 1
P.ensure_project_dir = lambda pid: None
P.ensure_project_repo = _repo


async def main():
    s, first = await create(name="Kitchen tiles", description="pick the tiles", request_id="start-x1")
    check("a create with an id makes its page", s == 200 and isinstance(first, dict), (s, first))
    s, r = await create(name="Bathroom tiles", description="pick the tiles", request_id="start-x1")
    check("in this process, the id with other words is a 409", s == 409, (s, r))
    restart()
    s, r = await create(name="Bathroom tiles", description="pick the tiles", request_id="start-x1")
    check("after a restart, the id with other words is still a 409, not the Kitchen page",
          s == 409 and isinstance(r, dict) and r.get("state") == "request_id_reused", (s, r))
    check("... and makes nothing", len(pool.rows) == 1, pool.rows)
    s, r = await create(name="Kitchen tiles", description="pick the tiles", request_id="start-x1")
    check("after a restart, the same words get the first page, marked repeated",
          s == 200 and r.get("id") == first["id"] and r.get("repeated") is True and len(pool.rows) == 1,
          (s, r))
    # A page that kept its id but no digest (made before the digest was kept) answers as before.
    pool.rows.append({"id": 90, "entity_id": 1, "name": "Fence posts", "create_request_id": "start-p1",
                      "create_request_digest": None})
    restart()
    s, r = await create(name="Other words", description="", request_id="start-p1")
    check("a page kept without a digest is answered with, never refused",
          s == 200 and r.get("id") == 90, (s, r))


asyncio.run(main())
sys.exit(fail)
