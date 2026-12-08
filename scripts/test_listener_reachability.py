#!/usr/bin/env python3
"""Gate: a port check and a firewall read say what is known about reaching a
port, and that a filter in front of the machine is invisible to both.

A live port check (mgmt_run op='observe:sockets') lists what LISTENS on a
machine; it reads no firewall rule. A Host called ports bound to every address
"open to the internet", and after reading a machine's firewall rules
(observe:firewall) called a port open that a provider firewall in front of the
machine was dropping: nothing read on the machine can see that filter.

What this pins:
  1. a port check that ran carries the machine's firewall facts from its
     latest heartbeat posture (ufw, public wall, ssh scope), each "unknown"
     when not read, never open or closed, and says what the check reads;
  3. each listener carries its bound address in words and from_outside: no
     for loopback; for every address or one address "not known" while a
     firewall is on and its rules are unread, or its state was not read; "yes
     for a machine whose network reaches the address ..., unless a firewall
     this check does not see blocks it: one in front of this machine ..." only
     with no ufw and no public wall; output the view cannot read keeps the raw
     output and says the view was not built;
  4. a port check's and a firewall read's results both state that a filter in
     front of the machine is invisible to every check run on it, and that only
     a connection tried from outside shows reachability from the internet.

Pure: the mgmt service and the pool are stubbed; no DB, no network, no model.
Every machine name and value below is invented.
Run: APP_ROOT=<repo> python3 scripts/test_listener_reachability.py
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import sys

APP_ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)
sys.path.insert(0, os.path.join(APP_ROOT, "brain"))

FAILS: list[str] = []


def check(label: str, cond, detail="") -> None:
    if cond:
        print(f"  ok    {label}")
    else:
        FAILS.append(label)
        print(f"  FAIL  {label}" + (f"\n        {str(detail)[:700]}" if detail != "" else ""))


# A current beat: the posture on it is the machine's firewall now. An old one
# (part_stale) is not.
SEEN = dt.datetime.now(dt.timezone.utc).replace(microsecond=0) - dt.timedelta(minutes=2)


def fenced_whole(stdout, raw: str) -> bool:
    """The sockets report stays in the result, whole (the view is added beside it)."""
    return raw in str(stdout or "")
SOCKETS = json.dumps({"supported": True, "sockets": [
    {"proto": "tcp", "local": "0.0.0.0", "port": 6443, "process": "kube-apiserver", "pid": 4242}]})


class FakePool:
    """The one read the port check makes: the machine's latest heartbeat row."""

    def __init__(self, posture=None, *, raise_on_read=False, as_text=False, seen=SEEN):
        self.posture, self.raise_on_read, self.as_text = posture, raise_on_read, as_text
        self.seen = seen
        self.q: list = []

    async def fetchrow(self, sql, *args):
        self.q.append((sql, args))
        if self.raise_on_read:
            raise RuntimeError("relation does not exist")
        if "network_bastion_heartbeat" not in sql:
            return None
        if self.posture is None:
            return {"posture": None, "last_seen_at": self.seen}
        p = json.dumps(self.posture) if self.as_text else self.posture
        return {"posture": p, "last_seen_at": self.seen}


def run_tool(args: dict, result: dict, pool) -> dict:
    """_exec_mgmt_run with run_mgmt_op answering `result` and `pool` as the Host's pool."""
    from server import brain_service
    from server.network import nac_mgmt
    from mastercode.runtime import tools as T
    from mastercode.runtime import turn_taint

    async def _run_op(_pool, _eid, server, op, _args, **_kw):
        return {"server": server, "op": op, **result}

    saved = (brain_service.get_pool, nac_mgmt.run_mgmt_op)
    brain_service.get_pool = lambda: pool
    nac_mgmt.run_mgmt_op = _run_op

    async def go():
        tok = turn_taint.begin_turn()
        try:
            return await T._exec_mgmt_run(args)
        finally:
            turn_taint.end_turn(tok)
    try:
        return asyncio.run(go())
    finally:
        brain_service.get_pool, nac_mgmt.run_mgmt_op = saved


# ── 1. a live port check carries the machine's own firewall facts ─────────────
def part_ports():
    print("[ports] observe:sockets reads what listens, and carries the firewall facts")
    on = {"ufw": "active", "pubwall": "drop+tdrop", "ssh22": "scoped", "f2b": "active",
          "sec": 0, "cpus": 4, "reboot": "no", "diskpct": 40, "jrn": 12, "load": 0.2}
    pool = FakePool(on)
    r = run_tool({"server": "box-ports", "op": "observe:sockets"},
                 {"exit": 0, "stdout": SOCKETS, "stderr": ""}, pool)
    fw = r.get("firewall") or {}
    check("1a the sockets come back whole",
          r.get("status") == "ok" and fenced_whole((r.get("result") or {}).get("stdout"), SOCKETS), r)
    check("1b the result carries the machine's firewall facts: ufw on, the public wall's "
          "policy, ssh scoped",
          fw.get("ufw") == "on" and "drop" in str(fw.get("public_wall"))
          and "listed source addresses" in str(fw.get("ssh_22")), fw)
    check("1c ...and states that the check reads what listens, not what the firewall lets through",
          "listens" in str(fw.get("reads")) and "reads no firewall rule" in str(fw.get("reads"))
          and "observe:firewall" in str(fw.get("reads")), fw.get("reads"))
    check("1d ...from that machine's own heartbeat row, picked by its hostname",
          pool.q and pool.q[0][1] == ("box-ports",) and "network_bastion_heartbeat" in pool.q[0][0]
          and SEEN.date().isoformat() in str(fw.get("source")), (pool.q, fw.get("source")))

    off = run_tool({"server": "box-ports", "op": "observe:sockets"},
                   {"exit": 0, "stdout": SOCKETS, "stderr": ""},
                   FakePool({"ufw": "inactive", "pubwall": "accept", "ssh22": "unscoped"}, as_text=True))
    fo = off.get("firewall") or {}
    check("1e a posture stored as JSON text reads the same: ufw off, policy accept, ssh from anywhere",
          fo.get("ufw") == "off" and "accept" in str(fo.get("public_wall"))
          and "any address" in str(fo.get("ssh_22")), fo)

    for why, pool_ in (("no posture on the beat", FakePool(None)),
                       ("an unreadable heartbeat table", FakePool(raise_on_read=True)),
                       ("fields the box could not read", FakePool({"ufw": "timeout", "pubwall": "timeout",
                                                                   "ssh22": "unknown", "cpus": 2}))):
        u = run_tool({"server": "box-ports", "op": "observe:sockets"},
                     {"exit": 0, "stdout": SOCKETS, "stderr": ""}, pool_)
        fu = u.get("firewall") or {}
        words = " ".join(str(fu.get(k)) for k in ("ufw", "public_wall", "ssh_22")).lower()
        check(f"1f {why}: every firewall field reads unknown, never open or closed",
              u.get("status") == "ok" and fu.get("ufw") == "unknown" and fu.get("public_wall") == "unknown"
              and fu.get("ssh_22") == "unknown" and "open" not in words and "closed" not in words
              and "reads no firewall rule" in str(fu.get("reads")), fu)

    other = run_tool({"server": "box-ports", "op": "observe:disk"},
                     {"exit": 0, "stdout": "{}", "stderr": ""}, FakePool(on))
    refused = run_tool({"server": "box-ports", "op": "observe:sockets"},
                       {"exit": 126, "stdout": "", "stderr": "op 'observe:sockets' on 'box-ports' "
                                                            "not permitted — no signed grant (default-deny)"},
                       FakePool(on))
    check("1g only a port check that ran carries them (not another check, not a refusal)",
          "firewall" not in other and "firewall" not in refused and refused.get("status") == "denied",
          (other, refused))
    check("1h ...and only a port check that ran carries the per-listener view",
          isinstance(r.get("listeners"), list) and "listeners" not in other
          and "listeners" not in refused, (r.get("listeners"), other, refused))


# ── 3. each listener says what is known about reaching it ─────────────────────
# With the firewall facts beside the list, a Host still called ports bound to
# every address "open to the internet": a note beside a list gets skipped, so
# the fact sits on each port.
LISTENING = json.dumps({"supported": True, "sockets": [
    {"proto": "tcp", "local": "127.0.0.1", "port": 8089, "process": "demo-api", "pid": 31},
    {"proto": "tcp", "local": "[::1]", "port": 8089, "process": "demo-api", "pid": 31},
    {"proto": "udp", "local": "127.0.0.53%lo", "port": 53, "process": "resolver", "pid": 32},
    {"proto": "tcp", "local": "0.0.0.0", "port": 6443, "process": "kube-apiserver", "pid": 33},
    {"proto": "tcp", "local": "[::]", "port": 10250, "pid": 34},
    {"proto": "tcp", "local": "*", "port": 9100},
    {"proto": "udp", "local": "0.0.0.0%eth0", "port": 68, "process": "dhcp-client", "pid": 35},
    {"proto": "tcp", "local": "192.0.2.10", "port": 7443, "process": "demo-proxy", "pid": 36},
    {"proto": "udp", "local": "[fe80::1]%eth0", "port": 546, "process": "dhcp6-client", "pid": 37},
    {"proto": "tcp", "local": "*%lo", "port": 9200, "process": "demo-agent", "pid": 38},
]})


def _by(view, port, local_bit):
    """The view's entry for `port` whose bound words carry `local_bit`."""
    for e in view if isinstance(view, list) else []:
        if e.get("port") == port and local_bit in str(e.get("bound")):
            return e
    return {}


def part_listeners():
    print("[listeners] each listener carries its bound address in words and from_outside")
    on = {"ufw": "active", "pubwall": "absent", "ssh22": "scoped"}
    r = run_tool({"server": "box-ports", "op": "observe:sockets"},
                 {"exit": 0, "stdout": LISTENING, "stderr": ""}, FakePool(on))
    view = r.get("listeners")
    check("3a the raw output stays in the result, whole, beside the view (one entry per "
          "socket; a complete read carries no incompleteness line)",
          fenced_whole((r.get("result") or {}).get("stdout"), LISTENING) and isinstance(view, list)
          and len(view) == 10 and "listeners_incomplete" not in r, r)
    lo = [_by(view, 8089, "127.0.0.1"), _by(view, 8089, "[::1]"), _by(view, 53, "127.0.0.53%lo"),
          _by(view, 9200, "*%lo")]
    check("3b a loopback listener (127.0.0.1, [::1], 127.0.0.53%lo, *%lo held to the loopback "
          "interface): bound to this machine only, from_outside no",
          all(e.get("from_outside") == "no — bound to this machine only"
              and str(e.get("bound")).startswith("this machine only") for e in lo)
          and lo[0].get("process") == "demo-api" and lo[0].get("proto") == "tcp", lo)
    every = [_by(view, 6443, "0.0.0.0"), _by(view, 10250, "[::]"), _by(view, 9100, "*"),
             _by(view, 68, "0.0.0.0%eth0")]
    want = ("not known: ufw is on and its rules were not read; observe:firewall on this "
            "machine reads them")
    check("3c every address (0.0.0.0, [::], *, one interface) with ufw on: from_outside "
          "not known, naming ufw and the observe:firewall door",
          all(str(e.get("bound")).startswith("every address") and e.get("from_outside") == want
              for e in every) and "on interface eth0" in str(every[3].get("bound"))
          and every[0].get("process") == "kube-apiserver" and "process" not in every[1], every)
    one = [_by(view, 7443, "192.0.2.10"), _by(view, 546, "fe80::1")]
    check("3d one address (an IPv4 one, a link-local IPv6 one on an interface): that address, "
          "and the same verdict",
          all(str(e.get("bound")).startswith("one address (") and e.get("from_outside") == want
              for e in one), one)
    words = " ".join(str(e.get("from_outside")) for e in (view if isinstance(view, list) else [])).lower()
    check("3e nothing in the view says open, closed, exposed or internet",
          words and not any(w in words for w in ("open", "closed", "exposed", "internet")), words)

    both = run_tool({"server": "box-ports", "op": "observe:sockets"},
                    {"exit": 0, "stdout": LISTENING, "stderr": ""},
                    FakePool({"ufw": "active", "pubwall": "drop+tdrop"}))
    check("3f ufw AND the public wall on: both named, not known",
          str(_by(both.get("listeners"), 6443, "0.0.0.0").get("from_outside")).startswith(
              "not known: ufw and the public wall (nft chain inet pubwall input) are on"),
          both.get("listeners"))
    wall = run_tool({"server": "box-ports", "op": "observe:sockets"},
                    {"exit": 0, "stdout": LISTENING, "stderr": ""},
                    FakePool({"ufw": "absent", "pubwall": "accept"}))
    check("3g a public wall that accepts by policy is still rules nobody read: not known",
          str(_by(wall.get("listeners"), 6443, "0.0.0.0").get("from_outside")).startswith(
              "not known: the public wall"), wall.get("listeners"))

    for why, posture in (("ufw off, no public wall", {"ufw": "inactive", "pubwall": "absent"}),
                         ("ufw not installed, no public wall", {"ufw": "absent", "pubwall": "absent"})):
        bare = run_tool({"server": "box-ports", "op": "observe:sockets"},
                        {"exit": 0, "stdout": LISTENING, "stderr": ""}, FakePool(posture))
        bv = bare.get("listeners")
        e = _by(bv, 6443, "0.0.0.0")
        check(f"3h no firewall at all ({why}): every address reads yes only for a machine whose "
              f"network reaches it (the box does not read which networks do), unless a firewall "
              f"this check does not see blocks it; loopback still no",
              str(e.get("from_outside")).startswith(
                  "yes for a machine whose network reaches the address it listens on, unless a "
                  "firewall this check does not see")
              and "in front of this machine" in str(e.get("from_outside"))
              and "internet" not in str(e.get("from_outside")).lower()
              and _by(bv, 8089, "127.0.0.1").get("from_outside") == "no — bound to this machine only",
              bv)

    for why, pool_ in (("no posture on the beat", FakePool(None)),
                       ("an unreadable heartbeat table", FakePool(raise_on_read=True)),
                       ("ufw state not read, no wall", FakePool({"ufw": "timeout", "pubwall": "absent"})),
                       ("ufw off, wall not read", FakePool({"ufw": "inactive", "pubwall": "timeout"}))):
        u = run_tool({"server": "box-ports", "op": "observe:sockets"},
                     {"exit": 0, "stdout": LISTENING, "stderr": ""}, pool_)
        uv = u.get("listeners")
        e = _by(uv, 6443, "0.0.0.0")
        check(f"3i {why}: every address reads not known (never yes), with the door",
              str(e.get("from_outside")).startswith("not known: the state of")
              and "observe:firewall" in str(e.get("from_outside"))
              and _by(uv, 8089, "127.0.0.1").get("from_outside") == "no — bound to this machine only",
              uv)

    bad_outputs = (("text, not JSON", "State Recv-Q Send-Q Local Peer\nLISTEN 0 128 0.0.0.0:22 0.0.0.0:*"),
                   ("JSON cut off mid-way", LISTENING[:57]),
                   ("a list, not the report", json.dumps([{"port": 22}])),
                   ("a socket with no port", json.dumps({"supported": True, "sockets": [{"local": "0.0.0.0"}]})),
                   ("no sockets key", json.dumps({"supported": True})),
                   ("a box that reads none", json.dumps({"unsupported": "plan9"})),
                   ("ss missing", json.dumps({"supported": False, "reason": "ss not installed",
                                              "sockets": []})))
    for why, raw in bad_outputs:
        nb = run_tool({"server": "box-ports", "op": "observe:sockets"},
                      {"exit": 0, "stdout": raw, "stderr": ""}, FakePool(on))
        check(f"3j unparseable ({why}): the raw output stays, the view says it was not built",
              fenced_whole((nb.get("result") or {}).get("stdout"), raw) and nb.get("status") == "ok"
              and str(nb.get("listeners")).startswith("Not built: ")
              and "result.stdout" in str(nb.get("listeners")) and "firewall" in nb, nb)

    odd = run_tool({"server": "box-ports", "op": "observe:sockets"},
                   {"exit": 0, "stdout": json.dumps({"supported": True, "sockets": [
                       {"proto": "tcp", "local": "not-an-address", "port": 5000}]}), "stderr": ""},
                   FakePool({"ufw": "inactive", "pubwall": "absent"}))
    oe = (odd.get("listeners") or [{}])[0] if isinstance(odd.get("listeners"), list) else {}
    check("3k a bound address the view does not read: not known for that listener, never yes",
          oe.get("port") == 5000 and str(oe.get("from_outside")).startswith("not known"), odd)

    part = run_tool({"server": "box-ports", "op": "observe:sockets"},
                    {"exit": 0, "stdout": json.dumps({"supported": True, "failed": "udp: exit status 1",
                                                      "sockets": [{"proto": "tcp", "local": "0.0.0.0",
                                                                   "port": 22, "process": "sshd"}]}),
                     "stderr": ""}, FakePool(on))
    check("3l a read that did not finish: the view of what came back, and says one may be missing",
          isinstance(part.get("listeners"), list) and len(part["listeners"]) == 1
          and "udp: exit status 1" in str(part.get("listeners_incomplete"))
          and "missing" in str(part.get("listeners_incomplete")), part)


# ── 3b. a posture from an old heartbeat is not the firewall now ──────────────
# The posture is re-read on the box every 5 minutes. A machine whose heartbeat
# stopped a day ago, and which turned its firewall on since, must not get a
# "yes" from what that old beat said.
def part_stale():
    print("[stale] a posture from an old heartbeat never yields a yes")
    off = {"ufw": "inactive", "pubwall": "absent", "ssh22": "unscoped"}
    fresh = run_tool({"server": "box-ports", "op": "observe:sockets"},
                     {"exit": 0, "stdout": SOCKETS, "stderr": ""}, FakePool(off))
    fresh_row = (fresh.get("listeners") or [{}])[0]
    check("5a control: a current beat with ufw off and no wall gives the bounded yes",
          str(fresh_row.get("from_outside")).startswith("yes for a machine"), fresh)
    old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    for why, seen in (("a beat a day old", old), ("a beat with no time", None),
                      ("a beat 16 minutes old", dt.datetime.now(dt.timezone.utc)
                       - dt.timedelta(minutes=16))):
        r = run_tool({"server": "box-ports", "op": "observe:sockets"},
                     {"exit": 0, "stdout": SOCKETS, "stderr": ""}, FakePool(off, seen=seen))
        fw = r.get("firewall") or {}
        row = (r.get("listeners") or [{}])[0]
        check(f"5b {why}: every firewall field reads unknown, and what it said is last_reported",
              fw.get("ufw") == "unknown" and fw.get("public_wall") == "unknown"
              and fw.get("ssh_22") == "unknown"
              and (fw.get("last_reported") or {}).get("ufw") == "off", fw)
        check(f"5c {why}: the every-address listener is not known, never yes",
              str(row.get("from_outside")).startswith("not known")
              and "heartbeat older than" in str(row.get("from_outside")), row)
    naive = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - dt.timedelta(minutes=1)
    n = run_tool({"server": "box-ports", "op": "observe:sockets"},
                 {"exit": 0, "stdout": SOCKETS, "stderr": ""}, FakePool(off, seen=naive))
    check("5d a current beat with a naive UTC time reads as current",
          (n.get("firewall") or {}).get("ufw") == "off", n.get("firewall"))


# ── 4. what no check on the machine can see ──────────────────────────────────
IN_FRONT = "invisible to every check run on it"


def part_in_front():
    print("[in front] a port check and a firewall read say a filter in front is unseen")
    on = {"ufw": "active", "pubwall": "absent", "ssh22": "scoped"}
    r = run_tool({"server": "box-ports", "op": "observe:sockets"},
                 {"exit": 0, "stdout": SOCKETS, "stderr": ""}, FakePool(on))
    reads = str((r.get("firewall") or {}).get("reads"))
    check("4a a port check's firewall block says a filter in front of the machine is invisible "
          "to every check on it, and that only a connection from outside shows reachability",
          IN_FRONT in reads and "in front of this machine" in reads
          and "connection tried from outside" in reads, reads)
    fw_rules = "table inet filter {\n chain input { type filter hook input priority 0; policy accept; }\n}"
    f = run_tool({"server": "box-ports", "op": "observe:firewall"},
                 {"exit": 0, "stdout": fw_rules, "stderr": ""}, FakePool(on))
    check("4b a firewall read keeps its output and says it lists the rules ON this machine",
          f.get("status") == "ok" and fw_rules in str((f.get("result") or {}).get("stdout"))
          and "rules on this machine" in str(f.get("reads")), f)
    check("4c ...and that a filter in front of the machine is invisible to it",
          IN_FRONT in str(f.get("reads")) and "connection tried from outside" in str(f.get("reads")),
          f.get("reads"))
    denied = run_tool({"server": "box-ports", "op": "observe:firewall"},
                      {"exit": 126, "stdout": "", "stderr": "op 'observe:firewall' on 'box-ports' "
                                                           "not permitted — no signed grant (default-deny)"},
                      FakePool(on))
    check("4d a refused firewall read carries no reading text",
          denied.get("status") == "denied" and "reads" not in denied, denied)
    check("4e a firewall read carries no per-listener view and no heartbeat read",
          "listeners" not in f and "firewall" not in f, f)


if __name__ == "__main__":
    for part in (part_ports, part_listeners, part_stale, part_in_front):
        try:
            part()
        except Exception as e:  # noqa: BLE001 — a crash is a failure, not a pass
            FAILS.append(f"{part.__name__} raised {type(e).__name__}: {e}")
            print(f"  FAIL  {part.__name__} raised {type(e).__name__}: {e}")
    print()
    if FAILS:
        print(f"FAIL — {len(FAILS)} check(s)")
        sys.exit(1)
    print("PASS — a port check and a firewall read say what is known about reaching a port")
