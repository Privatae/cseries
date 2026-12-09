"""Which thread a message belongs to: placed in software, chosen by the Host in
its own turn when that is unclear.

A message that points at a thread (a reply to a mapped message, a mapped
native thread, a command) is routed by the connector route in software. Every
other message comes here, and Circles, the messaging apps and the
Workbench's Index place it by one rule (place, decide; see "One placement for
every surface" below), with no model call:

  - a CLEAR score-based match joins its thread (topic_scores / page_scores,
    then clear_match: a score of at least JOIN_SCORE and a lead of at least
    JOIN_MARGIN over the runner-up), except in Circles, where the message
    stays in the topic the person is in and the match is listed first for
    the Host's pick (Surface.stays);
  - otherwise the message stays where the person is: the Circles topic they
    are in, the thread the chat used last, the page they have open;
  - with nowhere to stay, it starts a new topic, thread or page.
Unless a match settled it, the Host's own turn gets the candidate threads in
its frame, with one tool to move the exchange to one of them or to a thread of
its own (runtime/thread_choice.py, pick_thread).

The pick is visible: a landing that changes the thread writes a marker in the
thread it lands in (a Circles message that stays in its topic writes none), and the Host's move writes another where it moved the exchange, the way adopt
and split leave a line where they moved a conversation.

This module once asked the Host which thread in one short call on its chat
model, before the turn (_ask_host). That call decided which history, thread
preferences, goal and summary the turn read, outside the turn, and its spend
was hidden from the activity feed.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Optional

log = logging.getLogger("privatae.connectors.thread_pick")

# The marker row's source_kind. Its own kind, not split's 'thread_marker':
# that one carries a `marker.thread_id` that thread deletion rewrites, and a
# pick names no thread to move to.
PICK_MARKER_KIND = "connector_pick"
# The Index's marker: the same furniture, from another surface. Left out of a
# conversation's last exchange like the connector's (_NOT_MARKER).
INDEX_PICK_MARKER_KIND = "index_pick"
# Circles as one conversation: the
# marker a topic switch leaves in the topic the message went to. See
# "Circles: one conversation" below.
TOPIC_MARKER_KIND = "topic_pick"
# How many of the Index search's best pages are scored and offered for a
# message typed in the Index: at most this many pages plus the open one, so
# the work is the same at 50 pages or 500. The person can still open any page
# from the Index.
INDEX_PICK_K = 12
# How much of a message the search reads to score threads: where a message
# belongs shows in its opening. The turn always gets the whole message.
INDEX_PICK_MESSAGE_CHARS = 2_000
# What the turn's frame lists when the Host is to pick (runtime/thread_choice):
# the candidates' titles and last exchanges, at most this many tokens and
# thread_choice.CHOICE_MAX candidates.
CHOICE_BUDGET_TOKENS = 2_400

# What the route sends the person when the pick fails. No turn runs.
ASK_WHICH_THREAD = ("Which thread is this for? Send /threads to choose one, "
                    "or /new to start a new one.")

# How much of each side of a thread's last exchange the Host sees.
_EXCHANGE_CHARS = 280
_TITLE_CHARS = 120

PLATFORM_NAMES = {"telegram": "Telegram", "discord": "Discord", "slack": "Slack"}

# How the list marks the conversation the person is in.
_CHAT_CURRENT = "This chat's last messages went here"
_INDEX_CURRENT = "The person has this page open"


@dataclass(frozen=True)
class Candidate:
    """One thread the Host may pick."""
    kind: str                 # "thread" | "project" | "app"
    ref: str                  # thread uuid | project id | "circles"
    title: str
    type_name: Optional[str]
    last_activity: Optional[datetime]
    last_user: str
    last_host: str
    # An archived Workbench page (the Index lists them; a connector never
    # does). Picking one brings it back first.
    archived: bool = False

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.ref}"


@dataclass(frozen=True)
class Pick:
    """The Host's answer. `ok` False means no turn runs; `failure` says why
    (for the log; the person gets ASK_WHICH_THREAD)."""
    ok: bool
    kind: str = ""
    ref: str = ""
    title: str = ""
    new: bool = False
    reason: str = ""
    failure: str = ""


@dataclass(frozen=True)
class Landing:
    kind: str
    ref: str
    title: str
    new: bool
    # The Index's pick only: an archived page brought back in the landing's
    # transaction (land_index_pick).
    restored: bool = False
    # The Index's pick under a request id only: the marker's row id
    # (write_index_marker), for mark_index_send_reattached.
    marker_id: Optional[int] = None


def platform_name(platform: str) -> str:
    p = str(platform or "").strip().lower()
    return PLATFORM_NAMES.get(p, p.capitalize() or "Messaging app")


def _clip(text: Any, n: int) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _when(ts: Optional[datetime]) -> str:
    if ts is None:
        return "no messages yet"
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return "last active " + ts.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# ── the Host's open threads ──────────────────────────────────────────────────

_PROJECT_IS_CONVERSATION = (
    "COALESCE(p.kind, 'project') = 'project' AND p.status <> 'archived' "
    "AND NOT (COALESCE(p.config, '{}'::jsonb) ? 'ticket' "
    "OR COALESCE(p.config, '{}'::jsonb) ? 'support_ticket')")

_NOT_MARKER = ("COALESCE(metadata->>'source_kind', '') NOT IN "
               f"('thread_marker', '{PICK_MARKER_KIND}', '{INDEX_PICK_MARKER_KIND}', "
               f"'{TOPIC_MARKER_KIND}')")

# The newest row of a set as one comparable value: the max of ARRAY[epoch,
# id] is the row `ORDER BY created_at DESC, id DESC` puts first, found by
# the aggregate of the pass that already reads the rows. A DISTINCT ON per
# thread read the whole turn heap once per thread (no index reaches a
# thread's rows): 151 threads over 291,000 turn rows made 155 queries and
# took about 18.5 s per message, measured on the kernel schema.
# Grouped, the list is three passes over the turn rows whatever the thread
# count: 5 queries, about 0.4 s on the same rows.
_NEWEST = "max(ARRAY[extract(epoch FROM created_at)::numeric, id::numeric])"


def _newest_by_role(also: str = "") -> str:
    """The newest person row and the newest Host row of each group, markers
    left out, as `newest_user` / `newest_host` ([epoch, id] or NULL). `also`
    narrows both to what the transcript shows when the group's own WHERE is
    wider than that."""
    cond = _NOT_MARKER + (f" AND {also}" if also else "")
    return (f"{_NEWEST} FILTER (WHERE metadata->>'role' = 'user' AND {cond}) AS newest_user, "
            f"{_NEWEST} FILTER (WHERE metadata->>'role' = 'assistant' AND {cond}) AS newest_host")


def _row_id(newest) -> Optional[int]:
    return int(newest[1]) if newest else None


async def _scopes(pool, entity_id: int) -> list[tuple]:
    """(kind, ref, title, type name, last activity, newest person row id,
    newest Host row id) for every open thread: every open Circles thread and
    every project with a conversation. Unsorted.

    One pass over the turn rows per kind of conversation. The newest
    exchange is read under each conversation's own transcript clause: a
    thread's is shown_where's thread arm with the ref lifted into the GROUP BY, the same
    lift circles_threads._turn_counts_by_thread makes (and the pg gate
    checks it against shown_where thread by thread); a project's is its
    project_id, as the Workbench reads it (routes/brain.py brain_chat)."""
    from mastercode import circles_threads as ct

    # No original conversation: the legacy app:circles
    # scope is never offered; a message lands in a thread or a project.
    out: list = []

    by_thread = {
        str(r["ref"]): r
        for r in await pool.fetch(
            "SELECT metadata->'source_context'->>'ref' AS ref, max(created_at) AS last_activity,"
            f"      {_newest_by_role(ct.NOT_REPLAY_ROW)}"
            "  FROM entity_memory"
            " WHERE entity_id = $1 AND memory_type = 'turn' AND status = 'active'"
            "   AND project_id IS NULL AND metadata->'source_context'->>'kind' = 'thread'"
            " GROUP BY 1", entity_id)
    }
    for r in await pool.fetch(
            "SELECT c.id, c.title, c.created_at, t.name AS type_name"
            "  FROM circles_threads c"
            "  LEFT JOIN turn_types t ON t.id = c.type_id AND t.entity_id = c.entity_id"
            " WHERE c.entity_id = $1 AND c.deleted_at IS NULL AND c.closed_at IS NULL",
            entity_id):
        tid = str(r["id"])
        g = by_thread.get(tid)
        out.append(("thread", tid, r["title"] or "Untitled thread", r["type_name"],
                    (g["last_activity"] if g else None) or r["created_at"],
                    _row_id(g["newest_user"]) if g else None,
                    _row_id(g["newest_host"]) if g else None))

    for r in await pool.fetch(
            "SELECT p.id, p.name, m.last_activity, m.newest_user, m.newest_host"
            "  FROM projects p"
            f"  JOIN ({_PROJECT_TURNS_GROUPED}) m ON m.project_id = p.id"
            f" WHERE p.entity_id = $1 AND {_PROJECT_IS_CONVERSATION}", entity_id):
        out.append(("project", str(r["id"]), f"Project “{r['name']}”", None, r["last_activity"],
                    _row_id(r["newest_user"]), _row_id(r["newest_host"])))
    return out


# Every project's conversation in one grouped pass over the turn rows: when it
# was last active and its newest exchange, read by project_id as the Workbench
# reads a project's thread (routes/brain.py brain_chat). $1 is the entity.
_PROJECT_TURNS_GROUPED = (
    "SELECT project_id, max(created_at) AS last_activity,"
    f"      {_newest_by_role()}"
    "  FROM entity_memory"
    " WHERE entity_id = $1 AND memory_type = 'turn' AND status = 'active'"
    "   AND project_id IS NOT NULL"
    " GROUP BY project_id")


def _page_newest_sql(cond: str = "", at: str = "em.created_at") -> str:
    """A page's newest live turn row (`cond` narrows it) by `at`, then id.
    Read backwards through one of v216's indexes, whose order `at` must be:
    idx_entity_memory_project_turns (created_at) for any row, and
    idx_entity_memory_project_replies (COALESCE(landed_at, created_at)) for
    the Host's replies. A page then costs a few index entries however long
    its conversation is; ordered otherwise, the planner sorts every reply of
    the page. `p` is the page."""
    return ("SELECT em.id, em.created_at FROM entity_memory em"
            " WHERE em.entity_id = $1 AND em.memory_type = 'turn' AND em.project_id = p.id"
            f"   AND em.status = 'active'{cond}"
            f" ORDER BY {at} DESC, em.id DESC LIMIT 1")


# The two sides of a page's last exchange, markers left out: the person's
# newest row (as _newest_by_role reads it for the grouped passes), and the
# Host's last landed reply (as the projects list reads it, _PAGE_MARKS_JOINS).
_PERSON_ROW = f" AND em.metadata->>'role' = 'user' AND {_NOT_MARKER}"
_HOST_ROW = f" AND em.metadata->>'role' = 'assistant' AND {_NOT_MARKER}"
_REPLY_AT = "COALESCE(em.landed_at, em.created_at)"


def _index_pages_sql() -> str:
    """The listed pages' rows: name, status, newest turn and the newest row
    of each side of the exchange. $1 entity, $2 project ids."""
    from server.routes.projects import _PROJECTS_ONLY_SQL

    return ("SELECT p.id, p.name, p.status, t.created_at AS last_activity,"
            "       u.id AS newest_user, h.id AS newest_host"
            "  FROM projects p"
            f"  LEFT JOIN LATERAL ({_page_newest_sql()}) t ON true"
            f"  LEFT JOIN LATERAL ({_page_newest_sql(_PERSON_ROW)}) u ON true"
            f"  LEFT JOIN LATERAL ({_page_newest_sql(_HOST_ROW, _REPLY_AT)}) h ON true"
            f" WHERE p.entity_id = $1 AND {_PROJECTS_ONLY_SQL} AND p.id = ANY($2::int[])")


async def _index_scopes(pool, entity_id: int, ids: list[int]) -> list[tuple]:
    """(kind, ref, title, type name, last activity, newest person row id,
    newest Host row id, archived) for each of `ids` that is one of the
    entity's Workbench pages (artifacts and other entities' projects are
    not), open or archived, with a conversation or without one yet, in the
    order of `ids`.

    Ticket projects are pages too: the book shows them, and the Index's
    search ranks them, so the Host may pick what the person sees there. (The
    connector's list leaves them out, _PROJECT_IS_CONVERSATION.)

    Each page's last activity and newest exchange are its own reads
    (_index_pages_sql), never a pass over every turn row of the Host: the
    list is a dozen pages, and its cost must not follow the Host's history."""
    if not ids:
        return []
    rows = await pool.fetch(_index_pages_sql(), entity_id, ids)
    by_id = {int(r["id"]): r for r in rows}
    out: list = []
    for pid in ids:
        r = by_id.get(pid)
        if r is None:
            continue
        out.append(("project", str(pid), r["name"], None, r["last_activity"],
                    r["newest_user"], r["newest_host"], r["status"] == "archived"))
    return out


async def _contents(pool, entity_id: int, ids: list[int]) -> dict[int, str]:
    """The text of the given rows, in one primary-key read."""
    if not ids:
        return {}
    rows = await pool.fetch(
        "SELECT id, content FROM entity_memory WHERE entity_id = $1 AND id = ANY($2::int[])",
        entity_id, ids)
    return {int(r["id"]): r["content"] for r in rows}


def _sort_key(scope) -> tuple:
    last = scope[4]
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (last is not None, last or datetime.min.replace(tzinfo=timezone.utc))


def _block(c: Candidate, current: bool, current_note: str = _CHAT_CURRENT) -> str:
    head = f"[{c.key}] {c.title}"
    if c.type_name:
        head += f" (type: {c.type_name})"
    if c.archived:
        head += " (archived)"
    head += f", {_when(c.last_activity)}"
    if current:
        head += f". {current_note}"
    lines = [head]
    if c.last_user:
        lines.append(f"  They said: {c.last_user}")
    if c.last_host:
        lines.append(f"  You said: {c.last_host}")
    return "\n".join(lines)


async def _fit(pool, entity_id: int, scopes: list[tuple], *, budget_tokens: int,
               current: Optional[tuple[str, str]], current_note: str) -> list[Candidate]:
    """`scopes` (sorted, newest first) as Candidates with their last
    exchange, as many as fit in `budget_tokens`; the current one is always
    kept, whatever the budget. A scope's eighth field, when it has one, says
    the page is archived."""
    from mastercode.context_budget import est_tokens

    text = await _contents(pool, entity_id, [i for s in scopes for i in s[5:7] if i is not None])
    cur_key = f"{current[0]}:{current[1]}" if current else None
    out: list[Candidate] = []
    used = 0
    for s in scopes:
        kind, ref, title, type_name, last, user_id, host_id = s[:7]
        is_current = f"{kind}:{ref}" == cur_key
        user = _clip(text.get(user_id), _EXCHANGE_CHARS) if user_id else ""
        host = _clip(text.get(host_id), _EXCHANGE_CHARS) if host_id else ""
        cand = Candidate(kind, ref, _clip(title, _TITLE_CHARS), type_name, last, user, host,
                         bool(s[7]) if len(s) > 7 else False)
        cost = est_tokens(_block(cand, is_current, current_note)) + 1
        if used + cost > budget_tokens and not is_current:
            continue
        out.append(cand)
        used += cost
    return out


async def list_candidates(pool, entity_id: int, *, budget_tokens: int,
                          current: Optional[tuple[str, str]] = None) -> list[Candidate]:
    """The open threads the Host is shown, newest first, as many as fit in
    `budget_tokens`. The thread this chat used last is always in the list
    while it is open, whatever the budget."""
    scopes = sorted(await _scopes(pool, entity_id), key=_sort_key, reverse=True)
    return await _fit(pool, entity_id, scopes, budget_tokens=budget_tokens, current=current,
                      current_note=_CHAT_CURRENT)


async def list_index_candidates(pool, entity_id: int, pages: list, *, budget_tokens: int,
                                current: Optional[tuple[str, str]] = None) -> list[Candidate]:
    """The pages the Host is shown for a message typed in the Index: the
    first INDEX_PICK_K of `pages` (project ids, best first: the Index's own
    search for the message, routes/workbench_index.py), then the page the
    person has open when it is not among them, each with its last exchange,
    as many as fit in `budget_tokens`. The open page is always kept, whatever
    the budget. An id that is not one of the entity's pages is dropped."""
    ids: list[int] = []
    for pid in list(pages or [])[:INDEX_PICK_K]:
        if int(pid) not in ids:
            ids.append(int(pid))
    if current and current[0] == "project":
        try:
            cur = int(current[1])
        except (TypeError, ValueError):
            cur = None
        if cur is not None and cur not in ids:
            ids.append(cur)
    scopes = await _index_scopes(pool, entity_id, ids)
    return await _fit(pool, entity_id, scopes, budget_tokens=budget_tokens, current=current,
                      current_note=_INDEX_CURRENT)


# ── landing it ───────────────────────────────────────────────────────────────

def marker_text(platform: str, pick: Pick) -> str:
    verb = "started this thread" if pick.new else "picked this thread"
    line = f"{platform_name(platform)} message, {verb}"
    return f"{line}: {pick.reason}" if pick.reason else f"{line}."


async def write_pick_marker(pool, entity_id: int, kind: str, ref: str, text: str, *,
                            platform: str) -> None:
    """The pick, written into the chosen thread as a marker turn the person
    and the Host both read. Stamped like split's marker: no embedding."""
    from mastercode import circles_threads as ct
    from mastercode import memory_engine

    project_id: Optional[int] = None
    md: dict = {"role": "assistant", "source_kind": PICK_MARKER_KIND,
                "connector": {"platform": str(platform or "")}}
    if kind == "thread":
        md["source_context"] = ct.descriptor_for(ref)
    elif kind == "project":
        project_id = int(ref)
        md["source_context"] = memory_engine.derive_source_context("chat", project_id=project_id)
    else:
        # app:circles included: there is no original conversation to mark.
        raise ValueError(f"not a connector thread: {kind}:{ref}")
    await pool.execute(
        "INSERT INTO entity_memory"
        "  (entity_id, content, memory_type, importance, status, source_session,"
        "   project_id, metadata)"
        " VALUES ($1, $2, 'turn', 0.1, 'active', $3, $4, $5::jsonb)",
        entity_id, text, f"connector:{platform}", project_id, json.dumps(md))


class PickGone(ValueError):
    """The thread the Host picked was closed, deleted or archived while it
    was choosing. Nothing was written; the route asks the person, as for a
    failed pick."""


async def _still_open(conn, entity_id: int, kind: str, ref: str) -> bool:
    """True when the picked conversation is still one the list would show,
    read FOR SHARE so a close, delete or archive (each an UPDATE of that
    row) waits for the marker's transaction instead of slipping between the
    check and the write."""
    if kind == "thread":
        return await conn.fetchval(
            "SELECT 1 FROM circles_threads WHERE id = $1::uuid AND entity_id = $2"
            " AND deleted_at IS NULL AND closed_at IS NULL FOR SHARE", ref, entity_id) is not None
    if kind == "project":
        return await conn.fetchval(
            f"SELECT 1 FROM projects p WHERE p.id = $1 AND p.entity_id = $2 AND {_PROJECT_IS_CONVERSATION}"
            " FOR SHARE", int(ref), entity_id) is not None
    return False


async def land_pick(pool, entity_id: int, pick: Pick, *, platform: str) -> Landing:
    """Make the Host's pick real: a new thread is created (a circles_threads
    row, origin 'user', the Host's title), then the marker is written into
    the thread picked. Only an ok Pick may land.

    One transaction: a marker that cannot be written leaves no new thread
    behind, and a thread the person closed or deleted (a project archived)
    during the pick is never landed in (design 4.2: a closed or deleted
    thread is never a landing place). That raises PickGone with nothing
    written."""
    if not pick.ok:
        raise ValueError("a failed pick lands nowhere")
    from mastercode import circles_threads as ct

    kind, ref, title = pick.kind, pick.ref, pick.title
    async with pool.acquire() as conn:
        async with conn.transaction():
            if pick.new:
                row = await ct.create_thread(conn, entity_id, title=pick.title, origin="user")
                kind, ref, title = "thread", str(row["id"]), row.get("title") or pick.title
            elif not await _still_open(conn, entity_id, kind, ref):
                raise PickGone(f"the picked thread is no longer open: {kind}:{ref}")
            await write_pick_marker(conn, entity_id, kind, ref, marker_text(platform, pick), platform=platform)
    return Landing(kind=kind, ref=ref, title=title, new=pick.new)


# ── landing the Index's pick ─────────────────────────────────────────────────

def index_marker_text(pick: Pick) -> str:
    """What the Index's pick writes on the page, in the Host's words."""
    verb = "started this page" if pick.new else "picked this page"
    line = f"Index message, {verb}"
    return f"{line}: {pick.reason}" if pick.reason else f"{line}."


_INDEX_MARKER_SQL = (
    "INSERT INTO entity_memory"
    "  (entity_id, content, memory_type, importance, status, source_session,"
    "   project_id, metadata)"
    " VALUES ($1, $2, 'turn', 0.1, 'active', $3, $4, $5::jsonb)")


async def write_index_marker(conn, entity_id: int, project_id: int, text: str, *,
                             request_id: Optional[str] = None, send: Optional[dict] = None) -> Optional[int]:
    """The Index's pick, written on the page it chose: a marker turn in the
    project's thread, which the Workbench reads by project_id. The same
    furniture as the connector's marker: no embedding, and left out of a page's last exchange
    (_NOT_MARKER).

    `request_id`: the book's id for the message this pick is for, stored as
    metadata.client_id: the key a nudge's user row keeps its sender's id under
    (session.push_nudge), so one index (v218) finds the marker, the user row
    that delivered the words and a nudge row alike; in PII mode its digest,
    under metadata.client_id_digest, as every row keeps it then
    (pii_queue.client_id_digest). `send`: what the answer to that send named,
    kept as metadata.index_send so a retry that finds the marker can give the
    same answer (find_index_send). Returns the marker's id when it is
    written for a request id (mark_index_send_reattached), else None."""
    from mastercode import memory_engine

    md = {"role": "assistant", "source_kind": INDEX_PICK_MARKER_KIND, "app_id": "workbench",
          "source_context": memory_engine.derive_source_context("chat", project_id=project_id)}
    if not request_id:
        await conn.execute(_INDEX_MARKER_SQL, entity_id, text, f"index:{project_id}", project_id, json.dumps(md))
        return None
    from mastercode import pii_queue
    if pii_queue.enabled():
        md[pii_queue.CLIENT_ID_DIGEST_KEY] = pii_queue.client_id_digest(request_id)
    else:
        md["client_id"] = request_id
    md["index_send"] = dict(send or {})
    return await conn.fetchval(_INDEX_MARKER_SQL + " RETURNING id",
                               entity_id, text, f"index:{project_id}", project_id, json.dumps(md))


async def land_index_pick(pool, entity_id: int, pick: Pick, *, new_project, restore=None,
                          request_id: Optional[str] = None, digest: Optional[str] = None) -> Landing:
    """Make the Index's pick real, in one transaction. A new page is a new
    Workbench project: `new_project(conn, title)` inserts it on this
    transaction's connection and returns its row. A page picked from the list
    is read FOR NO KEY UPDATE, so an archive or a delete cannot slip between
    the check and the marker; an archived one is brought back by
    `restore(conn, project_id)` on this transaction's connection (whatever it
    raises, a refusal included, leaves the page archived and nothing
    written). Then the marker is written on the page.

    One transaction, so nothing is left half-done: a page gone meanwhile
    raises PickGone with nothing written, and a marker that cannot be written
    leaves no new project and no restored page behind.

    `request_id` (the book's id for the message) and `digest` (of the words
    under it) go into the marker, in the same transaction as the landing, so
    a send that landed can be told from one that did not by what the database
    holds, whatever became of the process that made it (find_index_send)."""
    if not pick.ok:
        raise ValueError("a failed pick lands nowhere")
    from server.routes.projects import _PROJECTS_ONLY_SQL

    ref = pick.ref
    restored = False
    async with pool.acquire() as conn:
        async with conn.transaction():
            if pick.new:
                row = await new_project(conn, pick.title)
                ref = str(row["id"])
            else:
                status = None
                if pick.kind == "project":
                    status = await conn.fetchval(
                        f"SELECT p.status FROM projects p WHERE p.id = $1 AND p.entity_id = $2"
                        f" AND {_PROJECTS_ONLY_SQL} FOR NO KEY UPDATE", int(ref), entity_id)
                if status is None:
                    raise PickGone(f"the picked page is gone: {pick.kind}:{ref}")
                if status == "archived":
                    if restore is None:
                        raise PickGone(f"the picked page is archived: {pick.kind}:{ref}")
                    await restore(conn, int(ref))
                    restored = True
            send = ({"title": pick.title, "restored": restored, "created": bool(pick.new),
                     "reason": pick.reason, "digest": digest} if request_id else None)
            marker_id = await write_index_marker(conn, entity_id, int(ref), index_marker_text(pick),
                                                 request_id=request_id, send=send)
    return Landing(kind="project", ref=ref, title=pick.title, new=pick.new, restored=restored,
                   marker_id=marker_id)


async def mark_index_send_reattached(pool, marker_id: int) -> None:
    """The send this marker is for attached to the turn already running on
    its page on the same words (turn_registry.start_or_attach, "reattached"):
    the words are that turn's, delivered by it, and no row of this send
    carries the request id. Kept on the marker (index_send.reattached), so a
    retry is answered from it (find_index_send) and never starts the words
    again once that turn is over."""
    await pool.execute(
        "UPDATE entity_memory SET metadata = jsonb_set(metadata, '{index_send,reattached}', 'true'::jsonb)"
        " WHERE id = $1 AND jsonb_typeof(metadata->'index_send') = 'object'", int(marker_id))


def _md(raw) -> dict:
    """A row's metadata as a dict, whether the pool's connection decodes jsonb
    or hands it back as text."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


# The rows that carry a request id. $1 entity, $2 the id (in PII mode its
# digest: pii_queue.client_id_key). A row keeps one id as itself and the ids of
# several messages joined into one turn as a list (session.row_client_id), under
# client_id, or in PII mode their digests under client_id_digest; containment
# of the one id matches either shape (a JSON array contains a string it holds).
# The expression is the one idx_entity_memory_client_id (v218) is on;
# scripts/test_workbench_index_pg.py holds the plan to it.
INDEX_SEND_ROWS_SQL = (
    "SELECT id, project_id, content, metadata FROM entity_memory"
    " WHERE entity_id = $1"
    " AND COALESCE(metadata->'client_id', metadata->'client_id_digest') @> to_jsonb($2::text)"
    " ORDER BY id")


async def _held_for_id(pool, entity_id: int, request_id: str, app_id=None) -> bool:
    """Whether the server holds words the Index's app (`app_id`) sent under
    `request_id` (pending_words: in a running turn, not read yet); another
    app's words under the same id are not the Index's (pending_words
    .sender_of). Never raises: False when unknown."""
    from mastercode.pending_words import sender_of
    try:
        return bool(await pool.fetchval(
            "SELECT 1 FROM pending_words WHERE entity_id = $1 AND client_id = $2"
            " AND client_app = $3 LIMIT 1",
            int(entity_id), request_id, sender_of(app_id)))
    except Exception as e:  # noqa: BLE001
        log.debug("index send: held words not read (non-fatal): %s", e)
        return False


async def find_index_send(pool, entity_id: int, request_id: str,
                          app_id: Optional[str] = None) -> Optional[dict]:
    """The Index send made under `request_id`, as the database holds it, when
    its words were delivered; else None (nothing landed, or the pick landed
    and the words never reached the page: that send runs again).

    The rows carrying the id (metadata.client_id, idx_entity_memory_client_id)
    are the marker land_index_pick wrote and the user row that delivered the
    words: the new turn's own (session.py's turn row) or, when the send went
    into a turn already running, the nudge's row (session.py's drain). The
    latest marker is the one the delivery followed: a send that landed and
    delivered nothing is run again, and its next landing writes another.
    Words a running turn ended without reading went on as the thread's next
    turn, whose user row keeps the id (alone, or in the list of the messages
    joined into it). A send that attached to the turn running on the page on
    the same words wrote no row: its marker says so (index_send.reattached,
    mark_index_send_reattached), and that answers too.

    Returns {project_id, marker (the marker's text), nudge (the words went
    into a running turn), reattached, title, restored, created, reason,
    digest}."""
    from mastercode import pii_queue
    rows = await pool.fetch(INDEX_SEND_ROWS_SQL, entity_id, pii_queue.client_id_key(request_id))
    marker = None
    delivery = None
    for r in rows:
        md = _md(r["metadata"])
        if md.get("source_kind") == INDEX_PICK_MARKER_KIND:
            marker = (r, md)
        elif md.get("role") == "user" and delivery is None:
            delivery = md
    if marker is None:
        return None
    row, md = marker
    send = md.get("index_send") if isinstance(md.get("index_send"), dict) else {}
    reattached = send.get("reattached") is True
    if delivery is None and not reattached:
        # The words went into the turn running on the page and the server
        # holds them (pending_words) until a turn has them, a restart
        # included: delivered as a nudge, so a retry never sends them again.
        if not await _held_for_id(pool, entity_id, request_id, app_id):
            return None
        delivery = {"nudge": True}
    return {"project_id": int(row["project_id"]), "marker": row["content"],
            "nudge": not reattached and (delivery or {}).get("nudge") is True, "reattached": reattached,
            "title": str(send.get("title") or ""),
            "restored": send.get("restored") is True, "created": send.get("created") is True,
            "reason": str(send.get("reason") or ""), "digest": send.get("digest")}


async def mark_index_ids_reattached(pool, entity_id: int, request_ids) -> None:
    """The sends made under `request_ids` (one id, or the ids of several
    messages joined into one turn, session.row_client_id) had their words go
    on as the thread's next turn, and those words were the same words as the
    turn already waiting there, so they attached to it (turn_registry
    ._requeue_undelivered, "reattached"): that turn delivers them, and no row
    of these sends carries their ids. The marker of each id says so, as
    mark_index_send_reattached does for a send that attached itself, so a late
    retry is answered from it (find_index_send) and never starts the words
    again. An id that has no marker changes nothing."""
    from mastercode import pii_queue
    for rid in ([request_ids] if isinstance(request_ids, str) else list(request_ids or [])):
        for r in await pool.fetch(INDEX_SEND_ROWS_SQL, entity_id, pii_queue.client_id_key(rid)):
            if _md(r["metadata"]).get("source_kind") == INDEX_PICK_MARKER_KIND:
                await mark_index_send_reattached(pool, r["id"])


# ── One placement for every surface ──────────────────────────────────────────
#
# Circles, the messaging apps and the Workbench's Index place a message by one
# rule (decide, through place), with no model call:
#   1. A clear match (clear_match over the surface's places: at least
#      JOIN_SCORE, and JOIN_MARGIN over every other place, the one the person
#      was last in included, so a match elsewhere must beat that place's own
#      score) joins its place — except on a surface that `stays` (Circles):
#      there the message stays in the topic the person is in ('kept'), and
#      the match is listed first for the Host's pick, the frame saying it
#      matched clearly. With no topic to stay in (a send whose topic is not
#      looked for) a clear match still joins there.
#   2. Otherwise the message stays where the person was last on the surface,
#      however short or long it is, and whether or not that place has a
#      title yet.
#   3. With nowhere to stay, it starts a new place.
#   4. Unless a match settled it (the place the person was in, or no place to
#      leave), the turn's frame lists the candidates for the Host's pick
#      (runtime/thread_choice): the places that scored first, then the most
#      recently active, at most CHOICE_MAX: first the place a match took the
#      message away from ('joined'), or the match it was kept from ('kept').
# A wrong stay costs one pick_thread call in the Host's turn; a wrong switch
# costs the turn its whole conversation. Short follow-ups ("can you check",
# "all good now") carry no subject of their own for the search to score, so
# they stay where the person is, and no empty topic is made for them.
#
# Two inputs differ by surface: whether a clear match may take the message
# away from where the person was (Surface.stays: not on Circles, step 1), and
# where the person was last (`current`):
#   Circles     the topic the page names, followed to where its conversation
#               went (a fold's merged_into, a move's marker: _followed); else
#               the topic of the person's newest message in the feed
#               (current_topic), however long ago;
#   messaging   the thread the chat's map says it used last
#               (message_map.current_scope);
#   Index       the page the person has open.
# What else differs is where things live (the Surface each passes), never the
# rule:
#   - Circles' places are its topics: the feed shows topics, never a
#     Workbench page (topic_scores reads no project's rows). A closed topic is
#     still a place, since the feed still shows it, and a message from the
#     person that lands in one opens it again. A turn the Host woke for
#     itself (no page, words not the person's) never lands in a closed
#     topic: the person closed it to say they are done with it. The closed
#     topic still counts when the match is judged (so its score never hands
#     the message to an open runner-up), and land_topic refuses it
#     (reopen=False): the message starts a new topic.
#     A new place is an untitled topic the Host names.
#   - The root thread is no place on any surface (_scopes, _topic_thread_sql
#     leave it out). A Circles page in it stays there, the one exception:
#     nothing is ever placed into it (runtime/root_turn).
#   - A messaging app's places are the open threads and the Workbench pages
#     with a conversation (_scopes); a closed thread is none (a closed or
#     deleted thread is never a landing place). A new place is a thread named
#     from the message's first line.
#   - The Index's places are the pages its own search ranks first and the
#     open page, open or archived (pick_pages: at most INDEX_PICK_K, so the
#     work is the same at 50 pages or 500); a landing on an archived page
#     restores it, and the Host's list leaves archived pages out, since a move
#     at the turn's end restores none. A new place is a new page named from
#     the message, never a Circles topic.
# The marker a landing writes is each surface's own furniture too: Circles
# marks a change of topic (land_topic), a messaging app a thread made for the
# message (land_pick), the Index every landing (land_index_pick: its request
# id rides on it).

TOPIC_RELATED_MAX = 5

# How a place is scored for a message (topic_scores, page_scores): the best
# of its turn rows among the search's hits (memory_retrieval.recall_memories
# over turn rows, the search `recall` and the pre-fire use). A row the lexical
# arm found scores 1.0: its query is plainto_tsquery, which needs EVERY content
# word of the message in that one row. A row only the semantic arm found
# scores its cosine relevance. Nothing else: rank alone is not evidence of a
# match.
#
# JOIN_SCORE: recall's own floor (memory_retrieval.RELEVANCE_FLOOR = 0.3) is
# where a semantic hit stops being noise, i.e. "may be relevant". Joining a
# place loads its whole history into the turn, which needs far more than
# "may be relevant", so the bar is twice that floor. JOIN_MARGIN: two places
# whose best rows are within 0.1 cosine of each other are the same broad area
# to the embedder, and the message is not clearly about either; it then stays
# where the person was. Neither number is measured on picks yet; a replay of
# real picks would measure them, and they are the two to move.
JOIN_SCORE = 0.6
JOIN_MARGIN = 0.1

_TOPIC_CURRENT = "The person's last messages were in this topic"


def _topic_key(kind: str, ref: str) -> str:
    return f"{kind}:{ref}"


def _current_key(current_thread_id: Optional[str]) -> str:
    """The list key of a topic: a thread's, or "" for none. There is no
    original conversation to stand in for a missing one."""
    from mastercode import circles_threads as ct
    tid = ct.canonical_id(current_thread_id)
    return _topic_key("thread", tid) if tid else ""


def _hit_strength(h: dict) -> float:
    if "lexical" in (h.get("matched") or []) or h.get("lex_rank") is not None:
        return 1.0
    try:
        return float(h.get("relevance") or 0.0)
    except (TypeError, ValueError):
        return 0.0


async def topic_scores(pool, entity_id: int, message: str) -> list[tuple[str, float]]:
    """Every topic the search finds for `message`, as (list key, score), best
    first (the scoring is described at JOIN_SCORE). A search that cannot run
    finds nothing: the message then stays where the person was."""
    from mastercode.memory_retrieval import recall_memories

    text = str(message or "").strip()
    if not text:
        return []
    try:
        out = await recall_memories(pool, entity_id, text[:INDEX_PICK_MESSAGE_CHARS],
                                    limit=60, memory_types=["turn"])
    except Exception as e:  # noqa: BLE001 — no evidence, no join
        log.info("topic search unavailable (entity %s): %s", entity_id, e)
        return []
    best: dict[str, float] = {}
    for h in out.get("hits") or []:
        if h.get("project_id") is not None:
            continue
        md = _md(h.get("metadata"))
        if md.get("source_kind") in (TOPIC_MARKER_KIND, PICK_MARKER_KIND, "thread_marker"):
            continue
        kind, ref = h.get("sctx_kind"), h.get("sctx_ref")
        if not kind:
            sc = md.get("source_context") or {}
            kind, ref = sc.get("kind"), sc.get("ref")
        # Only topics score. The legacy app:circles scope (the old original
        # conversation) is no topic: a message is never joined to it.
        if kind == "thread" and ref:
            key = _topic_key("thread", str(ref))
        else:
            continue
        best[key] = max(best.get(key, 0.0), _hit_strength(h))
    return sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))


async def page_scores(pool, entity_id: int, message: str,
                      pages: Optional[list] = None) -> list[tuple[str, float]]:
    """Every Workbench page the search finds for `message`, as
    ("project:<id>", score), best first: the best of its turn rows among the
    hits, scored as topic_scores scores a topic (a lexical hit 1.0, else its
    cosine). `pages`: only these project ids (the Index's own list), and the
    search reads only their turn rows (recall_memories page_ids), so its cost
    follows the list, never the Host's whole memory. A search that cannot run
    finds nothing."""
    from mastercode.memory_retrieval import recall_memories

    text = str(message or "").strip()
    allowed = {int(p) for p in pages} if pages is not None else None
    if not text or allowed == set():
        return []
    try:
        out = await recall_memories(pool, entity_id, text[:INDEX_PICK_MESSAGE_CHARS],
                                    limit=60, memory_types=["turn"],
                                    page_ids=sorted(allowed) if allowed is not None else None)
    except Exception as e:  # noqa: BLE001 — no evidence, no join
        log.info("page search unavailable (entity %s): %s", entity_id, e)
        return []
    best: dict[str, float] = {}
    for h in out.get("hits") or []:
        pid = h.get("project_id")
        if pid is None or (allowed is not None and int(pid) not in allowed):
            continue
        md = _md(h.get("metadata"))
        if md.get("source_kind") in (INDEX_PICK_MARKER_KIND, PICK_MARKER_KIND, "thread_marker"):
            continue
        key = f"project:{int(pid)}"
        best[key] = max(best.get(key, 0.0), _hit_strength(h))
    return sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))


def clear_match(scores: list[tuple[str, float]], live: Optional[set] = None) -> Optional[str]:
    """The one place the message clearly belongs to, or None: the best score
    at least JOIN_SCORE and at least JOIN_MARGIN over the runner-up. `live`:
    the keys a message may land in (a deleted or root thread's rows are
    not). With the place the person was in among `live`, a match elsewhere
    must beat that place's own score by JOIN_MARGIN."""
    if live is not None:
        scores = [kv for kv in scores if kv[0] in live]
    if not scores:
        return None
    top_key, top = scores[0]
    second = scores[1][1] if len(scores) > 1 else 0.0
    if top >= JOIN_SCORE and top - second >= JOIN_MARGIN:
        return top_key
    return None


# ── the rule ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Decision:
    """Where the rule puts a message (decide). `key`: the place it goes, None
    for a new one the surface makes. `basis`: why, in the frame's words
    (thread_choice.render_block): 'joined' (a clear match took it away from
    the place the person was in), 'matched' (a clear match settled it: that
    place, or none to leave), 'kept' (a surface that `stays` kept it in the
    place the person was in although another matched clearly; that one is
    listed first), 'stayed' (the place the person was in, nothing else
    matching clearly), 'new' (nowhere to stay). `current`: the place
    the person was in, when it is one of the surface's places. `offer`: the
    keys the frame lists, in order (() when settled)."""
    key: Optional[str]
    basis: str
    current: Optional[str] = None
    offer: tuple = ()


def decide(scores: list[tuple[str, float]], places: dict, current: Optional[str], *,
           offerable=None, stays: bool = False) -> Decision:
    """The rule (this section's comment) on any surface, with no reads:
    `scores` (key, score) best first, `places` the surface's places by key
    (scope tuples, as _fit reads them), `current` the key of where the
    person was last, `offerable` which places the Host's list may name (all
    when None). `stays` (Surface.stays): a match never takes the message
    away from the place the person is in ('kept'); it is listed first for
    the Host's pick instead."""
    from mastercode.runtime.thread_choice import CHOICE_MAX
    live = set(places)
    cur = current if current in live else None
    join = clear_match(scores, live)
    if join and (cur is None or join == cur):
        return Decision(key=join, basis="matched", current=cur)
    if join and not stays:
        key, basis = join, "joined"
    elif join:
        # cur is not None here: with nowhere to stay, the match settled it.
        key, basis = cur, "kept"
    elif cur is not None:
        key, basis = cur, "stayed"
    else:
        key, basis = None, "new"
    ok = offerable or (lambda _scope: True)
    # 'joined' lists the place it left first; 'kept' the place that matched,
    # since the frame says the first one listed is the match.
    first = cur if basis == "joined" else join if basis == "kept" else None
    keys: list[str] = [first] if first is not None and ok(places[first]) else []
    scored = [k for k, sc in scores if k in live and sc > 0]
    # Newest first; a tie keeps the surface's own order of its places.
    recent = sorted(places, key=lambda k: _sort_key(places[k]), reverse=True)
    for k in scored + recent:
        if k != key and k not in keys and ok(places[k]):
            keys.append(k)
    return Decision(key=key, basis=basis, current=cur, offer=tuple(keys[:CHOICE_MAX]))


@dataclass(frozen=True)
class Surface:
    """Where a surface's messages live (the section's comment): `places`
    (pool, entity_id, message) -> {key: scope tuple}, the places a message
    may land in; `scores` (pool, entity_id, message, places) -> [(key,
    score)], best first; `offerable` (scope) -> bool, which of them the
    Host's list may name; `current_note`, how the list marks the place the
    person was in."""
    name: str
    places: Any
    scores: Any
    offerable: Any = None
    current_note: str = _CHAT_CURRENT
    # The message stays in the place the person is in, however well another
    # place matches (decide's `stays`). Circles: the person is IN a topic,
    # as in any messaging app, and a word-for-word hit in an old topic
    # ("take care of that for me") would move them out of it
    # mid-conversation. A messaging app's one chat and the Index's send box
    # route by match on purpose, so they keep it off.
    stays: bool = False


@dataclass(frozen=True)
class Placed:
    """What place found: the rule's `decision`, the surface's `places` by
    key, the `scores` it decided on, and the `choice` the turn's frame lists
    (candidate_dicts)."""
    decision: Decision
    places: dict
    scores: list
    choice: list


async def place(pool, entity_id: int, surface: Surface, message: str,
                current: Optional[str]) -> Placed:
    """The one placement every surface makes. `current` is the key of where
    the person was last; with `surface.stays` the rule's only other
    per-surface input. Reads only; the surface lands the decision in its own
    way (land_topic, land_pick, land_index_pick)."""
    places = await surface.places(pool, entity_id, message)
    scores = await surface.scores(pool, entity_id, message, places)
    d = decide(scores, places, current, offerable=surface.offerable, stays=surface.stays)
    return Placed(d, places, scores,
                  await offer_dicts(pool, entity_id, d, places, current_note=surface.current_note))


async def offer_dicts(pool, entity_id: int, d: Decision, places: dict, *,
                      current_note: str = _CHAT_CURRENT) -> list[dict]:
    """A decision's offer as the frame carries it: each place with its last
    exchange, as many as fit in CHOICE_BUDGET_TOKENS, the place the message
    left always kept, whatever the budget, since the frame says it is
    listed."""
    if not d.offer:
        return []
    kept = d.current if d.current in d.offer else None
    cands = await _fit(pool, entity_id, [places[k] for k in d.offer], budget_tokens=CHOICE_BUDGET_TOKENS,
                       current=tuple(kept.split(":", 1)) if kept else None, current_note=current_note)
    return candidate_dicts(cands, current_key=d.current)


def candidate_dicts(cands: list, *, current_key: Optional[str] = None) -> list[dict]:
    """Candidates as the turn's frame carries them (runtime/thread_choice).
    The place the person was in (`current_key`) is marked current."""
    return [{"kind": c.kind, "ref": c.ref, "title": c.title,
             "last_activity": c.last_activity.isoformat() if c.last_activity else None,
             "last_user": c.last_user, "last_host": c.last_host,
             **({"archived": True} if c.archived else {}),
             **({"current": True} if current_key and c.key == current_key else {})} for c in cands]


# ── Circles' topics ──────────────────────────────────────────────────────────

def _topic_thread_sql(every: bool = False) -> str:
    """The Host's live, non-root threads as topics (among $2, or `every` one):
    title, type, last activity and the newest row of each side, markers left
    out. Each a few index reads (v219's thread indexes, as circles_threads
    .list_threads reads them), so every topic costs what the page's own list
    does. $1 entity."""
    from mastercode import circles_threads as ct

    def newest(role: str) -> str:
        return ("SELECT em.id FROM entity_memory em WHERE " + ct._THREAD_ROWS
                + " AND (em.metadata->'source_context'->>'ref') = c.id::text"
                + f" AND (em.metadata->>'role') = '{role}' AND " + ct._NOT_MARKER
                + " ORDER BY em.created_at DESC, em.id DESC LIMIT 1")
    return (
        "SELECT c.id, c.title, c.closed_at, t.name AS type_name,"
        "       GREATEST(c.created_at, la.at) AS last_activity, u.id AS newest_user, h.id AS newest_host"
        "  FROM circles_threads c"
        "  LEFT JOIN turn_types t ON t.id = c.type_id AND t.entity_id = c.entity_id"
        f" LEFT JOIN LATERAL (SELECT max({ct._LANDED}) AS at FROM entity_memory em WHERE {ct._THREAD_ROWS}"
        "      AND (em.metadata->'source_context'->>'ref') = c.id::text) la ON true"
        f" LEFT JOIN LATERAL ({newest('user')}) u ON true"
        f" LEFT JOIN LATERAL ({newest('assistant')}) h ON true"
        " WHERE c.entity_id = $1 AND c.deleted_at IS NULL"
        "   AND c.builtin_type IS DISTINCT FROM 'root'"
        + ("" if every else "   AND c.id = ANY($2::uuid[])"))


async def _topic_scopes(pool, entity_id: int, keys: Optional[list[str]] = None) -> dict[str, tuple]:
    """Scope tuples (as _fit reads them) for the live topics among `keys`, or
    for every live topic when `keys` is None; a deleted or root thread is
    absent."""
    if keys is None:
        rows = await pool.fetch(_topic_thread_sql(every=True), entity_id)
    else:
        ids = [k.split(":", 1)[1] for k in keys if k.startswith("thread:")]
        rows = await pool.fetch(_topic_thread_sql(), entity_id, ids) if ids else []
    return {_topic_key("thread", str(r["id"])): (
                "thread", str(r["id"]), r["title"] or "Untitled topic", r["type_name"],
                r["last_activity"], r["newest_user"], r["newest_host"]) for r in rows}


async def _circles_places(pool, entity_id: int, _message: str) -> dict:
    return await _topic_scopes(pool, entity_id)


async def _circles_scores(pool, entity_id: int, message: str, _places: dict) -> list:
    return await topic_scores(pool, entity_id, message)


CIRCLES = Surface("circles", places=_circles_places, scores=_circles_scores, current_note=_TOPIC_CURRENT,
                  stays=True)


def _moved_on_sql() -> str:
    """The newest shown row of topic $2: a move marker there means its
    conversation went on elsewhere (a Split's marker.thread_id, the Host's
    move's marker.moved_to). $1 entity."""
    from mastercode import circles_threads as ct
    return ("SELECT em.metadata->>'source_kind' AS kind, em.metadata->'marker' AS marker"
            " FROM entity_memory em WHERE " + ct._THREAD_ROWS
            + " AND (em.metadata->'source_context'->>'ref') = $2"
            + f" ORDER BY {ct._LANDED} DESC, em.id DESC LIMIT 1")


async def _followed(pool, entity_id: int, thread_id: Optional[str]) -> Optional[str]:
    """Where the conversation in `thread_id` is now: the thread itself, the
    thread it was folded into (circles_threads.live_thread_id: a topic made
    for one message and folded into the Host's pick), or the thread a move
    took its last exchange to, when the newest row it shows is that move's
    marker (Circles' page does not follow a move it was not told about, so
    the page keeps naming the topic the exchange left). None when it is gone.
    At most a few hops: a chain that loops ends where it started."""
    from mastercode import circles_threads as ct
    tid = ct.canonical_id(thread_id)
    seen: set = set()
    while tid and tid not in seen and len(seen) < 4:
        seen.add(tid)
        tid = ct.canonical_id(await ct.live_thread_id(pool, entity_id, tid))
        if not tid:
            return None
        row = await pool.fetchrow(_moved_on_sql(), entity_id, tid)
        if row is None or row["kind"] != "thread_marker":
            return tid
        m = _md(row["marker"])
        to = m.get("moved_to") if isinstance(m.get("moved_to"), dict) else {}
        nxt = (str(to.get("ref")) if to.get("kind") == "thread" and to.get("ref")
               else str(m.get("thread_id") or ""))
        if not nxt or ct.canonical_id(nxt) == tid:
            return tid
        tid = ct.canonical_id(nxt)
    return tid


# The person's newest message in a live, open, non-root topic, whichever app
# sent it (a messaging app's thread is a topic of the feed too): per topic its
# newest person row through the thread rows' index (v219), then the newest of
# those. $1 entity.
def _recent_topic_sql() -> str:
    from mastercode import circles_threads as ct
    return ("SELECT c.id::text AS id, u.at FROM circles_threads c"
            f" JOIN LATERAL (SELECT {ct._LANDED} AS at FROM entity_memory em WHERE {ct._THREAD_ROWS}"
            "     AND (em.metadata->'source_context'->>'ref') = c.id::text"
            f"     AND (em.metadata->>'role') = 'user' AND {ct._NOT_MARKER}"
            f"   ORDER BY {ct._LANDED} DESC LIMIT 1) u ON true"
            " WHERE c.entity_id = $1 AND c.deleted_at IS NULL AND c.closed_at IS NULL"
            "   AND c.builtin_type IS DISTINCT FROM 'root'"
            " ORDER BY u.at DESC LIMIT 1")


@dataclass(frozen=True)
class CurrentTopic:
    """The topic the person is in (current_topic): `key` its list key, None
    for none; `source` 'page' (the page named it) or 'recent' (the topic of
    their newest message)."""
    key: Optional[str]
    source: str = ""


async def current_topic(pool, entity_id: int, page_thread_id: Optional[str]) -> CurrentTopic:
    """Circles' "where the person was last" (the rule's one per-surface
    input): the topic the page names, followed to where its conversation
    went (_followed); else the topic of their newest message in the feed
    (not the root thread, not deleted, not closed, not a project), however
    long ago, as a messaging app's chat keeps its last thread."""
    from mastercode import circles_threads as ct
    from mastercode.runtime import root_turn
    if page_thread_id:
        tid = await _followed(pool, entity_id, page_thread_id)
        # Only a live topic of this Host: _followed stops after a few hops
        # and an id it ends on is not checked, so one deleted since (or never
        # this Host's) is no place to stay; the person's newest message then
        # says where they are.
        if (tid and await ct.thread_exists_open(pool, entity_id, tid) is not None
                and not await root_turn.is_root_thread(pool, entity_id, tid)):
            return CurrentTopic(key=_current_key(tid), source="page")
    row = await pool.fetchrow(_recent_topic_sql(), entity_id)
    if row is None:
        return CurrentTopic(key=None)
    return CurrentTopic(key=_current_key(ct.canonical_id(row["id"])), source="recent")


def _day(ts: Optional[datetime]) -> str:
    if ts is None:
        return ""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    ts = ts.astimezone(timezone.utc)
    return f"{ts:%b} {ts.day}"


def topic_marker_text(*, new: bool, title: str, last_activity: Optional[datetime] = None) -> str:
    """The one line a topic switch leaves in the feed: which way the
    placement went, so a wrong one is seen."""
    if new:
        return f"new topic: {title}" if title else "new topic"
    day = _day(last_activity)
    return f"continuing: {title}" + (f", {day}" if day else "")


async def write_topic_marker(conn, entity_id: int, thread_id: Optional[str], text: str,
                             choice: Optional[list] = None, basis: str = "") -> int:
    """The switch, written into the topic the message went to, just before the
    message's own row: a marker turn the person and the Host both read, kept
    out of mining and of a topic's last exchange like the other markers.
    `choice`: the topics the Host may still move the message to in its turn
    (thread_choice), kept on the marker with the placement's `basis` so a
    send that asked for the topic first (POST /topic, then topic_picked)
    finds them (pending_placement)."""
    from mastercode import circles_threads as ct
    md = {"role": "assistant", "source_kind": TOPIC_MARKER_KIND, "app_id": "circles",
          "source_context": ct.descriptor_for(thread_id)}
    if choice:
        md["choice"] = list(choice)
    if basis:
        md["basis"] = basis
    return await conn.fetchval(
        "INSERT INTO entity_memory"
        "  (entity_id, content, memory_type, importance, status, source_session,"
        "   project_id, metadata)"
        " VALUES ($1, $2, 'turn', 0.1, 'active', 'circles:topic', NULL, $3::jsonb)"
        " RETURNING id", entity_id, text, json.dumps(md))


@dataclass(frozen=True)
class TopicLanding:
    """Where a Circles message goes. `marker` is the line written for a
    switch ('' when the message stays in the topic the person was in).
    `picked`: placed by the rule; False only for the root thread, where
    nothing is decided, or when nothing at all could be written (the route
    keeps the message where it was)."""
    thread_id: Optional[str]
    title: str
    new: bool = False
    moved: bool = False
    marker: str = ""
    picked: bool = False
    root: bool = False
    failure: str = ""
    related: tuple = ()
    # The topics the Host may still move the message to in its turn
    # (runtime/thread_choice), as frame candidates; () when a match settled
    # it.
    choice: tuple = ()
    # Why it went where it did (Decision.basis, for the frame's words,
    # thread_choice.render_block), or 'unplaced': a send naming no topic that
    # is not the page's own, where the person's topic was not looked for.
    basis: str = ""


async def land_topic(pool, entity_id: int, pick: Pick, *, current_key: Optional[str],
                     last_activity: Optional[datetime] = None,
                     choice: Optional[list] = None, basis: str = "",
                     reopen: bool = True) -> TopicLanding:
    """Make a topic placement real, in one transaction: a new topic is a new
    circles_threads row with the given title; a closed topic landed in is
    opened again, or with `reopen` False (a turn the Host woke for itself)
    never landed in (PickGone, nothing written); a deleted one is never
    landed in (PickGone, nothing written). The marker is written when the topic changes (`current_key`
    None: the person has no topic yet, so it always is)."""
    if not pick.ok:
        raise ValueError("a failed pick lands nowhere")
    from mastercode import circles_threads as ct

    async with pool.acquire() as conn:
        async with conn.transaction():
            if pick.new:
                row = await ct.create_thread(conn, entity_id, title=pick.title or None, origin="user")
                tid, title = str(row["id"]), row.get("title") or pick.title
            elif pick.kind == "app":
                # No topic is offered as app:circles any more; a pick naming
                # it lands like any gone topic: in a new one.
                raise PickGone("the original conversation is no topic")
            else:
                st = await conn.fetchrow(
                    "SELECT closed_at, builtin_type FROM circles_threads WHERE id = $1::uuid"
                    " AND entity_id = $2 AND deleted_at IS NULL FOR NO KEY UPDATE",
                    pick.ref, entity_id)
                if st is None or st["builtin_type"] is not None:
                    raise PickGone(f"the picked topic is gone: {pick.kind}:{pick.ref}")
                if st["closed_at"] is not None and not reopen:
                    raise PickGone(f"the topic was closed by the person: {pick.kind}:{pick.ref}")
                if st["closed_at"] is not None:
                    await conn.execute(
                        "UPDATE circles_threads SET closed_at = NULL WHERE id = $1::uuid AND entity_id = $2",
                        pick.ref, entity_id)
                tid, title = pick.ref, pick.title
            key = _current_key(tid)
            moved = key != current_key
            marker = ""
            if moved or pick.new:
                marker = topic_marker_text(new=pick.new, title=title, last_activity=last_activity)
                await write_topic_marker(conn, entity_id, tid, marker, choice=choice, basis=basis)
    return TopicLanding(thread_id=tid, title=title, new=pick.new, moved=moved, marker=marker, picked=True,
                        choice=tuple(choice or ()), basis=basis)


async def _related(pool, entity_id: int, scores: list[tuple[str, float]], chosen_key: str) -> tuple:
    """The other topics the search found, best first, as one-line pointers:
    {id, title, last_active}. Never their turns."""
    keys = [k for k, sc in scores if k != chosen_key and sc > 0][:TOPIC_RELATED_MAX * 2]
    if not keys:
        return ()
    scopes = await _topic_scopes(pool, entity_id, keys)
    out = []
    for k in keys:
        s = scopes.get(k)
        if s is None:
            continue
        out.append({"id": s[1], "title": _clip(s[2], _TITLE_CHARS),
                    "last_active": s[4].isoformat() if s[4] else None})
        if len(out) >= TOPIC_RELATED_MAX:
            break
    return tuple(out)


async def pick_topic(pool, entity_id: int, message: str, *, current_thread_id: Optional[str] = None,
                     current_known: bool = True, infer: bool = True) -> TopicLanding:
    """Where a message typed in Circles goes: the one rule (place) over
    Circles' topics. `current_thread_id`: the topic the page says the person
    was last in; `current_known` False: the page names none this visit (a
    blank page, a reload), and the server finds the topic the person is in
    itself (current_topic) unless `infer` is False (a send whose words are
    not the person's own, a carried message: nothing is assumed to
    continue). A page in the root thread stays there. No model call. A
    database error propagates to the route, which keeps the message where it
    was."""
    from mastercode import circles_threads as ct
    from mastercode.runtime import root_turn

    cur = ct.canonical_id(current_thread_id) if current_known else None
    if cur and await root_turn.is_root_thread(pool, entity_id, cur):
        return TopicLanding(thread_id=cur, title=root_turn.ROOT_TITLE, root=True)
    here = (await current_topic(pool, entity_id, cur) if (cur or infer)
            else CurrentTopic(key=None))
    got = await place(pool, entity_id, CIRCLES, message, here.key)
    d, places, scores, cands = got.decision, got.places, got.scores, got.choice
    if d.key is not None and d.key == d.current:
        # It stays: nothing is written, the topic is the one the person is in.
        s = places[d.key]
        return TopicLanding(thread_id=s[1], title=s[2], picked=True, choice=tuple(cands), basis=d.basis,
                            related=await _related(pool, entity_id, scores, d.key))
    if d.key is not None:
        s = places[d.key]
        landing = await land_topic(pool, entity_id, Pick(ok=True, kind="thread", ref=s[1], title=s[2]),
                                   current_key=d.current, last_activity=s[4], choice=cands, basis=d.basis)
        return replace(landing, related=await _related(pool, entity_id, scores, d.key))
    # Nowhere to stay: a topic of its own, untitled until the Host names it.
    # A send whose topic was not looked for says so ('unplaced').
    basis = d.basis if (cur or infer) else "unplaced"
    landing = await land_topic(pool, entity_id, Pick(ok=True, kind="thread", new=True, title=""),
                               current_key=None, choice=cands, basis=basis)
    return replace(landing, related=await _related(pool, entity_id, scores, _current_key(landing.thread_id)))


async def stay_offer(pool, entity_id: int, message: str, thread_id: Optional[str]) -> dict:
    """What a placement that kept `message` in topic `thread_id` leaves for
    the Host's pick, {choice: [...], basis}: a send after POST /topic whose
    placement wrote no marker (it stayed) reads it here, by the same rule
    (place), since a stay keeps nothing in the topic. A match that settled it
    is {choice: [], basis: 'matched'}; a default stay is 'stayed' with the
    candidates, and a stay over a clear match elsewhere 'kept', that match
    first. Reads only."""
    from mastercode import circles_threads as ct
    from mastercode.runtime import root_turn
    tid = ct.canonical_id(thread_id)
    none = {"choice": [], "basis": ""}
    if not tid or await root_turn.is_root_thread(pool, entity_id, tid):
        return none
    key = _current_key(tid)
    got = await place(pool, entity_id, CIRCLES, message, key)
    if got.decision.current != key or got.decision.key != key:
        return none
    return {"choice": got.choice, "basis": got.decision.basis}


async def pending_choice(pool, entity_id: int, thread_id: Optional[str]) -> list[dict]:
    """The candidate topics of pending_placement."""
    return (await pending_placement(pool, entity_id, thread_id))["choice"]


async def pending_placement(pool, entity_id: int, thread_id: Optional[str]) -> dict:
    """What a placement of POST /topic left for the Host's pick on the topic
    it landed in (write_topic_marker `choice` and `basis`), while the person
    has written nothing there since: what a send after POST /topic gives its
    turn, {choice: [...], basis}. Empty when there is none. (A placement that
    stayed in the person's topic writes no marker: stay_offer reads its offer
    again.)"""
    from mastercode import circles_threads as ct
    tid = ct.canonical_id(thread_id)
    if not tid:
        return {"choice": [], "basis": ""}
    row = await pool.fetchrow(
        "SELECT m.metadata->'choice' AS choice, m.metadata->>'basis' AS basis FROM entity_memory m"
        " WHERE m.entity_id = $1 AND m.memory_type = 'turn' AND m.status = 'active'"
        "   AND m.metadata->>'source_kind' = $2"
        "   AND m.metadata->'source_context'->>'kind' = 'thread' AND m.metadata->'source_context'->>'ref' = $3"
        "   AND NOT EXISTS (SELECT 1 FROM entity_memory u WHERE u.entity_id = $1 AND u.memory_type = 'turn'"
        "       AND u.metadata->>'role' = 'user' AND u.metadata->'source_context'->>'ref' = $3"
        "       AND (u.created_at, u.id) > (m.created_at, m.id))"
        " ORDER BY m.id DESC LIMIT 1", entity_id, TOPIC_MARKER_KIND, tid)
    choice = row["choice"] if row is not None else None
    if isinstance(choice, str):
        try:
            choice = json.loads(choice)
        except ValueError:
            choice = None
    return {"choice": list(choice) if isinstance(choice, list) else [],
            "basis": str((row["basis"] if row is not None else "") or "")}


# ── messaging apps ───────────────────────────────────────────────────────────

async def _connector_places(pool, entity_id: int, _message: str) -> dict:
    return {f"{s[0]}:{s[1]}": s for s in await _scopes(pool, entity_id)}


async def _connector_scores(pool, entity_id: int, message: str, _places: dict) -> list:
    return sorted(await topic_scores(pool, entity_id, message) + await page_scores(pool, entity_id, message),
                  key=lambda kv: (-kv[1], kv[0]))


CONNECTOR = Surface("connector", places=_connector_places, scores=_connector_scores, current_note=_CHAT_CURRENT)


@dataclass(frozen=True)
class Placement:
    """Where a messaging app's message goes: (kind, ref) and whether it is a
    new thread made for it, the candidates the Host may move it to in its
    turn (() when settled), and why it went there (Decision.basis)."""
    kind: str
    ref: str
    new: bool
    choice: tuple = ()
    provisional: bool = False
    basis: str = ""


async def place_connector(pool, entity_id: int, *, message: str, platform: str,
                          current: Optional[tuple[str, str]] = None) -> Optional[Placement]:
    """A messaging app's message no reply, platform thread or command placed:
    the one rule (place) over the open threads and pages, `current` the
    thread this chat used last. A new place is a thread made for it. No model
    call. None only when no thread could be written (the route then asks the
    person)."""
    cur_key = f"{current[0]}:{current[1]}" if current else None
    got = await place(pool, entity_id, CONNECTOR, message, cur_key)
    d, cands = got.decision, got.choice
    if d.key is not None:
        kind, _, ref = d.key.partition(":")
        return Placement(kind=kind, ref=ref, new=False, choice=tuple(cands), basis=d.basis)
    named = str(message or "").strip()
    first = named.splitlines()[0] if named else ""
    try:
        landing = await land_pick(pool, entity_id, Pick(ok=True, kind="thread", new=True,
                                                        title=_clip(first, 60) or "New thread"),
                                  platform=platform)
    except PickGone:
        return None
    return Placement(kind=landing.kind, ref=str(landing.ref), new=True, choice=tuple(cands),
                     provisional=True, basis=d.basis)


# ── the Workbench's Index ────────────────────────────────────────────────────

def index_surface(pages: list, current: Optional[str] = None) -> Surface:
    """The Index's places for one message: the first INDEX_PICK_K of `pages`
    (its own search for the message, then the most recently active pages:
    routes/workbench_index.pick_pages) and the open page (`current`, a
    "project:<id>" key), open or archived; an id that is not one of the
    entity's pages is dropped. The Host's list leaves the archived ones out."""
    ids: list[int] = []
    for pid in list(pages or [])[:INDEX_PICK_K]:
        if int(pid) not in ids:
            ids.append(int(pid))
    if current and current.startswith("project:"):
        try:
            cur = int(current.split(":", 1)[1])
        except ValueError:
            cur = None
        if cur is not None and cur not in ids:
            ids.append(cur)

    async def places(pool, entity_id: int, _message: str) -> dict:
        return {f"{s[0]}:{s[1]}": s for s in await _index_scopes(pool, entity_id, ids)}

    async def scores(pool, entity_id: int, message: str, found: dict) -> list:
        return await page_scores(pool, entity_id, message, [int(k.split(":", 1)[1]) for k in found])

    return Surface("index", places=places, scores=scores,
                   offerable=lambda s: not (len(s) > 7 and s[7]), current_note=_INDEX_CURRENT)


async def place_index(pool, entity_id: int, message: str, pages: list, *,
                      current: Optional[str] = None) -> Placed:
    """A message typed in the Index's send mode: the one rule (place) over
    the Index's pages (index_surface), `current` the open page's key. The
    route lands the decision (land_index_pick: a new page when `key` is
    None)."""
    return await place(pool, entity_id, index_surface(pages, current), message, current)


# ── nets ─────────────────────────────────────────────────────────────────────

async def clear_topic_for(pool, entity_id: int, message: str) -> Optional[str]:
    """The live topic `message` clearly belongs to (clear_match over
    topic_scores, the rule's first step), as a thread id, or None. No model
    call: the net under a send that names no thread (brain_service), which
    otherwise starts a topic of its own."""
    scores = await topic_scores(pool, entity_id, message)
    live = set((await _topic_scopes(pool, entity_id, [k for k, _ in scores])).keys())
    join = clear_match(scores, live)
    return join.split(":", 1)[1] if join and join.startswith("thread:") else None


async def related_topics(pool, entity_id: int, message: str, *, thread_id: Optional[str]) -> tuple:
    """The topics the search finds for `message` besides the one it goes to
    (`thread_id`), as one-line pointers: what the turn's frame names when the
    page asked for the topic before sending (routes/circles.py
    `topic_picked`). No model call."""
    return await _related(pool, entity_id, await topic_scores(pool, entity_id, message),
                          _current_key(thread_id))
