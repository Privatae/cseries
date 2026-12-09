"""Where a coding job runs: this Host's own machine, or a desktop paired to it.

Two places can take a coding run:

  vm       this Host's own machine: the containers start through
           local_runtime.runtime_client (the machine's local runtime on a Host
           that has one, the bridge otherwise). Always on while the Host is.
  desktop  a machine of the person's that a bastion pairs to this Host and that
           runs coding runs for it (the bastion's coder mode). It spreads the
           work off the Host's machine, and it is where a repo that lives on
           that machine already is.

choose() decides per request, from:
  * which places are online: this Host's machine when it has a runtime or a
    bridge to start containers through; a desktop when its bastion beat within
    the online window and offered coder runs (`coders` among its heartbeat
    capabilities — the bastion sends it only when it is on, has a runtime,
    and its owner granted this Host coder mode);
  * room: a desktop's free runs when known; this Host's machine's own answer
    comes from the capacity pre-check, and a "no room" answer moves the job to
    the other place (after_no_room);
  * where the repo lives: a project whose code is on one of the person's
    machines (project_forge) favours that machine;
  * the person's setting (Orchestrator -> Coding Engines): auto, this Host's
    machine only, or desktop only. A request may name one for itself only
    while the setting is auto: the person's pin wins (place()).

A desktop is a place only when this Host can start a coding run there
(desktop_start_refusal). It cannot yet: the Host speaks no coder-mode verbs
to a bastion, and a bastion paired over TCP (how a desktop pairs to a Host on
a server) offers no coder runs, because a run's control plane has no way to
reach that Host. Until both exist every job is placed on this Host's machine,
and a request pinned to a desktop is refused with the reason rather than run
somewhere the person did not choose.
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


def desktop_start_refusal() -> str:
    """'' when this Host can start a coding run on a paired desktop; otherwise
    why not, in plain words. The one switch for the desktop half: it turns
    '' when the Host sends the bastion's coder-mode run-up/run-down and reaches
    the run's control plane over the pairing it has."""
    return ("this Host cannot start a coding run on a paired desktop yet, "
            "so coding runs stay on this Host's machine")


def normalize_setting(value) -> str:
    v = str(value or "").strip().lower()
    return v if v in SETTINGS else AUTO


@dataclass(frozen=True)
class Desktop:
    """One paired machine, as placement sees it."""
    name: str
    online: bool = True
    offers_coders: bool = False      # `coders` among its heartbeat capabilities
    free_runs: Optional[int] = None  # runs it can still take now; None = not known
    start_refusal: str = ""          # why this Host cannot start a run there; '' = it can

    def usable_why(self) -> str:
        """'' when a coding run can be placed here now, else why not."""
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
    # The place a request asked for that the person's stored pin overrode
    # ('' = none was overridden); see place().
    overridden: str = ""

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
                "overridden": self.overridden or None}


def _best(usable: list[Desktop], prefer: str = "") -> Optional[Desktop]:
    """The desktop to use: the one holding the repo first, then the most known
    free runs (a known count above an unknown one), then by name so the
    choice is the same for the same inputs."""
    if not usable:
        return None
    for d in usable:
        if prefer and d.name == prefer:
            return d
    return sorted(usable, key=lambda d: (-(d.free_runs if d.free_runs is not None else 0),
                                         d.free_runs is None, d.name))[0]


def _no_desktop_note(desktops: list[Desktop], repo_machine: str) -> str:
    if repo_machine:
        for d in desktops:
            if d.name == repo_machine:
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
           setting: str = AUTO) -> Placement:
    """Where one coding request runs. Pure: no I/O, the same answer for the
    same inputs.

    auto: a desktop that holds the project's repo and can take the run; else
    this Host's machine (always on), with a usable desktop as the fallback for
    a "no room" answer; else a usable desktop; else nowhere.
    vm / desktop: that place only, never the other: a pin is the person's
    choice, so a pinned place that cannot take the run is a refusal."""
    setting = normalize_setting(setting)
    repo_machine = (repo_machine or "").strip()
    usable = [d for d in desktops if not d.usable_why()]
    note = "" if usable else _no_desktop_note(desktops, repo_machine)
    # Beside this Host's machine, a desktop is worth a word only when there is
    # one to speak of: a Host with none paired hears nothing about desktops.
    vm_note = note if (desktops or repo_machine) else ""
    vm_down = "this Host's machine has no runtime to start a coding run in"

    if setting == VM:
        if vm_online:
            return Placement(VM, "Runs on this Host's machine, as set.", setting=setting)
        return Placement("", f"Set to run on this Host's machine, and {vm_down}.",
                         setting=setting)

    if setting == DESKTOP:
        d = _best(usable, repo_machine)
        if d is not None:
            return Placement(DESKTOP, f"Runs on {d.name}, as set.", machine=d.name,
                             setting=setting)
        return Placement("", f"Set to run on a desktop, and none can take it: {note}.",
                         setting=setting, desktop_note=note)

    # auto
    repo_desk = next((d for d in usable if repo_machine and d.name == repo_machine), None)
    if repo_desk is not None:
        return Placement(DESKTOP, f"Runs on {repo_desk.name}, where this project's code lives.",
                         machine=repo_desk.name, fallback=VM if vm_online else "",
                         setting=setting)
    if vm_online:
        other = _best(usable)
        if repo_machine:
            why = (f"Runs on this Host's machine: {note}." if note else
                   "Runs on this Host's machine.")
        else:
            why = "Runs on this Host's machine, which is always on."
        return Placement(VM, why, fallback=DESKTOP if other else "",
                         fallback_machine=other.name if other else "",
                         setting=setting, desktop_note=vm_note)
    d = _best(usable)
    if d is not None:
        return Placement(DESKTOP, f"Runs on {d.name}: {vm_down}.", machine=d.name,
                         setting=setting)
    return Placement("", f"Nowhere can take this coding run: {vm_down}, and {note}.",
                     setting=setting, desktop_note=note)


def after_no_room(p: Placement) -> Optional[Placement]:
    """The placement after the chosen place answered "no room": the fallback,
    or None when there is none (a pinned place has none). Moves once; the new
    placement has no fallback of its own, so a job never bounces back."""
    if not p.fallback:
        return None
    left = p.where()
    if p.fallback == DESKTOP:
        return Placement(DESKTOP, f"Runs on {p.fallback_machine}: {left} had no room for it.",
                         machine=p.fallback_machine, setting=p.setting)
    return Placement(VM, f"Runs on this Host's machine: {left} had no room for it.",
                     setting=p.setting, desktop_note=p.desktop_note)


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


async def paired_desktops(pool, entity_id: int) -> list[Desktop]:
    """Every bastion paired to this Host that beat within the online window,
    with whether it offers coding runs. [] when none or unreadable."""
    if pool is None:
        return []
    from server.network.topology import ONLINE_WINDOW_SECONDS
    try:
        rows = await pool.fetch(
            "SELECT h.hostname, h.capabilities FROM mcp_client_tokens t "
            "JOIN network_bastion_heartbeat h ON h.token_id = t.id "
            "WHERE t.entity_id = $1 AND t.operator_kind = 'bastion' "
            "AND t.revoked_at IS NULL AND h.last_seen_at > now() - make_interval(secs => $2) "
            "ORDER BY h.hostname",
            int(entity_id), float(ONLINE_WINDOW_SECONDS))
    except Exception as exc:  # noqa: BLE001 — no desktops is the safe reading
        log.info("coding placement: paired machines unreadable (%s)", exc)
        return []
    import json
    refusal = desktop_start_refusal()
    out: list[Desktop] = []
    for r in rows or []:
        try:
            caps, name = r["capabilities"], str(r["hostname"] or "").strip()
        except (KeyError, TypeError, IndexError):
            continue
        if isinstance(caps, str):
            try:
                caps = json.loads(caps)
            except ValueError:
                caps = []
        caps = caps if isinstance(caps, list) else []
        if not name:
            continue
        out.append(Desktop(name=name, online=True, offers_coders=CODERS_CAPABILITY in caps,
                           start_refusal=refusal))
    return out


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


async def place(pool, entity_id: int, *, project_id: Optional[int] = None,
                pinned: Optional[str] = None) -> Placement:
    """choose() with its inputs read now. The person's stored pin wins: a
    request's own place (`pinned`) chooses only while the stored setting is
    auto (or unset). Against a stored "vm" or "desktop" a different request
    place is ignored, not refused: the job goes where the person pinned it,
    and `why` says the request's choice was overridden."""
    requested = normalize_setting(pinned)
    stored = await read_setting()
    setting = requested if stored == AUTO else stored
    p = choose(vm_online=vm_online(),
               desktops=await paired_desktops(pool, entity_id),
               repo_machine=await repo_machine_of(pool, project_id),
               setting=setting)
    if stored != AUTO and requested not in (AUTO, stored):
        p = replace(p, overridden=requested,
                    why=f"{p.why} This request asked for {_PLACE_WORDS[requested]}; "
                        f"the person's setting keeps it on {_PLACE_WORDS[stored]}.")
    return p
