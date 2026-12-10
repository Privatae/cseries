"""Where a coding job runs: this Host's own machine, or any machine paired to it.

C-Series acts as a controller: a coding run goes
to this Host's own machine or to any paired machine on the person's network
whose owner turned coder runs on for this Host.

  vm               this Host's own machine: the containers start through
                   local_runtime.runtime_client (the machine's local runtime
                   on a Host that has one, the bridge otherwise). Always on
                   while the Host is.
  desktop          any paired machine that runs coding runs for this Host (the
                   bastion's coder mode). It spreads the work off the Host's
                   machine, and it is where a repo that lives there already is.
  machine:<name>   that one paired machine.

choose() decides per request, from:
  * which places are online: this Host's machine when it has a runtime or a
    bridge to start containers through; a paired machine when its bastion beat
    within the online window and offered coder runs (`coders` among its
    heartbeat capabilities: the bastion sends it only when it is on, has a
    runtime, and its owner granted this Host coder mode);
  * room: a paired machine's free runs, counted from the `coders` block on its
    beat (free_runs_of); this Host's machine's own answer comes from the
    capacity pre-check. A "no room" answer moves the job to the next allowed
    place, in order (after_no_room), never back to one that said no;
  * where the repo lives: a project whose code is on one of the person's
    machines (project_forge) favours that machine;
  * POLICY (policy_for): the person's preference (Orchestrator -> Coding
    Engines, PUT /api/inference/coding-place), with the organisation's policy
    above it (applications/org_policy, section "coding_place"): a place the
    organisation fixes, and the places it allows. A request may name a place
    for itself only while both leave it auto.

This Host's own machine seen through its own bastion (a local install, where
the runtime and the bastion share the machine) is never a paired place: the
bastion's coder mode stays off where the runtime runs, so there the local
place is this Host's machine. Other paired machines still count.

A paired machine is a place only when this Host can start a coding run there
(desktop_start_refusal). It cannot yet: the Host now speaks the coder-mode
verbs (nac_harness.run_coder_op), but a bastion paired over TCP (how a machine
pairs to a C-Series Host) offers no coder runs, because a run's control plane
has no way to reach that Host, and the Host has no relay for one. Until both
exist every job is placed on this Host's machine, and a request pinned to a
paired machine is refused with the reason rather than run somewhere the
person did not choose.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Optional

log = logging.getLogger("cseries.coding_placement")

# The person's setting. Absent or unknown reads as auto. (One tuple, so the
# CI planner does not read "vm" as the repo's vm/ directory.)
SETTINGS = (AUTO, VM, DESKTOP) = ("auto", "vm", "desktop")
SETTING_KEY = "coding_place"

# What a desktop's bastion puts among its heartbeat capabilities when it would
# accept a coding run from this Host (client-go coders.go coderCapability).
CODERS_CAPABILITY = "coders"

VM_WORDS = "this Host's machine"
_PLACE_WORDS = {VM: VM_WORDS, DESKTOP: "a paired desktop"}

# A pin to ONE paired machine: "machine:<its name>" (the name its bastion
# reports, network_bastion_heartbeat.hostname). DESKTOP is "any paired
# machine"; this is "that one". Valid as the person's setting, a request's
# place and an organisation's place or allow entry.
MACHINE_PREFIX = "machine:"
_MACHINE_NAME_MAX = 253


def desktop_start_refusal() -> str:
    """'' when this Host can start a coding run on a paired desktop; otherwise
    why not, in plain words. The one switch for the desktop half: it turns
    '' when the Host sends the bastion's coder-mode run-up/run-down and reaches
    the run's control plane over the pairing it has."""
    return ("this Host cannot start a coding run on a paired desktop yet, "
            "so coding runs stay on this Host's machine")


def _machine_name(raw: str) -> str:
    """The machine name in a "machine:<name>" value, '' when it is not one or
    the name could not be a machine's (empty, too long, spaces or controls)."""
    if not raw.lower().startswith(MACHINE_PREFIX):
        return ""
    name = raw[len(MACHINE_PREFIX):].strip()
    if not name or len(name) > _MACHINE_NAME_MAX or any(c.isspace() or ord(c) < 32 for c in name):
        return ""
    return name


def is_setting(value) -> bool:
    """Whether `value` names a place: auto, this Host's machine, any paired
    machine, or one paired machine by name."""
    v = str(value or "").strip()
    return v.lower() in SETTINGS or bool(_machine_name(v))


def normalize_setting(value) -> str:
    """The setting `value` names, AUTO when it names none. A machine pin keeps
    the machine name as written; only the prefix is lowercased."""
    v = str(value or "").strip()
    if v.lower() in SETTINGS:
        return v.lower()
    name = _machine_name(v)
    return MACHINE_PREFIX + name if name else AUTO


def pinned_machine(setting: str) -> str:
    """The machine a setting pins, '' when it pins none."""
    return _machine_name(setting or "")


def setting_words(setting: str) -> str:
    m = pinned_machine(setting)
    if m:
        return m
    return _PLACE_WORDS.get(setting, "wherever the Host weighs best")


def _same_name(a: str, b: str) -> bool:
    return bool(a) and a.casefold() == (b or "").casefold()


@dataclass(frozen=True)
class Desktop:
    """One paired machine, as placement sees it."""
    name: str
    online: bool = True
    offers_coders: bool = False      # `coders` among its heartbeat capabilities
    free_runs: Optional[int] = None  # runs it can still take now; None = not known
    start_refusal: str = ""          # why this Host cannot start a run there; '' = it can
    # This Host's own machine, seen through its own bastion (a local install):
    # coding runs there go through this Host's runtime instead, and the
    # bastion's coder mode stays off where the runtime runs.
    same_machine: bool = False
    policy_refusal: str = ""         # why policy keeps runs off it; '' = allowed
    # Why the machine is held from coding runs ('' = it is not): quarantined
    # or suspended (run_coder_op refuses a run-up there too), or its name is
    # one more than one live pairing of this Host reports, so the name does
    # not say which machine a run would reach.
    held: str = ""

    def usable_why(self) -> str:
        """'' when a coding run can be placed here now, else why not."""
        if self.same_machine:
            return (f"{self.name} is the machine this Host runs on, so its coding "
                    "runs go through this Host's machine")
        if self.policy_refusal:
            return self.policy_refusal
        if self.held:
            return self.held
        if not self.online:
            return f"{self.name} is offline"
        if not self.offers_coders:
            return (f"{self.name} does not offer coding runs to this Host "
                    "(its owner has not turned them on for this Host)")
        if self.start_refusal:
            return self.start_refusal
        if self.free_runs is not None and self.free_runs < 1:
            return f"{self.name} has no room for another coding run right now"
        return ""


@dataclass(frozen=True)
class Placement:
    place: str                 # VM, DESKTOP, or '' (nowhere)
    why: str                   # one plain sentence: where, and why there
    machine: str = ""          # the desktop's name when place is DESKTOP
    fallback: str = ""         # where a "no room" answer moves the job ('' = nowhere)
    fallback_machine: str = ""
    setting: str = AUTO
    # Why no desktop could take the job, for the sentence a refusal shows.
    desktop_note: str = ""
    # The place a request asked for that the person's stored pin, or the
    # organisation's policy, overrode ('' = none was overridden); see place().
    overridden: str = ""
    # Every place a "no room" answer moves the job to, in order: (place,
    # machine) pairs. The first is `fallback`/`fallback_machine`.
    alternates: tuple = ()
    # Who decided the setting this placement obeyed: "org", "person" or
    # "default" (nobody set one); see policy_for().
    decided_by: str = "default"

    def where(self) -> str:
        if self.place == DESKTOP:
            return self.machine
        if self.place == VM:
            return VM_WORDS
        return ""

    def describe(self) -> dict:
        return {"place": self.place or None, "where": self.where() or None,
                "machine": self.machine or None, "why": self.why,
                "fallback": self.fallback or None, "setting": self.setting,
                "overridden": self.overridden or None,
                "next": [m or VM_WORDS for _p, m in self.alternates],
                "decided_by": self.decided_by}


def _with_alternates(p: Placement, alts: list) -> Placement:
    alts = tuple(alts)
    first = alts[0] if alts else ("", "")
    return replace(p, alternates=alts, fallback=first[0], fallback_machine=first[1])


def _ranked(usable: list[Desktop], prefer: str = "") -> list[Desktop]:
    """Usable desktops best first: the one holding the repo, then the most known
    free runs (a known count above an unknown one), then by name so the order
    is the same for the same inputs."""
    return sorted(usable, key=lambda d: (not _same_name(prefer, d.name),
                                         -(d.free_runs if d.free_runs is not None else 0),
                                         d.free_runs is None, d.name.casefold()))


def _best(usable: list[Desktop], prefer: str = "") -> Optional[Desktop]:
    r = _ranked(usable, prefer)
    return r[0] if r else None


def _no_desktop_note(desktops: list[Desktop], repo_machine: str) -> str:
    if repo_machine:
        for d in desktops:
            if _same_name(d.name, repo_machine):
                why = d.usable_why()
                if why:
                    return why
        # paired_desktops() lists only machines that beat within the online
        # window, so one missing from it may be paired and offline.
        return (f"{repo_machine}, where this project's code lives, is offline "
                "or not paired to this Host")
    reasons = [d.usable_why() for d in desktops if d.usable_why()]
    if not desktops:
        return "no desktop is paired to this Host"
    # One reason that holds for all of them reads once.
    if len(set(reasons)) == 1:
        return reasons[0]
    return "; ".join(reasons)


def choose(*, vm_online: bool, desktops: list[Desktop], repo_machine: str = "",
           setting: str = AUTO, vm_refusal: str = "") -> Placement:
    """Where one coding request runs. Pure: no I/O, the same answer for the
    same inputs.

    auto: a desktop that holds the project's repo and can take the run; else
    this Host's machine (always on), with every usable desktop after it for
    a "no room" answer; else the usable desktops, roomiest first; else nowhere.
    vm / desktop / machine:<name>: that place only, never another: a pin is
    the person's (or the organisation's) choice, so a pinned place that cannot
    take the run is a refusal. `desktop` moves between paired machines on "no
    room", never to this Host's machine.

    `vm_refusal` is why policy keeps runs off this Host's machine ('' = it
    may take them); a desktop's own policy refusal rides on the Desktop."""
    setting = normalize_setting(setting)
    repo_machine = (repo_machine or "").strip()
    usable = [d for d in desktops if not d.usable_why()]
    note = "" if usable else _no_desktop_note(desktops, repo_machine)
    # Why the repo's own machine cannot take it, even when another can.
    repo_note = ("" if not repo_machine or any(_same_name(d.name, repo_machine) for d in usable)
                 else _no_desktop_note(desktops, repo_machine))
    # Beside this Host's machine, a desktop is worth a word only when there is
    # one to speak of: a Host with none paired hears nothing about desktops.
    vm_note = note if (desktops or repo_machine) else ""
    vm_ok = vm_online and not vm_refusal
    vm_down = vm_refusal or "this Host's machine has no runtime to start a coding run in"
    machine = pinned_machine(setting)

    if setting == VM:
        if vm_ok:
            return Placement(VM, "Runs on this Host's machine, as set.", setting=setting)
        return Placement("", f"Set to run on this Host's machine, and {vm_down}.",
                         setting=setting)

    if machine:
        d = next((d for d in usable if _same_name(d.name, machine)), None)
        if d is not None:
            return Placement(DESKTOP, f"Runs on {d.name}, as set.", machine=d.name,
                             setting=setting)
        known = next((d for d in desktops if _same_name(d.name, machine)), None)
        why = known.usable_why() if known else f"{machine} is offline or not paired to this Host"
        return Placement("", f"Set to run on {machine}, and it cannot take it: {why}.",
                         setting=setting, desktop_note=why)

    if setting == DESKTOP:
        ranked = _ranked(usable, repo_machine)
        if ranked:
            d = ranked[0]
            return _with_alternates(
                Placement(DESKTOP, f"Runs on {d.name}, as set.", machine=d.name, setting=setting),
                [(DESKTOP, o.name) for o in ranked[1:]])
        return Placement("", f"Set to run on a desktop, and none can take it: {note}.",
                         setting=setting, desktop_note=note)

    # auto
    ranked = _ranked(usable, repo_machine)
    repo_desk = ranked[0] if ranked and _same_name(ranked[0].name, repo_machine) else None
    if repo_desk is not None:
        alts = ([(VM, "")] if vm_ok else []) + [(DESKTOP, o.name) for o in ranked[1:]]
        return _with_alternates(
            Placement(DESKTOP, f"Runs on {repo_desk.name}, where this project's code lives.",
                      machine=repo_desk.name, setting=setting), alts)
    if vm_ok:
        if repo_machine:
            why = (f"Runs on this Host's machine: {repo_note}." if repo_note else
                   "Runs on this Host's machine.")
        else:
            why = "Runs on this Host's machine, which is always on."
        return _with_alternates(Placement(VM, why, setting=setting, desktop_note=vm_note),
                                [(DESKTOP, o.name) for o in ranked])
    if ranked:
        d = ranked[0]
        return _with_alternates(
            Placement(DESKTOP, f"Runs on {d.name}: {vm_down}.", machine=d.name, setting=setting),
            [(DESKTOP, o.name) for o in ranked[1:]])
    return Placement("", f"Nowhere can take this coding run: {vm_down}, and {note}.",
                     setting=setting, desktop_note=note)


def after_no_room(p: Placement) -> Optional[Placement]:
    """The placement after the chosen place answered "no room": the next place
    in its alternates, or None when there is none (a place pinned to one
    machine, or to this Host's machine, has none). Each move uses one up, so a
    job never bounces back to a place that already said no."""
    if not p.alternates:
        return None
    left = p.where()
    (place, machine), rest = p.alternates[0], list(p.alternates[1:])
    if place == DESKTOP:
        nxt = Placement(DESKTOP, f"Runs on {machine}: {left} had no room for it.",
                        machine=machine, setting=p.setting, decided_by=p.decided_by)
    else:
        nxt = Placement(VM, f"Runs on this Host's machine: {left} had no room for it.",
                        setting=p.setting, desktop_note=p.desktop_note,
                        decided_by=p.decided_by)
    return _with_alternates(nxt, rest)


def refusal_here(p: Placement) -> str:
    """'' when the lanes can start this placement's runs, which today means
    on this Host's machine (the lanes start containers through
    local_runtime.runtime_client); else the refusal's words. A desktop
    placement is refused here until a lane can start a run there, so a job is
    never labelled with one place and run in another."""
    if p.place == VM:
        return ""
    if not p.place:
        return p.why
    return f"{p.why} This Host cannot start a coding run on {p.machine} yet."


# ── what the decision reads ──────────────────────────────────────────────────

def vm_online() -> bool:
    """Whether this Host has a place to start containers. False only when it
    certainly has none: no local runtime on its machine and no platform
    either (a standalone Host's bridge is NoPlatform, which sends nothing). A
    bridge that is reconnecting, or a channel this cannot read, counts as
    there: its wake answers for itself, as it did before placement existed."""
    try:
        from server.applications import local_runtime
        if local_runtime.socket_path():
            return True
        bc = local_runtime.runtime_client()
        from server.bridge.no_platform import NoPlatform
    except Exception:  # noqa: BLE001 — unknown is not "certainly none"
        return True
    return not isinstance(bc, NoPlatform)


_CODERS_INT_KEYS = ("max", "running", "running_mine", "grant_max", "mem_per_run_mb",
                    "mem_total_mb", "mem_avail_mb", "mem_budget_mb", "cpus")
_CODERS_INT_MAX = 1 << 31


def narrow_coders_block(v) -> Optional[dict]:
    """The `coders` block of a beat, as the heartbeat writer stores it: the
    whole-number counts it names (a negative, fractional, boolean or huge one
    is dropped), cpus_per_run, the engines as short names, and the runtime
    and arch words. None when the beat carries no block (the machine offers
    no coding runs to this Host now) or it is not an object."""
    if not isinstance(v, dict):
        return None
    out: dict = {}
    for k in _CODERS_INT_KEYS:
        n = v.get(k)
        if isinstance(n, int) and not isinstance(n, bool) and 0 <= n < _CODERS_INT_MAX:
            out[k] = n
    c = v.get("cpus_per_run")
    if isinstance(c, (int, float)) and not isinstance(c, bool) and 0 < c < 1024:
        out["cpus_per_run"] = float(c)
    eng = v.get("engines")
    if isinstance(eng, list):
        out["engines"] = [e for e in eng if isinstance(e, str) and 0 < len(e) <= 32][:32]
    for k in ("runtime", "arch"):
        w = v.get(k)
        if isinstance(w, str) and 0 < len(w) <= 32:
            out[k] = w
    return out


def free_runs_of(block) -> Optional[int]:
    """How many more coding runs a paired machine can take now, from the
    `coders` block its bastion puts on every beat (client-go coders.go
    coderHeartbeat): the smallest of its own run limit, this Host's grant
    limit and what its memory budget still holds beside the runs it has.
    None when the block is absent or says too little to count; the machine's
    run-up answers "full" for itself either way."""
    if not isinstance(block, dict):
        return None

    def num(k):
        v = block.get(k)
        return v if isinstance(v, int) and not isinstance(v, bool) else None

    left: list[int] = []
    mx, running = num("max"), num("running")
    if mx is not None and running is not None:
        left.append(mx - running)
    gmax, mine = num("grant_max"), num("running_mine")
    if gmax is not None and mine is not None:
        left.append(gmax - mine)
    per, budget = num("mem_per_run_mb"), num("mem_budget_mb")
    if per and per > 0 and budget is not None and running is not None:
        left.append((budget - running * per) // per)
    avail = num("mem_avail_mb")
    if per and per > 0 and avail is not None and avail < per:
        left.append(0)
    return max(0, min(left)) if left else None


def _same_machine(transport: str) -> bool:
    """Whether a pairing's bastion runs on this Host's own machine. A unix
    pairing shares the machine's kernel. A TCP pairing does too when this
    Host's pairing doors are published on the machine's loopback only (no
    CSERIES_LANE_HOST: local_bastion.remote_lane), since nothing else can
    reach them. A tunnel pairing (a Host with a platform) never is."""
    t = (transport or "").strip().lower()
    if t == "unix":
        return True
    if t == "tcp":
        try:
            from server.network import local_bastion
            return not local_bastion.remote_lane()
        except Exception:  # noqa: BLE001 — unknown: not this machine
            return False
    return False


async def paired_desktops(pool, entity_id: int) -> list[Desktop]:
    """Every bastion paired to this Host that beat within the online window,
    with whether it offers coding runs, how many more it can take (its
    beat's `coders` block) and whether it is this Host's own machine. []
    when none or unreadable."""
    if pool is None:
        return []
    from server.network.topology import ONLINE_WINDOW_SECONDS
    try:
        rows = await pool.fetch(
            "SELECT h.hostname, h.capabilities, h.coders, t.notes->>'transport' AS transport "
            "FROM mcp_client_tokens t "
            "JOIN network_bastion_heartbeat h ON h.token_id = t.id "
            "WHERE t.entity_id = $1 AND t.operator_kind = 'bastion' "
            "AND t.revoked_at IS NULL AND h.last_seen_at > now() - make_interval(secs => $2) "
            "ORDER BY h.hostname",
            int(entity_id), float(ONLINE_WINDOW_SECONDS))
    except Exception as exc:  # noqa: BLE001 — no desktops is the safe reading
        log.info("coding placement: paired machines unreadable (%s)", exc)
        return []
    import json

    def field(r, k):
        try:
            return r[k]
        except (KeyError, TypeError, IndexError):
            return None

    def decoded(v):
        if isinstance(v, str):
            try:
                return json.loads(v)
            except ValueError:
                return None
        return v

    refusal = desktop_start_refusal()
    held_names = await _held_names(pool)
    rows = [r for r in rows or [] if str(field(r, "hostname") or "").strip()]
    # A name is what the bastion reports on its beat, so two live pairings can
    # report the same one; a pin, an allow-list entry and run_coder_op would
    # then not say which machine a run reaches. Neither is used.
    seen: dict = {}
    for r in rows:
        k = str(field(r, "hostname")).strip().casefold()
        seen[k] = seen.get(k, 0) + 1
    out: list[Desktop] = []
    for r in rows:
        name = str(field(r, "hostname")).strip()
        caps = decoded(field(r, "capabilities"))
        caps = caps if isinstance(caps, list) else []
        if seen[name.casefold()] > 1:
            held = (f"more than one machine paired to this Host reports the name {name}, "
                    "so coding runs go to neither")
        elif held_names is None:
            held = f"which machines are held could not be read, so {name} is held"
        elif name in held_names[0]:
            held = f"{name} is quarantined"
        elif name in held_names[1]:
            from server.network import nac_mgmt
            held = (f"{name} is suspended" if not nac_mgmt.suspended_unknown(held_names[1])
                    else f"{name} is held: {nac_mgmt.SUSPEND_UNREADABLE_WORDS}")
        else:
            held = ""
        out.append(Desktop(name=name, online=True, offers_coders=CODERS_CAPABILITY in caps,
                           free_runs=free_runs_of(decoded(field(r, "coders"))),
                           start_refusal=refusal,
                           same_machine=_same_machine(str(field(r, "transport") or "")),
                           held=held))
    return out


async def _held_names(pool):
    """(quarantined names, suspended names), or None when they cannot be read,
    which holds every machine: placement never offers a machine run_coder_op
    would refuse a run-up on."""
    try:
        from server.network import nac_mgmt
        return await nac_mgmt.load_quarantined(pool), await nac_mgmt.load_suspended_servers(pool)
    except Exception as exc:  # noqa: BLE001 — unknown holds, never releases
        log.info("coding placement: held machines unreadable (%s)", exc)
        return None


async def repo_machine_of(pool, project_id: Optional[int]) -> str:
    """The machine a project's code lives on, '' when it lives on the Host's
    forge, the project is unknown, or the setting does not read."""
    if pool is None or project_id is None:
        return ""
    try:
        from server.routes.project_forge import project_forge
        forge = await project_forge(pool, int(project_id))
    except Exception:  # noqa: BLE001 — unknown reads as "not on a machine"
        return ""
    return forge.machine if forge.on_machine else ""


async def read_setting() -> str:
    from server.network.harness_state import coding_place
    return normalize_setting(await coding_place())


# ── policy: the person's preference, and the organisation's above it ────────
#
# The person's preference is the stored setting (behavioral_params
# coding_place, PUT /api/inference/coding-place). An organisation's policy
# (applications/org_policy, section "coding_place") sits above it:
#
#   {"coding_place": {"place": "<setting>",        fixes the setting; the
#                                                   person's is not used and
#                                                   cannot be changed
#                     "allow": ["<setting>", ...]}} the only places a job may
#                                                   go: "vm" (this Host's
#                                                   machine), "desktop" (any
#                                                   paired machine) or
#                                                   "machine:<name>"
#
# Either key may be left out. A section that is malformed, or a policy file
# that cannot be read, keeps coding runs on this Host's machine: where every
# job ran before placement existed, and the one place that needs nothing the
# organisation may have meant to forbid.

ORG_SECTION = SETTING_KEY
_ORG_WORDS = "your organisation's policy"


@dataclass(frozen=True)
class PlacePolicy:
    setting: str                     # what choose() obeys
    decided_by: str = "default"      # "org", "person", "request" or "default"
    locked: bool = False             # the organisation fixed the setting
    allow_vm: bool = True
    allow_any_machine: bool = True
    allowed_machines: tuple = ()     # names, when not any machine
    note: str = ""                   # why a choice was not used ('' = none)

    def machine_allowed(self, name: str) -> bool:
        return self.allow_any_machine or any(_same_name(name, a) for a in self.allowed_machines)

    def allows(self, setting) -> bool:
        s = normalize_setting(setting)
        if s == AUTO:
            return True
        if s == VM:
            return self.allow_vm
        if s == DESKTOP:
            return self.allow_any_machine or bool(self.allowed_machines)
        return self.machine_allowed(pinned_machine(s))

    def describe(self) -> dict:
        return {"setting": self.setting, "decided_by": self.decided_by,
                "locked": self.locked, "allow_vm": self.allow_vm,
                "allow_any_machine": self.allow_any_machine,
                "allowed_machines": list(self.allowed_machines), "note": self.note or None}


def _org_rules(section, unreadable: str):
    """(place or None, allow list or None, why it is unusable or '')."""
    if unreadable:
        return None, None, unreadable
    if section is None:
        return None, None, ""
    if not isinstance(section, dict) or set(section) - {"place", "allow"}:
        return None, None, "its coding_place section is not one this Host can read"
    org_place = section.get("place")
    if org_place is not None and not is_setting(org_place):
        return None, None, "its coding_place place is not a place"
    allow = section.get("allow")
    if allow is not None:
        if not isinstance(allow, list) or not all(
                is_setting(a) and normalize_setting(a) != AUTO for a in allow):
            return None, None, "its coding_place allow list names something that is not a place"
        allow = [normalize_setting(a) for a in allow]
    return (normalize_setting(org_place) if org_place is not None else None), allow, ""


def policy_for(stored, requested=None, *, org_section=None, org_unreadable: str = "") -> PlacePolicy:
    """The setting a coding request obeys, and who decided it. Pure.

    The organisation's place, when it sets one, is the setting. Otherwise the
    person's stored pin, or while that is auto the request's own place. A
    choice the organisation's allow list does not hold is not used: the
    setting reads auto, among the places it allows, and `note` says so."""
    stored, requested = normalize_setting(stored), normalize_setting(requested)
    org_place, allow, bad = _org_rules(org_section, org_unreadable)
    if bad:
        return PlacePolicy(VM, "org", True, True, False, (),
                           f"{_ORG_WORDS} could not be read ({bad}), so coding runs stay on "
                           "this Host's machine")
    if allow is None:
        base = PlacePolicy(AUTO)
    else:
        named = tuple(pinned_machine(a) for a in allow if pinned_machine(a))
        base = PlacePolicy(AUTO, allow_vm=VM in allow, allow_any_machine=DESKTOP in allow,
                           allowed_machines=named)
    if org_place is not None:
        if not base.allows(org_place):
            return replace(base, setting=VM if base.allow_vm else AUTO, decided_by="org",
                           locked=True, note=f"{_ORG_WORDS} names a place it does not allow")
        note = ""
        if stored != AUTO and stored != org_place:
            note = (f"{_ORG_WORDS} keeps coding runs on {setting_words(org_place)}, "
                    f"not {setting_words(stored)}")
        return replace(base, setting=org_place, decided_by="org", locked=True, note=note)
    if stored != AUTO:
        choice, who = stored, "person"
    elif requested != AUTO:
        choice, who = requested, "request"
    else:
        choice, who = AUTO, "default"
    if not base.allows(choice):
        return replace(base, setting=AUTO, decided_by="org",
                       note=f"{_ORG_WORDS} does not allow coding runs on {setting_words(choice)}, "
                            "so the Host picks among the places it allows")
    return replace(base, setting=choice, decided_by=who)


def org_section():
    """(the organisation's coding_place section, why its file is unreadable)."""
    from server.applications import org_policy
    return org_policy.section(ORG_SECTION), org_policy.unreadable()


async def current_policy(requested=None) -> PlacePolicy:
    sec, bad = org_section()
    return policy_for(await read_setting(), requested, org_section=sec, org_unreadable=bad)


def apply_policy(desktops: list[Desktop], pol: PlacePolicy) -> list[Desktop]:
    """The desktops with the organisation's refusal on each one it does not allow."""
    return [d if pol.machine_allowed(d.name) else
            replace(d, policy_refusal=f"{_ORG_WORDS} does not allow coding runs on {d.name}")
            for d in desktops]


async def place(pool, entity_id: int, *, project_id: Optional[int] = None,
                pinned: Optional[str] = None) -> Placement:
    """choose() with its inputs read now, under policy_for(). The
    organisation's place wins, then the person's stored pin; a request's own
    place (`pinned`) chooses only while both leave it auto. A different
    request place is ignored, not refused: the job goes where the pin says,
    and `why` says the request's choice was overridden and by whom."""
    requested = normalize_setting(pinned)
    stored = await read_setting()
    sec, bad = org_section()
    pol = policy_for(stored, requested, org_section=sec, org_unreadable=bad)
    p = choose(vm_online=vm_online(),
               desktops=apply_policy(await paired_desktops(pool, entity_id), pol),
               repo_machine=await repo_machine_of(pool, project_id),
               setting=pol.setting,
               vm_refusal="" if pol.allow_vm else
               f"{_ORG_WORDS} keeps coding runs off this Host's machine")
    p = replace(p, decided_by=pol.decided_by)
    if requested != AUTO and requested != pol.setting:
        if pol.decided_by != "org":
            whose = f"the person's setting keeps it on {setting_words(pol.setting)}"
        elif pol.setting == AUTO:
            whose = f"{_ORG_WORDS} does not allow that"
        else:
            whose = f"{_ORG_WORDS} keeps it on {setting_words(pol.setting)}"
        p = replace(p, overridden=requested,
                    why=f"{p.why} This request asked for {setting_words(requested)}; {whose}.")
    elif pol.note and pol.decided_by == "org":
        p = replace(p, why=f"{p.why} ({pol.note[0].upper()}{pol.note[1:]}.)")
    return p
