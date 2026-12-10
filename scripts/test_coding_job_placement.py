#!/usr/bin/env python3
"""Gate: every coding request is placed before any wake: this Host's machine
or a paired desktop (server/applications/coding_placement.py).

  1. choose(): the person's setting (auto / vm / desktop), which places are
     online, a desktop's room, and where the project's code lives decide the
     place; a pinned place that cannot take the run is a refusal, never a swap.
  2. after_no_room(): a "no room" answer moves the job to the fallback once.
  3. refusal_here(): a desktop placement is refused while no lane can start a
     run there, so a job is never labelled one place and run in another.
  4. The inputs: a paired machine offers coding runs when `coders` is among its
     heartbeat capabilities; this Host cannot start a run there yet; this
     Host's machine is offline only with no local runtime and no platform.
  5. The setting: PUT /api/inference/coding-place stores auto / vm / desktop.
     The person's stored pin wins: a request's own place chooses only under
     auto, and a different one against a pin is ignored and said so.
  6. fan_out asks the placement before the capacity pre-check, records it on
     the manifest and the response, refuses a pinned desktop with its reason
     before any wake, and on "no room" says why no desktop could take it.
  7. The single-build lane refuses a pinned desktop before any wake.

Container-free: no bridge, no pod, no DB.
Run from the repo root:  python3 scripts/test_coding_job_placement.py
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

from server.applications import coding_placement as cp  # noqa: E402
from server.applications.coding_placement import (  # noqa: E402
    DESKTOP, VM, Desktop, after_no_room, choose, refusal_here)

FAILS: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    print(("  ok   " if cond else "  FAIL ") + label
          + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        FAILS.append(label)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# A desktop that can take a run (as it will once the Host can start one), one
# that offers no coding runs, one that is full, and one the Host cannot start
# a run on (today's state for every desktop).
CAN = Desktop("desk-a", offers_coders=True, free_runs=2)
CAN_B = Desktop("desk-b", offers_coders=True, free_runs=5)
NO_CODERS = Desktop("desk-n", offers_coders=False)
FULL = Desktop("desk-f", offers_coders=True, free_runs=0)
NOT_YET = Desktop("desk-a", offers_coders=True, start_refusal=cp.desktop_start_refusal())

print("== 1. choose() ==")
p = choose(vm_online=True, desktops=[], setting="auto")
check("auto, nothing paired: this Host's machine, no fallback",
      p.place == VM and not p.fallback and "always on" in p.why, str(p))
p = choose(vm_online=True, desktops=[CAN, CAN_B], setting="auto")
check("auto, desktops with room: this Host's machine, the roomiest desktop as fallback",
      p.place == VM and p.fallback == DESKTOP and p.fallback_machine == "desk-b", str(p))
p = choose(vm_online=True, desktops=[CAN, CAN_B], repo_machine="desk-a", setting="auto")
check("auto, the repo lives on a desktop that can take it: that desktop, VM as fallback",
      p.place == DESKTOP and p.machine == "desk-a" and p.fallback == VM
      and "where this project's code lives" in p.why, str(p))
p = choose(vm_online=True, desktops=[NOT_YET], repo_machine="desk-a", setting="auto")
check("auto, the repo's desktop cannot take it: this Host's machine, and says why",
      p.place == VM and "cannot start a coding run on a paired desktop" in p.why, str(p))
p = choose(vm_online=True, desktops=[FULL], repo_machine="desk-f", setting="auto")
check("auto, the repo's desktop is full: this Host's machine, and says it is full",
      p.place == VM and "no room" in p.why and not p.fallback, str(p))
p = choose(vm_online=True, desktops=[], repo_machine="desk-a", setting="auto")
check("auto, the repo's desktop is not among the online ones: never claimed unpaired, "
      "since only machines that beat recently are read",
      p.place == VM and "offline or not paired" in p.why, str(p))
p = choose(vm_online=False, desktops=[CAN], setting="auto")
check("auto, no runtime on this Host: a desktop that can take it",
      p.place == DESKTOP and p.machine == "desk-a" and not p.fallback, str(p))
p = choose(vm_online=False, desktops=[NO_CODERS], setting="auto")
check("auto, nowhere: refused with both reasons",
      p.place == "" and "no runtime" in p.why and "does not offer coding runs" in p.why, str(p))
p = choose(vm_online=True, desktops=[CAN], setting="vm")
check("vm pinned: this Host's machine, never a desktop fallback, and no word about desktops",
      p.place == VM and not p.fallback and not p.desktop_note, str(p))
p = choose(vm_online=False, desktops=[CAN], setting="vm")
check("vm pinned, no runtime: refused, not sent to the desktop",
      p.place == "" and "as set" not in p.why and "Set to run on this Host's machine" in p.why, str(p))
p = choose(vm_online=True, desktops=[CAN, CAN_B], repo_machine="desk-a", setting="desktop")
check("desktop pinned: the repo's desktop first; a 'no room' moves to the next desktop, never "
      "to this Host's machine", p.place == DESKTOP and p.machine == "desk-a"
      and p.fallback == DESKTOP and p.fallback_machine == "desk-b"
      and all(pl == DESKTOP for pl, _m in p.alternates), str(p))
p = choose(vm_online=True, desktops=[NOT_YET, NO_CODERS], setting="desktop")
check("desktop pinned, none can take it: refused with the reasons, not run on this Host",
      p.place == "" and "Set to run on a desktop" in p.why
      and "cannot start a coding run" in p.why and "does not offer" in p.why, str(p))
p = choose(vm_online=True, desktops=[], setting="desktop")
check("desktop pinned, nothing paired: says so", p.place == "" and "no desktop is paired" in p.why, str(p))
check("an unknown setting reads as auto", choose(vm_online=True, desktops=[CAN], setting="cloud").setting == "auto")
p = choose(vm_online=True, desktops=[FULL, Desktop("desk-u", offers_coders=True)], setting="desktop")
check("a desktop whose room is unknown is still a place; a full one is not",
      p.place == DESKTOP and p.machine == "desk-u", str(p))
check("the same inputs give the same answer",
      choose(vm_online=True, desktops=[CAN_B, CAN], setting="auto")
      == choose(vm_online=True, desktops=[CAN, CAN_B], setting="auto"))

print()
print("== 2. after_no_room() ==")
p = choose(vm_online=True, desktops=[CAN], setting="auto")
m = after_no_room(p)
check("this Host's machine full: moves to the fallback desktop, and says why",
      m is not None and m.place == DESKTOP and m.machine == "desk-a"
      and "this Host's machine had no room" in m.why, str(m))
check("...once: the moved placement has no fallback of its own", m is not None and after_no_room(m) is None)
p = choose(vm_online=True, desktops=[CAN], repo_machine="desk-a", setting="auto")
m = after_no_room(p)
check("the repo's desktop full: moves to this Host's machine",
      m is not None and m.place == VM and "desk-a had no room" in m.why, str(m))
check("a pinned place has nowhere to move", after_no_room(choose(vm_online=True, desktops=[CAN],
                                                                  setting="vm")) is None)

print()
print("== 3. refusal_here() ==")
check("this Host's machine: runs", refusal_here(choose(vm_online=True, desktops=[], setting="auto")) == "")
check("nowhere: its own reason", refusal_here(choose(vm_online=True, desktops=[], setting="desktop"))
      .startswith("Set to run on a desktop"))
r = refusal_here(choose(vm_online=False, desktops=[CAN], setting="auto"))
check("a desktop placement is refused while no lane starts runs there",
      "cannot start a coding run on desk-a" in r, r)

print()
print("== 4. the inputs ==")


class _Pool:
    def __init__(self, rows):
        self.rows, self.sql = rows, []

    async def fetch(self, sql, *args):
        self.sql.append((sql, args))
        return self.rows


pool = _Pool([{"hostname": "desk-a", "capabilities": ["observe", "coders"]},
              {"hostname": "desk-b", "capabilities": json.dumps(["observe"])},
              {"hostname": "", "capabilities": ["coders"]},
              {"nothing": 1}])
ds = run(cp.paired_desktops(pool, 7))
check("a paired machine offers coding runs when `coders` is among its capabilities",
      [(d.name, d.offers_coders) for d in ds] == [("desk-a", True), ("desk-b", False)], str(ds))
check("...read for this Host only, within the online window",
      pool.sql and pool.sql[0][1][0] == 7 and "revoked_at IS NULL" in pool.sql[0][0]
      and "last_seen_at" in pool.sql[0][0], str(pool.sql))
check("today this Host cannot start a run on any of them",
      all(d.start_refusal and d.usable_why() for d in ds), str(ds))


class _BadPool:
    async def fetch(self, *a):
        raise RuntimeError("down")


check("an unreadable table is no desktops", run(cp.paired_desktops(_BadPool(), 1)) == [])
check("no pool is no desktops", run(cp.paired_desktops(None, 1)) == [])

from server.applications import local_runtime as _lr  # noqa: E402
from server.bridge.no_platform import NoPlatform  # noqa: E402
_saved_lr = (_lr.socket_path, _lr.runtime_client)
try:
    _lr.socket_path = lambda: ""
    _lr.runtime_client = lambda: NoPlatform()
    check("no local runtime and no platform: this Host's machine is offline", cp.vm_online() is False)
    _lr.socket_path = lambda: "/run/x.sock"
    check("a local runtime: online", cp.vm_online() is True)
    _lr.socket_path = lambda: ""
    _lr.runtime_client = lambda: object()
    check("a platform bridge (even reconnecting): online, its wake answers for itself",
          cp.vm_online() is True)
finally:
    _lr.socket_path, _lr.runtime_client = _saved_lr


async def _proj_on(pool_, pid):
    from server.routes.project_forge import Forge
    return Forge("machine", "me/app", machine="desk-a", service="forge") if pid == 5 else Forge("platform", "x/y")

from server.routes import project_forge as _pf  # noqa: E402
_saved_pf = _pf.project_forge
try:
    _pf.project_forge = _proj_on
    check("a project whose code is on a machine names that machine",
          run(cp.repo_machine_of(object(), 5)) == "desk-a")
    check("a project on the Host's forge names none", run(cp.repo_machine_of(object(), 6)) == "")
    check("no project names none", run(cp.repo_machine_of(object(), None)) == "")
finally:
    _pf.project_forge = _saved_pf

print()
print("== 5. the setting ==")
from fastapi import HTTPException  # noqa: E402
from server.network import harness_state as _hs  # noqa: E402
from server.routes import inference as _inf  # noqa: E402
stored: list = []


async def _store(v):
    stored.append(v)
    return True


async def _no_report(*a, **k):
    return None

_saved_hs = (_hs.set_coding_place, _inf._report_config_change_to_central)
try:
    _hs.set_coding_place = _store
    _inf._report_config_change_to_central = _no_report

    async def _set(v):
        out = await _inf.set_coding_place(_inf.SetCodingPlace(place=v))
        await asyncio.sleep(0)
        return out
    out = run(_set("Desktop"))
    check("PUT /coding-place stores a known place, lowercased",
          stored[-1] == "desktop" and out["coding_place"] == "desktop", str((stored, out)))
    out = run(_set(None))
    check("null clears it and reads auto", stored[-1] is None and out["coding_place"] == "auto")
    try:
        run(_set("cloud"))
        check("an unknown place is refused", False, "no HTTPException")
    except HTTPException as e:
        check("an unknown place is refused (400)", e.status_code == 400, str(e.detail))
finally:
    _hs.set_coding_place, _inf._report_config_change_to_central = _saved_hs


async def _params_with(v):
    return {"coding_place": v}

_saved_rp = _hs._read_params
try:
    _hs._read_params = lambda: _params_with("vm")
    check("the stored setting is read back", run(cp.read_setting()) == "vm")
    _hs._read_params = lambda: _params_with("elsewhere")
    check("a stored value that is not a place reads auto", run(cp.read_setting()) == "auto")
finally:
    _hs._read_params = _saved_rp

print()
print("== 6. fan_out places the request before any wake ==")
from server.routes import review  # noqa: E402
from server.routes import harnesses as _hn  # noqa: E402
from server.routes import _preference_profile as _pp  # noqa: E402


class _Operator:
    """harness.capacity with `room` harnesses fitting; records every op."""
    def __init__(self, room):
        self.room, self.calls = room, []

    async def request_full(self, op, params=None):
        self.calls.append((op, params))
        hs = list((params or {}).get("harnesses") or [])
        return {"ok": True, "data": {
            "gated": True, "fits": hs[:self.room],
            "refused": [{"harness": h, "needs_mi": 512} for h in hs[self.room:]],
            "headroom_mi": 0, "remaining_mi": 0, "upgrade_to": None, "pool_add_mi": None,
            "scope": "machine"}}


async def _installed():
    return {"codex", "kimi"}


async def _no_settings():
    return {}


async def _refresh_off():
    return False


async def _bg(**kw):
    return None


inputs = {"vm": True, "desktops": [], "setting": "auto", "repo": ""}


async def _desks(pool_, eid):
    return inputs["desktops"]


async def _setting():
    return inputs["setting"]


async def _repo(pool_, pid):
    return inputs["repo"]

_saved = (review._installed_harnesses, review._coding_harness_settings,
          _hn.harness_validity, _hn.platform_refresh_enabled, _pp.ban_for,
          review._prepare_worktree, review._run_fan_out_background,
          review.SESSIONS_ROOT, review.PROJECTS_ROOT, review._bridge,
          cp.vm_online, cp.paired_desktops, cp.read_setting, cp.repo_machine_of,
          cp.desktop_start_refusal)
with tempfile.TemporaryDirectory() as td:
    try:
        review._installed_harnesses = _installed
        review._coding_harness_settings = _no_settings
        _hn.harness_validity = lambda pid: {"valid": True, "present": True}
        _hn.platform_refresh_enabled = _refresh_off
        _pp.ban_for = lambda c: None
        review._prepare_worktree = lambda parent, vid, seed=False, seed_from=None: Path(td) / "wt" / vid
        review._run_fan_out_background = _bg
        review.SESSIONS_ROOT = Path(td) / "sessions"
        review.PROJECTS_ROOT = Path(td) / "projects"
        review.SESSIONS_ROOT.mkdir()
        review.PROJECTS_ROOT.mkdir()
        cp.vm_online = lambda: inputs["vm"]
        cp.paired_desktops = _desks
        cp.read_setting = _setting
        cp.repo_machine_of = _repo

        op = _Operator(room=2)
        review._bridge = lambda: op
        out = run(review.fan_out(review.FanOutReq(prompt="p", harnesses=["codex", "kimi"])))
        sd = review.SESSIONS_ROOT / out["session_id"]
        man = json.loads((sd / "manifest.json").read_text())
        check("auto: runs on this Host's machine, and the response says where and why",
              (out.get("placement") or {}).get("place") == "vm"
              and (out.get("placement") or {}).get("where") == "this Host's machine", str(out.get("placement")))
        check("...and so does the manifest", (man.get("placement") or {}).get("place") == "vm", str(man.get("placement")))

        def _refused(req):
            before = {x.name for x in review.SESSIONS_ROOT.iterdir()}
            n = len(op.calls)
            try:
                run(review.fan_out(req))
                return None, False, False
            except HTTPException as e:
                return e, len(op.calls) == n, {x.name for x in review.SESSIONS_ROOT.iterdir()} == before

        inputs["desktops"] = [Desktop("desk-a", offers_coders=True,
                                      start_refusal=cp.desktop_start_refusal())]
        e, no_ask, no_session = _refused(review.FanOutReq(prompt="p", harnesses=["codex"], place="desktop"))
        check("a request pinned to a desktop that cannot take it: 409 with the reason",
              e is not None and e.status_code == 409 and "Set to run on a desktop" in str(e.detail)
              and "cannot start a coding run" in str(e.detail), str(e and e.detail))
        check("...before the capacity pre-check, and no session", no_ask and no_session)
        inputs["setting"] = "desktop"
        e, no_ask, _ = _refused(review.FanOutReq(prompt="p", harnesses=["codex"]))
        check("the stored setting pins it the same way", e is not None and e.status_code == 409 and no_ask,
              str(e and e.detail))
        # The person's pin wins: a store-app-style request asking for this
        # Host's machine against a stored "desktop" pin keeps the desktop, so
        # today it is refused with the desktop's reason, never run in the VM.
        e, no_ask, no_session = _refused(review.FanOutReq(prompt="p", harnesses=["codex"],
                                                          place="vm"))
        check("place=vm against a stored desktop pin: the pin holds, refused by the desktop's reason",
              e is not None and e.status_code == 409 and "Set to run on a desktop" in str(e.detail)
              and "cannot start a coding run" in str(e.detail), str(e and e.detail))
        check("...and it says the request's choice was overridden by the person's setting",
              e is not None and "This request asked for this Host's machine; the person's setting "
              "keeps it on a paired desktop." in str(e.detail), str(e and e.detail))
        check("...before the capacity pre-check, and no session", no_ask and no_session)
        inputs["setting"] = "vm"
        out = run(review.fan_out(review.FanOutReq(prompt="p", harnesses=["codex"], place="desktop")))
        check("place=desktop against a stored vm pin: runs on this Host's machine, not refused",
              out["placement"]["place"] == "vm" and out["placement"]["setting"] == "vm"
              and out["placement"]["overridden"] == "desktop", str(out["placement"]))
        check("...and says the request's choice was overridden",
              "This request asked for a paired desktop; the person's setting keeps it on this "
              "Host's machine." in out["placement"]["why"], out["placement"]["why"])
        out = run(review.fan_out(review.FanOutReq(prompt="p", harnesses=["codex"], place="vm")))
        check("a request naming the pinned place itself: no override noted",
              out["placement"]["place"] == "vm" and out["placement"]["overridden"] is None
              and "This request asked" not in out["placement"]["why"], str(out["placement"]))
        inputs["setting"] = "auto"
        out = run(review.fan_out(review.FanOutReq(prompt="p", harnesses=["codex"], place="vm")))
        check("under auto a request's own place chooses",
              out["placement"]["setting"] == "vm" and out["placement"]["overridden"] is None,
              str(out["placement"]))
        _validity_asked: list = []
        _hn.harness_validity = lambda pid: (_validity_asked.append(pid)
                                            or {"valid": True, "present": True})
        e, _, _ = _refused(review.FanOutReq(prompt="p", harnesses=["codex"], place="cloud"))
        _hn.harness_validity = lambda pid: {"valid": True, "present": True}
        check("an unknown place in a request is refused (400)", e is not None and e.status_code == 400,
              str(e and e.detail))
        check("...with the rest of the input, before any credential check or refresh",
              not _validity_asked, str(_validity_asked))

        op.room = 0
        inputs["desktops"] = []
        e, _, _ = _refused(review.FanOutReq(prompt="p", harnesses=["codex", "kimi"]))
        check("no room, and no desktop paired: the capacity sentence alone",
              e is not None and e.status_code == 409 and "desktop" not in str(e.detail),
              str(e and e.detail))
        inputs["desktops"] = [Desktop("desk-a", offers_coders=True,
                                      start_refusal=cp.desktop_start_refusal())]
        e, _, no_session = _refused(review.FanOutReq(prompt="p", harnesses=["codex", "kimi"]))
        check("no room on this Host's machine: 409 that also says why no desktop took it",
              e is not None and e.status_code == 409
              and str(e.detail).startswith("None of the 2 harnesses fit this machine")
              and "No desktop could take them instead: this Host cannot start" in str(e.detail),
              str(e and e.detail))
        check("...and no session", no_session)

        # Once the Host can start a run on a desktop, a full machine moves the
        # job there; until a lane starts it there, the move is refused rather
        # than run here under the desktop's name.
        cp.desktop_start_refusal = lambda: ""
        inputs["desktops"] = [Desktop("desk-a", offers_coders=True, free_runs=1)]
        e, _, no_session = _refused(review.FanOutReq(prompt="p", harnesses=["codex"]))
        check("a no-room move to a desktop no lane can start runs on is refused, not run here",
              e is not None and e.status_code == 409 and "Runs on desk-a" in str(e.detail)
              and "cannot start a coding run on desk-a" in str(e.detail), str(e and e.detail))
        check("...and no session", no_session)
    finally:
        (review._installed_harnesses, review._coding_harness_settings,
         _hn.harness_validity, _hn.platform_refresh_enabled, _pp.ban_for,
         review._prepare_worktree, review._run_fan_out_background,
         review.SESSIONS_ROOT, review.PROJECTS_ROOT, review._bridge,
         cp.vm_online, cp.paired_desktops, cp.read_setting, cp.repo_machine_of,
         cp.desktop_start_refusal) = _saved

print()
print("== 7. the single-build lane places the build before any wake ==")
woke: list = []


async def _resolve(h, model=None):
    return ("codex", None, None)


async def _no_dispatch(*a, **k):
    woke.append(a)
    return {"ok": False, "error": "should not run"}

_saved = (review.resolve_build_target, review._dispatch_to_pod_harness, review.PROJECTS_ROOT,
          cp.vm_online, cp.paired_desktops, cp.read_setting, cp.repo_machine_of)
with tempfile.TemporaryDirectory() as td:
    try:
        review.resolve_build_target = _resolve
        review._dispatch_to_pod_harness = _no_dispatch
        review.PROJECTS_ROOT = Path(td)
        cp.vm_online = lambda: True
        cp.paired_desktops = _desks
        cp.read_setting = _setting
        cp.repo_machine_of = _repo
        inputs.update(setting="desktop", desktops=[], repo="")
        said: list = []

        async def _act(msg):
            said.append(msg)
        out = run(review.run_single_harness_build(project_id=41, prompt="p", on_activity=_act))
        check("a build pinned to a desktop with none paired: refused with the reason",
              out.get("ok") is False and "no desktop is paired" in (out.get("error") or "")
              and (out.get("placement") or {}).get("place") is None, str(out))
        check("...before any wake, and the bench feed says why",
              not woke and any("no build ran" in s for s in said), f"{woke} {said}")
    finally:
        (review.resolve_build_target, review._dispatch_to_pod_harness, review.PROJECTS_ROOT,
         cp.vm_online, cp.paired_desktops, cp.read_setting, cp.repo_machine_of) = _saved

print()
if FAILS:
    print(f"FAILED: {len(FAILS)}")
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print("all coding-placement checks passed")
