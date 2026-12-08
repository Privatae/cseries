#!/usr/bin/env python3
"""The versions item a support ticket offers fits a ticket's cap, like every other item.

It lists the Host's version and one line per installed app. A Host with a few
hundred apps made it longer than a ticket carries (TEXT_CAP, 8,000 characters
an item), and the member door refuses an item over its cap rather than cut
what the owner approved (the network's support queue, op support.ticket).
Now it is fitted with _fit: cut inside the cap with a marker, and the cut
named in the draft's answer. A short list is sent whole.

Pure: the database is a stub that answers the installed-apps read.
Run: python3 scripts/test_support_versions_fit.py
"""
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "brain"))
sys.path.insert(0, ROOT)

from server.routes import support as sp  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'}  {name}" + ("" if ok else f"  ({detail})"))
    if not ok:
        FAILS.append(name)


class Pool:
    def __init__(self, n):
        self.rows = [{"id": f"app-{i:04d}-with-a-longer-name", "version": "1.2.3", "provenance": "store",
                      "status": "active"} for i in range(n)]

    async def fetch(self, sql, *a):
        return self.rows if "installed_applications" in sql else []

    async def fetchrow(self, sql, *a):
        return None

    async def fetchval(self, sql, *a):
        return None


def versions(n):
    cuts = []
    items = asyncio.run(sp._assemble_context(Pool(n), 1, project_id=None, files=[], include_errors=False,
                                             include_inference=False, cuts=cuts))
    item = next(i for i in items if i["key"] == "versions")
    # Other items read this machine (the container signal); only this one is judged.
    return item, [c for c in cuts if c["field"] == "versions"]


def main() -> int:
    print("== the versions item fits a ticket's cap")
    item, cuts = versions(400)
    check("400 apps: the item fits the cap", len(item["content"]) <= sp.TEXT_CAP, len(item["content"]))
    check("400 apps: the cut is marked in the item", "more characters not sent" in item["content"])
    check("400 apps: and named in the draft's cuts", len(cuts) == 1 and cuts[0]["sent"] < cuts[0]["chars"], repr(cuts))
    # A half line would name a version the app is not on (1.2.31 sent as 1.2.3).
    sent = item["content"].split("\n…[", 1)[0].split("\n")
    whole = {f"app-{i:04d}-with-a-longer-name 1.2.3 (store)" for i in range(400)}
    check("400 apps: the cut falls at a line's end, never inside an app's line",
          len(sent) > 1 and sent[0].startswith("cseries ") and all(ln in whole for ln in sent[1:]),
          repr(sent[-1]))
    item, cuts = versions(3)
    check("3 apps: sent whole, no cut", cuts == [] and item["content"].count("\n") == 3
          and "more characters" not in item["content"], repr(item["content"]))
    print(f"RESULT: {'green' if not FAILS else 'RED'}, {len(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
