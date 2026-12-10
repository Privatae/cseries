#!/usr/bin/env python3
"""Gate: coding placement across every paired machine, under the person's
preference and the organisation's policy (server/applications/coding_placement.py,
org_policy.py), and the coder-mode verbs a Host sends a paired machine
(server/network/nac_harness.py run_coder_op).

  1. org_policy: no file is no policy; a file is read by section; a file that
     is there and cannot be used says why.
  2. policy_for(): the organisation's place wins and locks; its allow list
     keeps a person's or a request's pick it does not hold from being used; a
     malformed section or an unreadable file keeps coding on this Host's machine.
  3. choose(): a pin to ONE paired machine by name; "no room" walks every
     allowed place in order and never returns to one that said no; "desktop"
     never falls back to this Host's machine; a policy that keeps runs off this
     Host's machine sends them to a paired one.
  4. This Host's own machine seen through its own bastion (a local install)
     is never a paired place, and a repo there runs on this Host's machine.
  5. Room: a paired machine's free runs come from the `coders` block on its
     beat, which the heartbeat writer stores (v259) and replaces every beat.
  6. place() and PUT /api/inference/coding-place obey the organisation.
  7. run_coder_op: the machine's own shape checks, only this Host's paired
     machines, only one offering coding runs, never a held one; the spec is
     mode 'coder'; a "full" answer is room, not a refusal; every verb is
     audited. run_harness_op (the model's tool) still refuses mode 'coder'
     and the coding harness images.

Container-free: no bridge, no bastion, no DB.
Run from the repo root:  python3 scripts/test_coding_place_policy.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

_ROOT = Path(os.environ.get("APP_ROOT") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(_ROOT))
sys.path.insert(1, str(_ROOT / "brain"))

FAILS: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    print(("  ok   " if cond else "  FAIL ") + label
          + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        FAILS.append(label)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def done() -> None:
    print()
    if FAILS:
        print(f"FAILED: {len(FAILS)}")
        for f in FAILS:
            print("  - " + f)
        sys.exit(1)
    print("all coding-place policy checks passed")


try:
    from server.applications import coding_placement as cp
    from server.applications import org_policy
except ImportError as e:
    check("the policy modules exist", False, str(e))
    done()

VM, DESKTOP, AUTO = cp.VM, cp.DESKTOP, cp.AUTO
Desktop = cp.Desktop
SCRATCH = Path(tempfile.mkdtemp(prefix="coding-place-", dir=os.environ.get("TEST_SCRATCH") or None))

print("== 1. org_policy ==")
_saved_env = os.environ.get("CSERIES_ORG_POLICY")
try:
    os.environ["CSERIES_ORG_POLICY"] = str(SCRATCH / "absent.json")
    check("no file: no section, nothing unreadable",
          org_policy.section("coding_place") is None and org_policy.unreadable() == "")
    f = SCRATCH / "policy.json"
    f.write_text(json.dumps({"coding_place": {"place": "vm"}}))
    os.environ["CSERIES_ORG_POLICY"] = str(f)
    check("a file is read by section", org_policy.section("coding_place") == {"place": "vm"})
    f.write_text("{not json")
    os.utime(f, ns=(1, 2))
    check("a file that does not parse says why",
          org_policy.section("coding_place") is None and "could not be read" in org_policy.unreadable())
    f.write_text("[1, 2]")
    os.utime(f, ns=(3, 4))
    check("a file that is not an object says why", "not a JSON object" in org_policy.unreadable())
    # Replaced by one of the same size with its mtime kept (cp -p, rsync -t, a
    # staged copy renamed over it): the new file is the policy, not the cached one.
    f.write_text(json.dumps({"coding_place": {"place": "machine:build1"}}))
    os.utime(f, ns=(5, 5))
    org_policy.section("coding_place")
    staged = SCRATCH / "policy.staged"
    staged.write_text(json.dumps({"coding_place": {"place": "machine:build2"}}))
    os.utime(staged, ns=(5, 5))
    os.replace(staged, f)
    check("a file replaced with one of the same size and mtime is read again",
          org_policy.section("coding_place") == {"place": "machine:build2"},
          str(org_policy.section("coding_place")))
finally:
    if _saved_env is None:
        os.environ.pop("CSERIES_ORG_POLICY", None)
    else:
        os.environ["CSERIES_ORG_POLICY"] = _saved_env

print()
print("== 2. policy_for() ==")
pf = cp.policy_for
p = pf(AUTO)
check("nothing set: auto, by default", p.setting == AUTO and p.decided_by == "default" and not p.locked)
p = pf("machine:Desk-A")
check("the person's pin to one machine is kept as written",
      p.setting == "machine:Desk-A" and p.decided_by == "person", str(p))
p = pf(AUTO, DESKTOP)
check("under auto, the request's own place is used", p.setting == DESKTOP and p.decided_by == "request")
p = pf(VM, DESKTOP)
check("the person's pin wins over a request", p.setting == VM and p.decided_by == "person")
p = pf(DESKTOP, None, org_section={"place": "vm"})
check("the organisation's place wins and locks, and says so",
      p.setting == VM and p.decided_by == "org" and p.locked
      and "your organisation's policy keeps coding runs on this Host's machine" in p.note, str(p))
p = pf(DESKTOP, None, org_section={"allow": ["vm", "machine:build-box"]})
check("a pin to any machine is allowed when the organisation allows one named machine",
      p.setting == DESKTOP and p.decided_by == "person" and p.allow_vm
      and not p.allow_any_machine and p.allowed_machines == ("build-box",), str(p))
p = pf("machine:desk-a", None, org_section={"allow": ["vm", "machine:build-box"]})
check("a pin the organisation does not allow is not used: auto among what it allows",
      p.setting == AUTO and p.decided_by == "org" and "does not allow coding runs on desk-a" in p.note,
      str(p))
p = pf(AUTO, VM, org_section={"allow": ["desktop"]})
check("...the same for a request's place", p.setting == AUTO and not p.allow_vm and p.decided_by == "org")
for bad in ({"place": "cloud"}, {"allow": "vm"}, {"allow": ["auto"]}, {"where": "vm"}, ["vm"]):
    p = pf(DESKTOP, None, org_section=bad)
    check(f"a malformed section ({bad!r}) keeps coding on this Host's machine, locked",
          p.setting == VM and p.locked and not p.allow_any_machine and "could not be read" in p.note,
          str(p))
p = pf(DESKTOP, None, org_unreadable="the organisation's policy file could not be read (ValueError)")
check("an unreadable file does too", p.setting == VM and p.locked and not p.allow_any_machine)
p = pf(AUTO, None, org_section={"place": "desktop", "allow": ["vm"]})
check("a place the organisation does not allow itself reads as its allowed place",
      p.setting == VM and p.locked, str(p))
d = pf(AUTO, None, org_section={"allow": ["machine:a"]}).describe()
check("describe() says what the organisation allows",
      d["allow_vm"] is False and d["allowed_machines"] == ["a"] and d["locked"] is False, str(d))

print()
print("== 3. choose() across machines ==")
A = Desktop("desk-a", offers_coders=True, free_runs=1)
B = Desktop("desk-b", offers_coders=True, free_runs=4)
C = Desktop("desk-c", offers_coders=True)          # room not known
p = cp.choose(vm_online=True, desktops=[A, B, C], setting="machine:DESK-B")
check("a pin to one machine, by name in any case: that machine, no fallback",
      p.place == DESKTOP and p.machine == "desk-b" and not p.alternates and "as set" in p.why, str(p))
p = cp.choose(vm_online=True, desktops=[A, Desktop("desk-b", offers_coders=True, free_runs=0)],
              setting="machine:desk-b")
check("a pinned machine with no room: refused with its reason, never swapped",
      p.place == "" and "desk-b has no room" in p.why, str(p))
p = cp.choose(vm_online=True, desktops=[A], setting="machine:laptop")
check("a pinned machine that is not paired: refused, says so",
      p.place == "" and "laptop is offline or not paired" in p.why, str(p))
p = cp.choose(vm_online=True, desktops=[A, B, C], setting=AUTO)
check("auto: this Host's machine, then every machine with room, roomiest first, unknown last",
      p.place == VM and [m for _pl, m in p.alternates] == ["desk-b", "desk-a", "desk-c"], str(p))
seen = [p.where()]
q = p
while True:
    q = cp.after_no_room(q)
    if q is None:
        break
    seen.append(q.where())
check("'no room' walks every allowed place once, in order, then stops",
      seen == [cp.VM_WORDS, "desk-b", "desk-a", "desk-c"], str(seen))
p = cp.choose(vm_online=True, desktops=[A, B], repo_machine="desk-a", setting=AUTO)
check("auto, the repo's machine first, then this Host's machine, then the others",
      p.machine == "desk-a" and p.alternates == ((VM, ""), (DESKTOP, "desk-b")), str(p))
p = cp.choose(vm_online=True, desktops=[A, B], setting=DESKTOP)
check("desktop: machines only, never this Host's machine",
      p.machine == "desk-b" and all(pl == DESKTOP for pl, _m in p.alternates), str(p))
nv = "your organisation's policy keeps coding runs off this Host's machine"
p = cp.choose(vm_online=True, desktops=[A], setting=AUTO, vm_refusal=nv)
check("policy keeps runs off this Host's machine: a paired machine takes them, nothing falls back to it",
      p.place == DESKTOP and p.machine == "desk-a" and not p.alternates and nv in p.why, str(p))
p = cp.choose(vm_online=True, desktops=[], setting=AUTO, vm_refusal=nv)
check("...and with no paired machine, nowhere, by that reason", p.place == "" and nv in p.why, str(p))
blocked = Desktop("desk-a", offers_coders=True, free_runs=3,
                  policy_refusal="your organisation's policy does not allow coding runs on desk-a")
p = cp.choose(vm_online=True, desktops=[blocked], repo_machine="desk-a", setting=AUTO)
check("a machine the organisation does not allow is skipped even for its own repo, and says why",
      p.place == VM and "does not allow coding runs on desk-a" in p.why and not p.alternates, str(p))
check("describe() lists where a 'no room' would go next",
      cp.choose(vm_online=True, desktops=[A], setting=AUTO).describe()["next"] == ["desk-a"])

print()
print("== 4. this Host's own machine through its own bastion ==")
own = Desktop("my-pc", offers_coders=True, free_runs=8, same_machine=True)
p = cp.choose(vm_online=True, desktops=[own, B], repo_machine="my-pc", setting=AUTO)
check("a repo on the machine this Host runs on: this Host's machine, and says why",
      p.place == VM and "the machine this Host runs on" in p.why
      and [m for _pl, m in p.alternates] == ["desk-b"], str(p))
p = cp.choose(vm_online=True, desktops=[own], setting="machine:my-pc")
check("a pin to it is refused by that reason", p.place == "" and "the machine this Host runs on" in p.why)


class _Pool:
    def __init__(self, rows, quarantined=(), suspended=(), held_unreadable=False):
        self.rows, self.sql = rows, []
        self.quarantined, self.suspended = quarantined, suspended
        self.held_unreadable = held_unreadable

    async def fetch(self, sql, *args):
        self.sql.append((sql, args))
        if "nac_bastion_quarantine" in sql:
            if self.held_unreadable:
                raise RuntimeError("relation does not exist")
            return [{"server": s} for s in self.quarantined]
        if "nac_bastion_suspend" in sql:
            return [{"server": s} for s in self.suspended]
        return self.rows


rows = [{"hostname": "my-pc", "capabilities": ["coders"], "transport": "unix",
         "coders": {"max": 4, "running": 0}},
        {"hostname": "vm-side", "capabilities": ["coders"], "transport": "tcp", "coders": None},
        {"hostname": "desk-a", "capabilities": ["coders"], "transport": None,
         "coders": json.dumps({"max": 4, "running": 1, "grant_max": 2, "running_mine": 1})}]
_saved_lane = os.environ.get("CSERIES_LANE_HOST")
try:
    os.environ.pop("CSERIES_LANE_HOST", None)
    ds = {d.name: d for d in run(cp.paired_desktops(_Pool(rows), 1))}
    check("a unix pairing is this Host's own machine", ds["my-pc"].same_machine)
    check("a TCP pairing to loopback-only doors is too (a local install in a VM)",
          ds["vm-side"].same_machine)
    check("a tunnel pairing is not", not ds["desk-a"].same_machine)
    os.environ["CSERIES_LANE_HOST"] = "host.example.net"
    ds = {d.name: d for d in run(cp.paired_desktops(_Pool(rows), 1))}
    check("with doors other machines reach (a Host on a server), a TCP pairing is another machine",
          not ds["vm-side"].same_machine and ds["my-pc"].same_machine)
    check("a machine's room is read from its beat's coders block",
          ds["desk-a"].free_runs == 1 and ds["vm-side"].free_runs is None, str(ds))
    check("a machine nothing holds is not held", all(not getattr(d, "held", "") for d in ds.values()), str(ds))
    # Held machines: placement never offers one run_coder_op would refuse,
    # even once starts on paired machines are switched on (start_refusal '').
    from dataclasses import replace as _rp
    desk = lambda n: {"hostname": n, "capabilities": ["coders"], "transport": "host_dials",
                      "coders": {"max": 4, "running": 0}}

    def _on(pool):
        return [_rp(d, start_refusal="") for d in run(cp.paired_desktops(pool, 1))]

    got = {d.name: d for d in _on(_Pool([desk("desk-q"), desk("desk-s"), desk("desk-ok")],
                                        quarantined=["desk-q"], suspended=["desk-s"]))}
    check("a quarantined machine is not a place, and says so",
          "desk-q is quarantined" in got["desk-q"].usable_why(), got["desk-q"].usable_why())
    check("a suspended machine is not a place, and says so",
          "desk-s is suspended" in got["desk-s"].usable_why(), got["desk-s"].usable_why())
    p = cp.choose(vm_online=True, desktops=list(got.values()), setting=DESKTOP)
    check("...so 'desktop' picks only the machine nothing holds, with no held one after it",
          p.machine == "desk-ok" and not p.alternates, str(p))
    p = cp.choose(vm_online=True, desktops=list(got.values()), setting="machine:desk-q")
    check("...and a pin to a quarantined machine is refused by that reason",
          p.place == "" and "quarantined" in p.why, str(p))
    got = _on(_Pool([desk("desk-a"), desk("desk-ok")], held_unreadable=True))
    check("held machines that cannot be read hold every machine",
          all("quarantined" in d.usable_why() for d in got), str(got))
    got = {d.name: d for d in _on(_Pool([desk("build-box"), desk("BUILD-BOX"), desk("desk-ok")]))}
    check("two live pairings reporting one name (in any case): neither is a place",
          "more than one machine" in got["build-box"].usable_why()
          and "more than one machine" in got["BUILD-BOX"].usable_why()
          and got["desk-ok"].usable_why() == "", str(got))
    p = cp.choose(vm_online=True, desktops=list(got.values()), setting="machine:build-box")
    check("...so a pin to that name is refused, never sent to whichever beat last",
          p.place == "" and "more than one machine" in p.why, str(p))
finally:
    if _saved_lane is None:
        os.environ.pop("CSERIES_LANE_HOST", None)
    else:
        os.environ["CSERIES_LANE_HOST"] = _saved_lane

print()
print("== 5. room ==")
fr = cp.free_runs_of
check("no block: not known", fr(None) is None and fr("x") is None)
check("the machine's own limit", fr({"max": 4, "running": 1}) == 3)
check("this Host's grant limit when smaller", fr({"max": 4, "running": 1, "grant_max": 2,
                                                   "running_mine": 1}) == 1)
check("the memory budget beside the runs it has",
      fr({"max": 10, "running": 2, "mem_per_run_mb": 2048, "mem_budget_mb": 8192}) == 2)
check("too little memory free now: none", fr({"max": 10, "running": 0, "mem_per_run_mb": 2048,
                                              "mem_avail_mb": 1000}) == 0)
check("over its limit reads none, never negative", fr({"max": 2, "running": 5}) == 0)
nb = cp.narrow_coders_block({"max": 4, "running": True, "mem_avail_mb": -1, "cpus_per_run": 2,
                             "engines": ["codex", 7, "x" * 40], "runtime": "docker", "evil": "y"})
check("the stored block keeps only the counts it names, whole and not negative",
      nb == {"max": 4, "cpus_per_run": 2.0, "engines": ["codex"], "runtime": "docker"}, str(nb))
check("no block stores NULL", cp.narrow_coders_block(None) is None)
topo = (_ROOT / "server/network/topology.py").read_text()
check("the heartbeat writer stores it and REPLACES it every beat",
      "coders          = EXCLUDED.coders" in topo and "narrow_coders_block(payload.get(\"coders\"))" in topo)
mig = _ROOT / "migrations/v259_bastion_coders_block.sql"
check("migration v259 adds the column, idempotently",
      mig.exists() and "ADD COLUMN IF NOT EXISTS coders JSONB" in mig.read_text())

print()
print("== 6. place() and the setting obey the organisation ==")
_saved = (cp.org_section, cp.read_setting, cp.paired_desktops, cp.vm_online, cp.repo_machine_of)
state = {"org": (None, ""), "stored": AUTO, "desks": [], "repo": ""}


async def _stored():
    return state["stored"]


async def _desks(pool, eid):
    return state["desks"]


async def _repo(pool, pid):
    return state["repo"]

try:
    cp.org_section = lambda: state["org"]
    cp.read_setting = _stored
    cp.paired_desktops = _desks
    cp.vm_online = lambda: True
    cp.repo_machine_of = _repo
    state.update(org=({"allow": ["vm", "machine:build-box"]}, ""),
                 desks=[Desktop("desk-a", offers_coders=True, free_runs=5),
                        Desktop("build-box", offers_coders=True, free_runs=1)], repo="desk-a")
    p = run(cp.place(None, 1))
    check("a machine the organisation does not allow is never chosen, even holding the repo",
          p.place == VM and [m for _pl, m in p.alternates] == ["build-box"]
          and "does not allow coding runs on desk-a" in p.why, str(p))
    p = run(cp.place(None, 1, pinned="machine:desk-a"))
    check("a request for it is overridden and says the organisation does not allow it",
          p.overridden == "machine:desk-a" and "your organisation's policy does not allow that" in p.why
          and p.decided_by == "org", str(p))
    state.update(org=({"place": "vm"}, ""), stored=DESKTOP)
    p = run(cp.place(None, 1))
    check("the organisation's place over the person's pin, and the why says so",
          p.place == VM and p.decided_by == "org" and not p.alternates
          and "Your organisation's policy keeps coding runs on this Host's machine" in p.why, str(p))
    state.update(org=(None, ""), stored="machine:build-box")
    p = run(cp.place(None, 1))
    check("the person's pin to one machine is obeyed", p.machine == "build-box"
          and p.decided_by == "person", str(p))
finally:
    cp.org_section, cp.read_setting, cp.paired_desktops, cp.vm_online, cp.repo_machine_of = _saved

from fastapi import HTTPException  # noqa: E402
from server.network import harness_state as _hs  # noqa: E402
from server.routes import inference as _inf  # noqa: E402
stored: list = []


async def _store(v):
    stored.append(v)
    return True


async def _no_report(*a, **k):
    return None

_saved_r = (_hs.set_coding_place, _inf._report_config_change_to_central, cp.org_section)
try:
    _hs.set_coding_place = _store
    _inf._report_config_change_to_central = _no_report

    async def _set(v):
        out = await _inf.set_coding_place(_inf.SetCodingPlace(place=v))
        await asyncio.sleep(0)
        return out

    cp.org_section = lambda: (None, "")
    out = run(_set("Machine:build-box"))
    check("PUT stores a pin to one machine", stored[-1] == "machine:build-box"
          and out["coding_place"] == "machine:build-box", str((stored, out)))
    try:
        run(_set("machine: "))
        check("a pin with no machine name is refused", False, "stored")
    except HTTPException as e:
        check("a pin with no machine name is refused (400)", e.status_code == 400)
    cp.org_section = lambda: ({"place": "vm"}, "")
    try:
        run(_set(DESKTOP))
        check("a place the organisation fixed cannot be changed", False, "stored")
    except HTTPException as e:
        check("a place the organisation fixed cannot be changed (409), in plain words",
              e.status_code == 409 and "Your organisation's policy sets where coding runs go" in e.detail,
              str(e.detail))
    cp.org_section = lambda: ({"allow": ["vm"]}, "")
    try:
        run(_set("machine:desk-a"))
        check("a place the organisation does not allow is refused", False, "stored")
    except HTTPException as e:
        check("a place the organisation does not allow is refused (409)",
              e.status_code == 409 and "does not allow coding runs on desk-a" in e.detail, str(e.detail))
    n = len(stored)
    run(_set(VM))
    check("...and one it allows is stored", len(stored) == n + 1 and stored[-1] == VM)
finally:
    _hs.set_coding_place, _inf._report_config_change_to_central, cp.org_section = _saved_r

print()
print("== 7. coder-mode verbs on a paired machine ==")
from server.network import nac_harness as nh  # noqa: E402
from server.network import nac_mgmt  # noqa: E402

IMG = "git.example/privatae-harness/harness-codex@sha256:" + "a" * 64
UP = dict(run_id="run-0001-abc", engine="codex", image=IMG, uid=10003,
          creds_dir="/home/privatae/.codex", creds={"auth.json": "{}"},
          control_cap="c" * 40, max_minutes=60)
csr = nh.coder_spec_refusal
check("a well-formed run-up passes the machine's own checks", csr("run-up", **UP) == "")
for k, v, want in (("run_id", "UP", "run_id"), ("engine", "vscode", "engine"),
                   ("image", IMG.replace("codex", "kimi"), "image"),
                   ("image", "docker.io/library/ubuntu:latest", "image"),
                   ("uid", 0, "uid"), ("creds_dir", "/root/.codex", "creds_dir"),
                   ("creds", {"../x": "y"}, "creds"), ("control_cap", "short", "control_cap"),
                   ("max_minutes", 5000, "max_minutes")):
    bad = dict(UP, **{k: v})
    check(f"run-up with a bad {k} is refused before it leaves", want in csr("run-up", **bad),
          csr("run-up", **bad))
check("run-status needs nothing", csr("run-status") == "")
check("an unknown verb is refused", "coder_op" in csr("run-away"))


class _CPool:
    def __init__(self, caps=("coders",), paired=True, quarantined=(), suspended=(), named=1):
        self.caps, self.paired = list(caps), paired
        self.quarantined, self.suspended = set(quarantined), set(suspended)
        self.named = named   # live pairings of this Host reporting the name
        self.audit, self.sql = [], []

    async def fetchval(self, sql, *args):
        self.sql.append((sql, args))
        if "count(" in sql and "network_bastion_heartbeat" in sql:
            return self.named
        return None

    async def fetchrow(self, sql, *args):
        self.sql.append((sql, args))
        if "network_bastion_heartbeat" in sql:
            return {"token_id": 42, "capabilities": json.dumps(self.caps)} if self.paired else None
        return None

    async def fetch(self, sql, *args):
        if "nac_bastion_quarantine" in sql:
            return [{"server": s} for s in self.quarantined]
        if "nac_bastion_suspend" in sql:
            return [{"server": s} for s in self.suspended]
        return []

    async def execute(self, sql, *args):
        if "nac_mgmt_audit" in sql:
            self.audit.append(args)


class _Relay:
    def __init__(self, answer, workers=1):
        self.answer, self.workers, self.sent = answer, workers, []

    def worker_count(self, token_id, lane="harness"):
        return self.workers

    async def dispatch(self, token_id, spec, timeout):
        self.sent.append((token_id, spec, timeout))
        return self.answer


def _err(coro):
    try:
        run(coro)
    except nac_mgmt.MgmtError as e:
        return e
    return None

_saved_relay = nh.get_harness_relay
try:
    relay = _Relay((json.dumps({"ok": True, "started": True, "run_id": UP["run_id"]}).encode(), b"", 0))
    nh.get_harness_relay = lambda: relay
    pool = _CPool()
    out = run(nh.run_coder_op(pool, 7, "desk-a", "run-up", **UP))
    tid, spec, _t = relay.sent[-1]
    check("run-up goes to the machine's own worker as mode 'coder', with the run's fields",
          tid == 42 and spec["mode"] == "coder" and spec["coder_op"] == "run-up"
          and spec["engine"] == "codex" and spec["control_cap"] == UP["control_cap"]
          and out["exit"] == 0 and out["result"]["started"] is True, str(spec))
    check("...looked up among THIS Host's live pairings only",
          any("t.entity_id = $2" in s and "revoked_at IS NULL" in s and a[1] == 7 for s, a in pool.sql))
    check("...and audited", pool.audit[-1][2:] == ("harness:coder", "run-up", 0), str(pool.audit))
    relay.answer = (json.dumps({"ok": True, "started": False, "reason": "full"}).encode(), b"", 0)
    out = run(nh.run_coder_op(pool, 7, "desk-a", "run-up", **UP))
    check("a 'full' answer is room, returned for the caller to move on, audited as full",
          out["result"]["reason"] == "full" and pool.audit[-1][3] == "run-up-full", str(pool.audit[-1]))
    e = _err(nh.run_coder_op(_CPool(caps=["observe"]), 7, "desk-a", "run-up", **UP))
    check("a machine that does not offer coding runs to this Host is refused (403)",
          e is not None and e.status == 403 and "does not offer coding runs" in e.detail)
    e = _err(nh.run_coder_op(_CPool(paired=False), 7, "desk-a", "run-up", **UP))
    check("a machine not paired to this Host is refused (404)", e is not None and e.status == 404)
    e = _err(nh.run_coder_op(_CPool(quarantined=["desk-a"]), 7, "desk-a", "run-up", **UP))
    check("a quarantined machine is refused a run-up", e is not None and e.status == 403
          and "quarantined" in e.detail)
    e = _err(nh.run_coder_op(_CPool(suspended=["desk-a"]), 7, "desk-a", "run-up", **UP))
    check("a suspended one too", e is not None and e.status == 403 and "suspended" in e.detail)
    n = len(relay.sent)
    two = _CPool(named=2)
    e = _err(nh.run_coder_op(two, 7, "desk-a", "run-up", **UP))
    check("two live pairings of this Host reporting the name: refused (409), nothing sent, audited",
          e is not None and e.status == 409 and "more than one machine" in e.detail
          and len(relay.sent) == n and two.audit and two.audit[-1][3] == "denied-name-ambiguous",
          f"{getattr(e, 'detail', e)} {two.audit}")
    check("...counted among THIS Host's live pairings in the online window, in any case",
          any("count(" in s and "lower(h.hostname) = lower($1)" in s and "t.entity_id = $2" in s
              and "revoked_at IS NULL" in s and "last_seen_at >" in s and a[1] == 7
              for s, a in two.sql), str(two.sql))
    e = _err(nh.run_coder_op(_CPool(), 7, "desk-a", "run-up", **dict(UP, engine="vscode")))
    check("a bad shape is refused (400) before anything is sent", e is not None and e.status == 400)
    relay.answer = (json.dumps({"ok": True, "runs": []}).encode(), b"", 0)
    n = len(relay.sent)
    out = run(nh.run_coder_op(_CPool(caps=["observe"]), 7, "desk-a", "run-status"))
    check("run-status reads even where no run-up would be offered",
          len(relay.sent) == n + 1 and relay.sent[-1][1]["coder_op"] == "run-status")
    relay.workers = 0
    e = _err(nh.run_coder_op(_CPool(), 7, "desk-a", "run-down", run_id=UP["run_id"]))
    check("no worker connected: 502", e is not None and e.status == 502)
finally:
    nh.get_harness_relay = _saved_relay

print()
print("== 8. an unreadable suspend list holds every machine ==")
from server.network import nac_stepup, session_lane, nac_dcn  # noqa: E402
# Read through getattr so each check below reports on a tree without them.
_unknown = getattr(nac_mgmt, "suspended_unknown", lambda s: False)
_SU = getattr(nac_mgmt, "SuspendUnreadable", None)


class _SPool(_CPool):
    """A pool whose suspend table cannot be read; nothing else is suspended
    or quarantined."""

    async def fetch(self, sql, *args):
        if "nac_bastion_suspend" in sql:
            raise RuntimeError('relation "nac_bastion_suspend" does not exist')
        return await super().fetch(sql, *args)


susp = run(nac_mgmt.load_suspended_servers(_SPool()))
check("load_suspended_servers fails closed: every server is in it, it lists none",
      "any-box" in susp and bool(susp) and sorted(susp) == []
      and _unknown(susp), repr(susp))
check("...and a readable empty one holds nobody",
      "any-box" not in run(nac_mgmt.load_suspended_servers(_CPool()))
      and not _unknown(set()))
_saved_g = (nac_mgmt.load_mgmt_grants, nac_stepup.entity_verify_pubkey, nh.get_harness_relay)


async def _allow_all(*a, **k):
    return [{"server": "*", "ops": [nac_mgmt.HARNESS_RUN_OP, "image:*", "uptime",
                                    session_lane.SESSION_ROOT_OP]}]


async def _no_key(*a, **k):
    return None

try:
    nac_mgmt.load_mgmt_grants = _allow_all
    nac_stepup.entity_verify_pubkey = _no_key
    relay = _Relay((json.dumps({"ok": True, "started": True}).encode(), b"", 0))
    nh.get_harness_relay = lambda: relay
    sp = _SPool()
    e = _err(nh.run_coder_op(sp, 7, "desk-a", "run-up", **UP))
    check("run_coder_op: a run-up is refused (403) when the suspend list cannot be read",
          e is not None and e.status == 403 and "could not be read" in e.detail and not relay.sent,
          f"{getattr(e, 'detail', e)} sent={len(relay.sent)}")
    check("...and the refusal is audited",
          bool(sp.audit) and sp.audit[-1][2:] == ("harness:coder", "denied-held", 126), str(sp.audit))
    from mastercode.runtime.tools import OPERATOR_ENTITY_ID as _OP  # noqa: E402
    sp = _SPool()
    try:
        out = run(nh.run_harness_op(sp, _OP, "desk-a", "h1", image="my/agent:1", mode="echo",
                                    prompt="hi"))
    except Exception as _e:  # noqa: BLE001 — past the gate, the fakes end it
        out = {"passed_the_gate": repr(_e)}
    check("run_harness_op: refused (exit 126), nothing sent, when the suspend list cannot be read",
          out.get("exit") == 126 and "could not be read" in out.get("log", "") and not relay.sent,
          str(out))
    check("...and audited", bool(sp.audit) and sp.audit[-1][2] == nac_mgmt.HARNESS_RUN_OP
          and sp.audit[-1][4] == 126, str(sp.audit))
    ok, why, decision = run(nac_mgmt.gate_op(_SPool(), 7, "desk-a", "uptime"))
    check("the mgmt gate (run_mgmt_op, context extraction) refuses too, by that reason",
          not ok and "could not be read" in why and decision == "denied-pod", str((ok, why, decision)))
    sp = _SPool()
    grant, why = run(session_lane.host_gate(sp, 7, "desk-a", session_lane.SESSION_ROOT_OP))
    check("a shell's host gate refuses too, audited",
          grant is None and "could not be read" in (why or "") and sp.audit, str((grant, why)))
    if _SU is None:
        check("a store on a machine is refused too (SuspendUnreadable exists)", False)
    else:
        ok, why = nac_dcn.dcn_decision({"terms": {"server": "desk-a", "mask": ["read"]}}, "read",
                                       _SU(), set())
        check("a store on a machine is refused too", not ok and "could not be read" in why, why)
        ok, _why = nac_dcn.dcn_decision({"terms": {"bucket": "b1", "mask": ["read"]}}, "read",
                                        _SU(), set())
        check("...a store on no machine is not a machine's hold", ok)
finally:
    nac_mgmt.load_mgmt_grants, nac_stepup.entity_verify_pubkey, nh.get_harness_relay = _saved_g

class _SDeskPool(_Pool):
    async def fetch(self, sql, *args):
        if "nac_bastion_suspend" in sql:
            raise RuntimeError("relation does not exist")
        return await super().fetch(sql, *args)

got = [_rp(d, start_refusal="") for d in run(cp.paired_desktops(_SDeskPool([desk("desk-a")]), 1))]
check("placement: every machine is held when the suspend list cannot be read",
      got and all("could not be read" in d.usable_why() for d in got), str(got))
check("...so nothing is placed on one", cp.choose(vm_online=True, desktops=got, setting=DESKTOP).place == "")

from server.network import machine_map as _mm  # noqa: E402
_words = nac_mgmt.gate_refusal_words(
    "laptop", "computer:tree", getattr(nac_mgmt, "SUSPEND_UNREADABLE_WORDS", "the suspend list"))
check("a refusal for an unreadable suspend list reads as held, never as a grant to draft",
      _mm.refusal("computer:tree", _words)["state"] == "held", str(_mm.refusal("computer:tree", _words)))
src = (_ROOT / "server/routes/network.py").read_text()
check("the NAC listing says the suspend list is unknown rather than empty",
      '"suspended_unknown": nac_mgmt.suspended_unknown(' in src)

print()
print("== 9. the switch for runs on paired machines stays off ==")
# HARD GATE: desktop_start_refusal() may become '' only once a pairing
# is identified by something stable (its pairing id or certificate serial), not
# the name its bastion reports on a beat. Until then any paired machine of the
# person's that reports an allowed machine's name would pass for it. Do not
# change this check to let the switch turn on without that identity.
check("desktop_start_refusal() still refuses (no stable pairing identity yet)",
      bool(cp.desktop_start_refusal()), repr(cp.desktop_start_refusal()))

check("the model's harness tool still refuses mode 'coder' to a Host",
      "not available to this Host" in nh.host_mode_refusal(999999, "coder"))
e = _err(nh.run_harness_op(_CPool(), 999999, "desk-a", "h1", mode="service", service_op="up",
                           service_name="web", image="registry.example/cseries-harness-codex:1",
                           socket="web.sock", data_path="/data", data_uid=1000))
check("...and still refuses a coding harness image as a server",
      e is not None and e.status == 403 and "coding harness images" in e.detail,
      getattr(e, "detail", ""))

done()
