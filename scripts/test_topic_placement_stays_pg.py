#!/usr/bin/env python3
"""Gate: a message stays in the topic the person is in unless another topic
clearly matches it (server/connectors/thread_pick.py "One placement for every
surface": place, decide), against a real kernel schema.

The rule: a message stays where the person is; with nowhere to stay it starts
a new place. A clear match to another place joins it on a messaging app and
in the Workbench Index; in Circles (Surface.stays) it never takes the message
out of the topic the person is in: the message is 'kept' there and the match
is listed first for the Host's pick, and only with no topic to stay in does a
clear match join. Nothing requires the current topic to have a title, and
nothing requires a follow-up to be three words or fewer.

  U. decide, with no reads: a stay, a clear switch (the place it left listed
     first, marked current), the same match on a surface that stays ('kept',
     the match listed first), a match for the current place, a near miss that
     does not beat the current place's own score by JOIN_MARGIN, and a new
     place when there is nowhere to stay; the frame's words for 'kept';
  R. short follow-ups that carry no subject of their own ("everything should
     work on my side now", "could you have a look", "what is going on over
     there") each stay in the topic the page names, titled or untitled, and
     no topic is made for any of them;
  B. a page that names no topic (a reload, a fresh login) continues the topic
     of the person's newest message, and a topic folded into another is
     followed to it;
  K. in Circles a word-for-word match in an old topic keeps the message in
     the topic the person is in, no marker, the match listed first for the
     Host's pick; with no topic to stay in the match joins, with a marker;
     on a messaging app the same match still joins, the thread it left
     listed first;
  N. with no topic at all a message starts one; a send whose topic is not
     looked for (a carried message) starts one too and says so ('unplaced');
  P. a send that asked for its topic first (POST /topic) and stayed reads its
     offer again (stay_offer), since a stay writes no marker;
  O. a message on another subject from a person whose only topic is the one
     they are in stays there with nothing to list, and its turn still has
     pick_thread to give it a topic of its own (Choice.offers_pick);
  F. a page naming a topic whose conversation moved on further than
     _followed follows, to a topic deleted since, continues the topic of the
     person's newest message;
  D. two sends into a topic just made for the first: the second turn's pick
     moves its own exchange and never folds away the topic holding the
     first;
  T. a send that names no thread and lands in Circles (the brain API, a
     forwarded decision, an answer or a woken turn whose room names none;
     brain_service._topic_for_threadless) follows the same rule: a short
     follow-up stays in the topic of the person's newest message, a clear
     match joins (with its marker, a closed topic opened again), a woken
     system turn assumes nothing continues and never opens a topic the
     person closed (a match to one starts a new topic; one closed while
     placing is refused), and with no topic at all a new
     one is titled from the message; the turn's frame names the topic and
     offers the Host the pick a Circles send's turn gets.

Invented words only. A throwaway cseries-postgres (docker, removed
afterwards), or TEST_PG_DSN / PEER_TEST_DSN / TEST_DSN.
"""
import asyncio
import contextlib
import json
import os
import pathlib
import subprocess
import sys
import traceback

ROOT = pathlib.Path(os.environ.get("APP_ROOT") or pathlib.Path(__file__).resolve().parents[1])
for p in (str(ROOT / "brain"), str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

FAILED = 0
E = 1


def check(label, cond, detail=""):
    global FAILED
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  <- {str(detail)[:700]}"))
    if not cond:
        FAILED += 1


def section(name, fn):
    """Run one section; an error in it (a name the module lacks, a database
    error) is that section's failure, never the end of the gate."""
    print(name)
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check(f"{name.split('.')[0]} ran to its end", False, repr(e))


async def asection(name, coro):
    print(name)
    try:
        await coro
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check(f"{name.split('.')[0]} ran to its end", False, repr(e))


from server.connectors import thread_pick as tp  # noqa: E402


# ── U: the rule itself, no reads ───────────────────────────────────────────
def rule():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)

    def scope(ref, mins):
        return ("thread", ref, ref.upper(), None, now - timedelta(minutes=mins), None, None)
    places = {"thread:a": scope("a", 5), "thread:b": scope("b", 15), "thread:c": scope("c", 25)}

    d = tp.decide([], places, "thread:b")
    check("U nothing matches: it stays where the person is, the others offered newest first",
          (d.key, d.basis, list(d.offer)) == ("thread:b", "stayed", ["thread:a", "thread:c"]), d)
    d = tp.decide([("thread:a", 1.0)], places, "thread:b")
    check("U a clear match elsewhere joins it, the place it left listed first",
          (d.key, d.basis, list(d.offer)[:1], d.current) == ("thread:a", "joined", ["thread:b"], "thread:b"), d)
    d = tp.decide([("thread:a", 1.0)], places, "thread:b", stays=True)
    check("U on a surface that stays, the same match keeps it where the person is, the match listed first",
          (d.key, d.basis, list(d.offer)[:1], d.current) == ("thread:b", "kept", ["thread:a"], "thread:b"), d)
    d = tp.decide([("thread:a", 1.0)], places, None, stays=True)
    check("U ...and with nowhere to stay the match settles it there",
          (d.key, d.basis, d.offer) == ("thread:a", "matched", ()), d)
    check("U Circles stays; a messaging app and the Index do not",
          tp.CIRCLES.stays is True and tp.CONNECTOR.stays is False and tp.index_surface([]).stays is False)
    from mastercode.runtime import thread_choice as tc
    block = tc.render_block(tc.from_frame({"thread_choice": tc.frame_value(
        surface="circles", candidates=[{"kind": "thread", "ref": "a", "title": "A"}],
        landed={"kind": "thread", "ref": "b", "title": "B", "provisional": False, "basis": "kept"})}))
    check("U the frame says the message stayed and that the first topic listed matched it clearly",
          block.startswith("Thread choice: this message stayed in 'B'")
          and "The first topic listed matched it clearly" in block, block)
    d = tp.decide([("thread:b", 1.0)], places, "thread:b")
    check("U a clear match for the current place settles it, nothing offered",
          (d.key, d.basis, d.offer) == ("thread:b", "matched", ()), d)
    d = tp.decide([("thread:a", 0.62), ("thread:b", 0.55)], places, "thread:b")
    check("U a match elsewhere must beat the current place's own score by JOIN_MARGIN",
          (d.key, d.basis) == ("thread:b", "stayed"), d)
    d = tp.decide([], places, None)
    check("U nowhere to stay and no match: a new place, every place offered",
          (d.key, d.basis, list(d.offer)) == (None, "new", ["thread:a", "thread:b", "thread:c"]), d)
    d = tp.decide([], places, "thread:gone")
    check("U a current place that is no longer one of the places is nowhere to stay",
          (d.key, d.basis) == (None, "new"), d)

    def lone(surface, basis, provisional=False):
        return tc.from_frame({"thread_choice": tc.frame_value(
            surface=surface, candidates=[],
            landed={"kind": "thread", "ref": "b", "title": "B", "provisional": provisional, "basis": basis})})
    try:
        stayed = lone("circles", "stayed")
        check("U a stay with nothing else to list still has pick_thread, to give it a place of its own",
              stayed.offers_pick() and "pick_thread(new=true" in tc.render_block(stayed)
              and "close_turn's title" not in tc.render_block(stayed), tc.render_block(stayed))
        check("U ...but a new place made for the message, and the Index, have none with nothing listed",
              not lone("circles", "new", provisional=True).offers_pick()
              and not lone("index", "stayed").offers_pick())
    except AttributeError as e:
        check("U a stay with nothing else to list still has pick_thread", False, repr(e))


section("U. the rule", rule)

SERVER = os.environ.get("TEST_PG_DSN") or os.environ.get("PEER_TEST_DSN") or os.environ.get("TEST_DSN")
if not SERVER and subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
    print("SKIP-LOUD: no test server and docker unavailable — sections R, B, S, N and P need a real database.")
    print("RESULT: ALL PASS" if FAILED == 0 else f"RESULT: {FAILED} FAILED")
    sys.exit(2 if FAILED == 0 else 1)

import asyncpg  # noqa: E402
from kernel_schema import kernel_schema_db, throwaway_server  # noqa: E402
from mastercode import circles_threads as ct  # noqa: E402


async def turn(pool, content, role, *, mins=0, thread=None):
    md = {"role": role, "source_context": ct.descriptor_for(thread), "app_id": "circles"}
    return await pool.fetchval(
        "INSERT INTO entity_memory (entity_id, content, memory_type, status, metadata, created_at)"
        " VALUES ($1, $2, 'turn', 'active', $3::jsonb, now() - make_interval(mins => $4)) RETURNING id",
        E, content, json.dumps(md), int(mins))


async def topic(pool, title, said, reply, *, mins):
    tid = str((await ct.create_thread(pool, E, title=title))["id"])
    await turn(pool, said, "user", mins=mins + 1, thread=tid)
    await turn(pool, reply, "assistant", mins=mins, thread=tid)
    return tid


async def topics(pool) -> int:
    return await pool.fetchval("SELECT count(*) FROM circles_threads WHERE entity_id = $1 AND deleted_at IS NULL", E)


async def wipe(pool):
    await pool.execute("DELETE FROM entity_memory WHERE entity_id = $1", E)
    await pool.execute("DELETE FROM circles_threads WHERE entity_id = $1", E)


FOLLOW_UPS = ("everything should work on my side now", "could you have a look", "what is going on over there")


async def stays(pool):
    await wipe(pool)
    deploy = await topic(pool, "Shed roof repair", "replace the two cracked panels on the shed roof",
                         "Ordered the panels; they arrive Thursday.", mins=3)
    untitled = await topic(pool, None, "the pond pump keeps tripping the breaker",
                           "It may be the float switch; unplug it first.", mins=9)
    await topic(pool, "Bread recipe", "a rye loaf that does not collapse", "Use less water and a longer proof.",
                mins=400)
    titles = {r["id"]: r["title"] for r in await pool.fetch(
        "SELECT id::text AS id, title FROM circles_threads WHERE entity_id = $1", E)}
    check("R the second topic really is untitled", not titles.get(untitled), titles.get(untitled))
    n0 = await topics(pool)
    for cur, label in ((deploy, "a titled topic"), (untitled, "an untitled topic")):
        for words in FOLLOW_UPS:
            got = await tp.pick_topic(pool, E, words, current_thread_id=cur)
            check(f"R from {label}, {words!r} stays in it",
                  got.thread_id == cur and not got.new and not got.moved and not got.marker, got)
    check("R ...and none of the follow-ups made a topic", await topics(pool) == n0, (await topics(pool), n0))


async def blank_page(pool):
    await wipe(pool)
    deploy = await topic(pool, "Shed roof repair", "replace the two cracked panels on the shed roof",
                         "Ordered the panels; they arrive Thursday.", mins=3)
    await topic(pool, "Bread recipe", "a rye loaf that does not collapse", "Use less water and a longer proof.",
                mins=400)
    n0 = await topics(pool)
    got = await tp.pick_topic(pool, E, "could you have a look", current_thread_id=None, current_known=False)
    check("B a page that names no topic continues the topic of the person's newest message",
          got.thread_id == deploy and not got.new, got)
    check("B ...and makes no topic", await topics(pool) == n0, (await topics(pool), n0))
    # A topic made for one message and folded into another (merged_into):
    # the page may still name it.
    folded = str((await ct.create_thread(pool, E, title=None))["id"])
    await pool.execute("UPDATE circles_threads SET deleted_at = now(), merged_into = $1"
                       " WHERE id = $2::uuid", f"thread:{deploy}", folded)
    got = await tp.pick_topic(pool, E, "what is going on over there", current_thread_id=folded)
    check("B a page naming a topic folded into another continues the one it went to",
          got.thread_id == deploy and not got.new, got)


async def kept(pool):
    await wipe(pool)
    roof = await topic(pool, "Shed roof repair", "replace the two cracked panels on the shed roof",
                       "Ordered the panels; they arrive Thursday.", mins=3)
    party = await topic(pool, "Garden party", "plan the garden party for the neighbours",
                        "Drafted a list: lanterns, a long table, lemonade.", mins=600)
    words = "plan the garden party for the neighbours"
    scores = await tp.topic_scores(pool, E, words)
    check("K the words match the old topic word for word (the search's lexical arm, a clear match)",
          tp.clear_match(scores) == f"thread:{party}", scores)
    n0 = await topics(pool)
    got = await tp.pick_topic(pool, E, words, current_thread_id=roof)
    check("K in Circles the message stays in the topic the person is in, no marker",
          got.thread_id == roof and not got.new and not got.moved and not got.marker, got)
    check("K ...'kept', the matching topic listed first for the Host's pick",
          getattr(got, "basis", None) == "kept" and [c["ref"] for c in got.choice][:1] == [party], got)
    check("K ...and no topic made", await topics(pool) == n0, (await topics(pool), n0))
    again = await tp.stay_offer(pool, E, words, roof)
    check("K a send that asked first reads the same offer again, 'kept'",
          again["basis"] == "kept" and [c["ref"] for c in again["choice"]][:1] == [party], again)
    got = await tp.pick_topic(pool, E, words, current_thread_id=None, current_known=False, infer=False)
    check("K with no topic to stay in, the clear match joins, with a marker, settled",
          got.thread_id == party and got.moved and got.basis == "matched" and not got.choice
          and got.marker.startswith("continuing: Garden party"), got)
    pl = await tp.place_connector(pool, E, message=words, platform="telegram", current=("thread", roof))
    check("K on a messaging app the same clear match still joins, the thread it left listed first, current",
          pl is not None and (pl.kind, pl.ref, pl.basis, pl.new) == ("thread", party, "joined", False)
          and [c["ref"] for c in pl.choice][:1] == [roof] and pl.choice[0].get("current") is True, pl)


async def new_places(pool):
    await wipe(pool)
    got = await tp.pick_topic(pool, E, "could you have a look", current_thread_id=None, current_known=False)
    check("N with no topic at all, a message starts one", got.new and got.thread_id and got.marker == "new topic",
          got)
    check("N ...and says why ('new')", getattr(got, "basis", None) == "new", got)
    got2 = await tp.pick_topic(pool, E, "a carried message", current_thread_id=None, current_known=False,
                               infer=False)
    check("N a send whose topic is not looked for starts its own ('unplaced'), never the newest topic",
          got2.new and got2.thread_id != got.thread_id and got2.basis == "unplaced", got2)


async def offer_again(pool):
    await wipe(pool)
    roof = await topic(pool, "Shed roof repair", "replace the two cracked panels on the shed roof",
                       "Ordered the panels; they arrive Thursday.", mins=3)
    other = await topic(pool, "Bread recipe", "a rye loaf that does not collapse",
                        "Use less water and a longer proof.", mins=400)
    got = await tp.pick_topic(pool, E, "could you have a look", current_thread_id=roof)
    check("P a stay writes no marker", got.thread_id == roof and not got.marker, got)
    pend = await tp.pending_placement(pool, E, roof)
    check("P ...so the topic holds no pending placement", pend == {"choice": [], "basis": ""}, pend)
    again = await tp.stay_offer(pool, E, "could you have a look", roof)
    check("P stay_offer reads the stay's offer again by the same rule",
          again["basis"] == "stayed" and [c["ref"] for c in again["choice"]] == [other], again)


async def only_topic(pool):
    """A person whose one topic is the one they are in: a message on another
    subject stays there, with nothing else to list, and its turn can still
    give it a topic of its own (else every message stays, forever)."""
    await wipe(pool)
    roof = await topic(pool, "Shed roof repair", "replace the two cracked panels on the shed roof",
                       "Ordered the panels; they arrive Thursday.", mins=3)
    got = await tp.pick_topic(pool, E, "book a table for the anniversary dinner on friday",
                              current_thread_id=None, current_known=False)
    check("O the message stays in the person's only topic, nothing listed",
          got.thread_id == roof and not got.new and got.basis == "stayed" and not got.choice, got)
    # circles.py imports server.main, which mounts the routers at import
    # time: the stand-in module every Circles route test uses.
    import types
    sys.modules.setdefault("server.main", types.ModuleType("server.main"))
    from server.routes import circles as rc
    from mastercode.runtime import thread_choice as tc
    frame = rc._with_choice(None, got)
    choice = tc.from_frame(frame)
    check("O ...and its turn's frame carries the choice, with pick_thread for a topic of its own",
          choice is not None and choice.offers_pick() and "pick_thread(new=true" in tc.render_block(choice),
          frame)


async def marker_row(pool, tid, to):
    """The move marker a pick leaves in the topic an exchange left."""
    md = {"role": "assistant", "source_kind": "thread_marker", "source_context": ct.descriptor_for(tid),
          "app_id": "circles", "marker": {"moved_to": {"kind": "thread", "ref": to}, "rehomed": True}}
    await pool.execute(
        "INSERT INTO entity_memory (entity_id, content, memory_type, status, metadata, created_at)"
        " VALUES ($1, $2, 'turn', 'active', $3::jsonb, now())", E, "moved on", json.dumps(md))


async def long_chain(pool):
    """A page naming a topic whose conversation moved on more times than
    _followed follows, to a topic deleted since: the person's newest message
    says where they are, never an id that is gone."""
    await wipe(pool)
    roof = await topic(pool, "Shed roof repair", "replace the two cracked panels on the shed roof",
                       "Ordered the panels; they arrive Thursday.", mins=3)
    chain = [str((await ct.create_thread(pool, E, title=f"Leg {i}"))["id"]) for i in range(5)]
    for a, b in zip(chain, chain[1:]):
        await marker_row(pool, a, b)
    await pool.execute("UPDATE circles_threads SET deleted_at = now() WHERE id = $1::uuid", chain[-1])
    here = await tp.current_topic(pool, E, chain[0])
    check("F a chain that ends in a deleted topic falls back to the topic of the person's newest message",
          here.key == f"thread:{roof}" and here.source == "recent", here)
    got = await tp.pick_topic(pool, E, "could you have a look", current_thread_id=chain[0])
    check("F ...so the message stays there and no topic is made",
          got.thread_id == roof and not got.new, got)


async def two_sends(pool):
    """Two sends into a topic just made for the first, the second asking for
    its topic before the first one's row was written: both read the topic as
    made for them. The second turn's pick moves its own exchange and leaves
    the first one where it is, never folding the topic away."""
    from mastercode.memory_engine import write_turn_row
    from mastercode.runtime import thread_choice as tc
    await wipe(pool)
    other = await topic(pool, "Bread recipe", "a rye loaf that does not collapse",
                        "Use less water and a longer proof.", mins=400)
    first = await tp.pick_topic(pool, E, "the gutter on the north side is overflowing",
                                current_thread_id=None, current_known=False, infer=False)
    T = first.thread_id
    second = await tp.pick_topic(pool, E, "and the rye starter smells of acetone", current_thread_id=T)
    pend = await tp.pending_placement(pool, E, T)
    check("D both sends land in the topic just made, which reads as made for them",
          first.new and second.thread_id == T and pend["basis"] in ("new", "unplaced"), (first, second, pend))
    Ts = ct.descriptor_for(T)
    row1 = await write_turn_row(pool, E, "s-two", "user", "the gutter on the north side is overflowing",
                                tags={"source_context": Ts, "app_id": "circles"})
    await write_turn_row(pool, E, "s-two", "assistant", "Clear the downpipe first.",
                         tags={"source_context": Ts, "app_id": "circles"})
    row2 = await write_turn_row(pool, E, "s-two", "user", "and the rye starter smells of acetone",
                                tags={"source_context": Ts, "app_id": "circles"})
    choice = tc.from_frame({"thread_choice": tc.frame_value(
        surface="circles", candidates=[{"kind": "thread", "ref": other, "title": "Bread recipe"}],
        landed={"kind": "thread", "ref": T, "title": "a new topic", "provisional": True,
                "basis": pend["basis"]})})
    choice.picked = {"kind": "thread", "ref": other, "title": "Bread recipe", "new": False,
                     "reason": "it is about the starter"}

    async def _row():
        return row2
    res = await tc.move_exchange(pool, E, choice, src=Ts, user_row_task=asyncio.ensure_future(_row()))
    where = {r["id"]: json.loads(r["sc"])["ref"] for r in await pool.fetch(
        "SELECT id, metadata->'source_context' AS sc FROM entity_memory WHERE id = ANY($1::int[])",
        [row1, row2])}
    check("D the second message moved to the topic the Host picked", res.get("moved") and where[row2] == other,
          (res, where))
    alive = await pool.fetchval("SELECT deleted_at IS NULL FROM circles_threads WHERE id = $1::uuid", T)
    check("D ...and the first exchange stays in its topic, which is not folded away",
          where[row1] == T and alive is True, (where, alive))
    mk = await pool.fetchval(
        "SELECT count(*) FROM entity_memory WHERE entity_id = $1 AND metadata->>'source_kind' = 'thread_marker'"
        " AND metadata->'source_context'->>'ref' = $2 AND status = 'active'", E, T)
    check("D ...with a marker saying the exchange moved", mk == 1, mk)


async def threadless(pool):
    """A send that names no thread and lands in Circles (the brain API, a
    forwarded decision, an answer or held words whose room names no thread):
    brain_service places it by the same rule. A short follow-up stays in the
    topic of the person's newest message; a clear match elsewhere joins it,
    with the switch's marker; with no topic at all a new one titled from the
    message; a woken system turn assumes nothing continues."""
    from server import brain_service as bs
    old_pool = bs._pool
    bs._pool = pool
    try:
        await wipe(pool)
        roof = await topic(pool, "Shed roof repair", "replace the two cracked panels on the shed roof",
                           "Ordered the panels; they arrive Thursday.", mins=3)
        party = await topic(pool, "Garden party", "plan the garden party for the neighbours",
                            "Drafted a list: lanterns, a long table, lemonade.", mins=600)
        n0 = await topics(pool)
        for words in FOLLOW_UPS:
            got = await bs._topic_for_threadless(E, words)
            check(f"T no thread named: {words!r} stays in the topic of the person's newest message",
                  got == roof, (got, roof))
        check("T ...and none of them made a topic", await topics(pool) == n0, (await topics(pool), n0))

        # The turn is told where it went and may still move it, as a Circles
        # send's turn is (its topic frame, thread_choice): a wrong stay costs
        # the Host one pick_thread call, never the person's conversation.
        fo: dict = {}
        await bs._topic_for_threadless(E, FOLLOW_UPS[0], frame_out=fo)
        tc = fo.get("thread_choice") or {}
        check("T ...a stay's turn names its topic and offers the Host the pick ('stayed')",
              (fo.get("topic") or {}).get("title") == "Shed roof repair"
              and (tc.get("landed") or {}).get("ref") == roof
              and (tc.get("landed") or {}).get("basis") == "stayed"
              and party in [c.get("ref") for c in tc.get("candidates") or []], fo)

        await pool.execute("UPDATE circles_threads SET closed_at = now() WHERE id = $1::uuid", party)
        fo = {}
        got = await bs._topic_for_threadless(E, "plan the garden party for the neighbours", frame_out=fo)
        check("T a clear match elsewhere joins it, no topic made",
              got == party and await topics(pool) == n0, (got, party, await topics(pool), n0))
        tc = fo.get("thread_choice") or {}
        check("T ...its turn names the switch, and the topic it left is listed first for the pick",
              str((fo.get("topic") or {}).get("marker") or "").startswith("continuing: Garden party")
              and (tc.get("landed") or {}).get("basis") == "joined"
              and [c.get("ref") for c in tc.get("candidates") or []][:1] == [roof], fo)
        st = await pool.fetchrow(
            "SELECT c.closed_at, (SELECT content FROM entity_memory m WHERE m.entity_id = $1"
            "   AND m.metadata->>'source_kind' = $3 AND m.metadata->'source_context'->>'ref' = $2"
            "   ORDER BY m.id DESC LIMIT 1) AS marker"
            "  FROM circles_threads c WHERE c.id = $2::uuid", E, party, tp.TOPIC_MARKER_KIND)
        check("T ...opened again, with the switch's 'continuing' marker in the feed",
              st["closed_at"] is None and str(st["marker"] or "").startswith("continuing: Garden party"), dict(st))

        got = await bs._topic_for_threadless(E, "could you have a look", infer=False)
        check("T a send whose words are not the person's assumes nothing continues: a topic of its own",
              got not in (roof, party) and await topics(pool) == n0 + 1, (got, await topics(pool)))

        # A topic the person closed stays closed for a turn the Host woke for
        # itself, however clearly its words match: they closed it to say
        # they are done with it. The message starts a topic of its own, and
        # the closed topic is not offered for the Host's pick either.
        await pool.execute("UPDATE circles_threads SET closed_at = now() WHERE id = $1::uuid", party)
        marks = await pool.fetchval(
            "SELECT count(*) FROM entity_memory WHERE entity_id = $1 AND metadata->>'source_kind' = $3"
            " AND metadata->'source_context'->>'ref' = $2", E, party, tp.TOPIC_MARKER_KIND)
        n1 = await topics(pool)
        fo = {}
        got = await bs._topic_for_threadless(E, "plan the garden party for the neighbours", infer=False,
                                             frame_out=fo)
        st = await pool.fetchrow(
            "SELECT c.closed_at, (SELECT count(*) FROM entity_memory m WHERE m.entity_id = $1"
            "   AND m.metadata->>'source_kind' = $3 AND m.metadata->'source_context'->>'ref' = $2) AS marks"
            "  FROM circles_threads c WHERE c.id = $2::uuid", E, party, tp.TOPIC_MARKER_KIND)
        check("T a woken turn matching a topic the person closed starts a new topic",
              got not in (roof, party) and await topics(pool) == n1 + 1, (got, await topics(pool), n1))
        check("T ...and the closed topic stays closed, with no marker added",
              st["closed_at"] is not None and st["marks"] == marks, (dict(st), marks))
        offered = [c.get("ref") for c in ((fo.get("thread_choice") or {}).get("candidates") or [])]
        check("T ...and it is not offered for the Host's pick", party not in offered, fo)
        # Whether a match is clear is judged over every topic, the closed one
        # too: a message that clearly matches the closed topic, or matches it
        # and an open one alike, never lands in the open one for want of the
        # closed one's score.
        real_scores = tp.topic_scores
        for closed_score, why in ((0.9, "clearly matches the closed topic"),
                                  (0.72, "matches the closed topic as well as an open one")):
            async def _scores(_pool, _e, _m, _s=closed_score):
                return [(tp._topic_key("thread", party), _s), (tp._topic_key("thread", roof), 0.7)]
            tp.topic_scores = _scores
            try:
                n1 = await topics(pool)
                got = await bs._topic_for_threadless(E, "plan the garden party for the neighbours",
                                                     infer=False)
            finally:
                tp.topic_scores = real_scores
            check(f"T a woken turn that {why} starts a new topic, never the open one",
                  got not in (roof, party) and await topics(pool) == n1 + 1, (got, roof, await topics(pool), n1))
        got = await bs._topic_for_threadless(E, "plan the garden party for the neighbours")
        check("T the person's own words matching it still open it again",
              got == party and await pool.fetchval(
                  "SELECT closed_at FROM circles_threads WHERE id = $1::uuid", party) is None, got)

        # Closed between the placement's read and its landing: refused, nothing written.
        await pool.execute("UPDATE circles_threads SET closed_at = now() WHERE id = $1::uuid", party)
        try:
            await tp.land_topic(pool, E, tp.Pick(ok=True, kind="thread", ref=party, title="Garden party"),
                                current_key=None, reopen=False)
            refused = False
        except tp.PickGone:
            refused = True
        check("T a landing that may not reopen refuses a topic closed meanwhile, which stays closed",
              refused and await pool.fetchval(
                  "SELECT closed_at FROM circles_threads WHERE id = $1::uuid", party) is not None, refused)

        await wipe(pool)
        got = await bs._topic_for_threadless(E, "could you have a look")
        title = await pool.fetchval("SELECT title FROM circles_threads WHERE id = $1::uuid", got) if got else None
        check("T with no topic at all, a new topic titled from the message",
              got and await topics(pool) == 1 and "have a look" in str(title or ""), (got, title))
    finally:
        bs._pool = old_pool

    # Which sends reach it, and which say their words are the person's: the
    # placement is stubbed so no turn runs.
    seen: list = []

    class _Stop(Exception):
        pass

    async def stub(entity_id, message, *, infer=True, frame_out=None):
        seen.append((message, infer))
        raise _Stop

    real, bs._topic_for_threadless, bs._pool = bs._topic_for_threadless, stub, pool
    try:
        # The brain API with the Circles app's token, a forwarded decision
        # (no app), a woken system turn with no thread.
        for kw in ({"app_id": "circles"}, {"session_id": "s-forward"},
                   {"app_id": "circles", "system_turn": True}):
            seen.clear()
            with contextlib.suppress(_Stop):
                await bs.send_message(entity_id=E, message="m", **kw).__anext__()
            want = [("m", not kw.get("system_turn"))]
            check(f"T send_message {sorted(kw)} is placed by the rule, the person's topic "
                  + ("looked for" if want[0][1] else "not looked for"), seen == want, seen)
    finally:
        bs._topic_for_threadless, bs._pool = real, old_pool

    # The placement reaches the turn: send_message puts it in the frame the
    # turn is started with, beside what the caller's own frame says. Read
    # where send_message hands the frame on (the root thread's check); no
    # turn runs.
    from mastercode.runtime import root_turn
    frames: list = []

    async def refusal(_pool, _eid, thread_id, *, person, frame=None):
        frames.append((thread_id, frame))
        raise _Stop

    real_refusal, root_turn.words_refusal, bs._pool = root_turn.words_refusal, refusal, pool
    try:
        await wipe(pool)
        roof = await topic(pool, "Shed roof repair", "replace the two cracked panels on the shed roof",
                           "Ordered the panels; they arrive Thursday.", mins=3)
        with contextlib.suppress(_Stop):
            await bs.send_message(entity_id=E, message=FOLLOW_UPS[1], app_id="circles",
                                  frame={"view": "the shed"}).__anext__()
        tid, fr = frames[-1] if frames else (None, None)
        fr = fr if isinstance(fr, dict) else {}
        check("T send_message starts the turn with the placement in its frame, the caller's frame kept",
              tid == roof and (fr.get("topic") or {}).get("title") == "Shed roof repair"
              and ((fr.get("thread_choice") or {}).get("landed") or {}).get("basis") == "stayed"
              and fr.get("view") == "the shed", frames)
    finally:
        root_turn.words_refusal, bs._pool = real_refusal, old_pool
    check("T a Workbench page's send and a hidden lane's are never placed in Circles",
          not bs._lands_in_circles({"app_id": "workbench", "project_id": 1})
          and not bs._lands_in_circles({"app_id": "scheduled_task"}))


async def main(dsn):
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    try:
        await asection("R. short follow-ups stay in the person's topic", stays(pool))
        await asection("B. a page that names no topic", blank_page(pool))
        await asection("K. a clear match elsewhere", kept(pool))
        await asection("N. nowhere to stay", new_places(pool))
        await asection("P. a stay's offer, read again", offer_again(pool))
        await asection("O. the person's only topic", only_topic(pool))
        await asection("F. a long chain of moves", long_chain(pool))
        await asection("D. two sends into a topic just made", two_sends(pool))
        await asection("T. a send that names no thread", threadless(pool))
    finally:
        await pool.close()


with (contextlib.nullcontext(SERVER) if SERVER else throwaway_server()) as _srv, kernel_schema_db(_srv) as _db:
    asyncio.run(main(_db))
print("RESULT: ALL PASS" if FAILED == 0 else f"RESULT: {FAILED} FAILED")
sys.exit(1 if FAILED else 0)
