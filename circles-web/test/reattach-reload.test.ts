import { test } from "node:test";
import assert from "node:assert/strict";
import {
  afterFloor,
  circlesTopicOf,
  type FeedFloor,
  mergeHistory,
  rejoinOnReload,
  rejoinOnWake,
  runningTopic,
  visitRows,
} from "../src/lib/history-merge.ts";
import type { ChatMessage } from "../src/lib/types.ts";

// A reload while your Host is still replying. The page opens blank, reads
// the feed once and sets its floor at the newest row; re-reads take only
// what is after the floor. The turn still running is re-joined (reattach):
// it is on screen as echoes, stamped with the turn's token by the session
// frame. Its saved rows are dated the way the server dates them: the
// person's message when the turn started, the reply when the reply began
// (session.py writes the reply row at the end, or before a pop-up hold and
// again after it, keeping that date).

const row = (
  id: string,
  role: "user" | "assistant",
  text: string,
  createdAt: string,
  extra: Partial<ChatMessage> = {},
): ChatMessage => ({ id, role, text, tools: [], createdAt, ...extra });

const TOPIC = { id: "0c6b1f6e-4a1d-4a51-9a63-3f1d3c3b9e01", title: "Garden shed" };
const T = "tok-plimvane";

/** The feed when the page reopened mid-turn: an older exchange, then the
 * turn's message and its reply as written before a pop-up hold, then a topic
 * line written while it held. */
const bootFeed = (): ChatMessage[] => [
  row("101", "user", "How tall is the fence?", "2026-12-08T09:00:00.000000+00:00", { topic: TOPIC, turnToken: "tok-older" }),
  row("102", "assistant", "About two metres.", "2026-12-08T09:00:04.000000+00:00", { topic: TOPIC, turnToken: "tok-older" }),
  row("103", "user", "Draw the shed plan.", "2026-12-08T09:10:00.000000+00:00", { topic: TOPIC, turnToken: T }),
  row("104", "assistant", "Starting the plan; I need your go-ahead.", "2026-12-08T09:10:06.000000+00:00", { topic: TOPIC, turnToken: T }),
  row("105", "user", "", "2026-12-08T09:10:30.000000+00:00", { topicMarker: true, topic: TOPIC }),
];

const floorOf = (rows: ChatMessage[]): FeedFloor => {
  const n = rows[rows.length - 1];
  return { at: n.createdAt, id: Number(n.id) };
};

/** What the re-joined turn draws (use-circles-chat reattach): its message
 * and its reply, dated at the reattach, stamped with the turn's token. */
const reattached = (reply: string, streaming: boolean): ChatMessage[] => [
  row("u-1795000000000-1", "user", "Draw the shed plan.", "2026-12-08T09:11:00.000Z", { topic: TOPIC, turnToken: T }),
  row("a-1795000000000-2", "assistant", reply, "2026-12-08T09:11:00.000Z", {
    topic: TOPIC,
    turnToken: T,
    ownHost: true,
    ...(streaming ? { streaming: true } : {}),
  }),
];

test("after a reload mid-turn, the re-joined turn's saved reply is read and replaces its echo in place", () => {
  const floor = floorOf(bootFeed());
  // The turn ends; meanwhile a later exchange on another topic was saved.
  let screen = reattached("Here is the plan: two by three metres.", false);
  const endFeed: ChatMessage[] = [
    ...bootFeed().map((m) =>
      // The held turn's reply row is rewritten in place: same id, same date.
      m.id === "104" ? { ...m, text: "Starting the plan; I need your go-ahead.\n\nHere is the plan: two by three metres." } : m,
    ),
    row("106", "user", "And the roof?", "2026-12-08T09:12:00.000000+00:00", { topic: TOPIC, turnToken: "tok-later" }),
    row("107", "assistant", "Felt.", "2026-12-08T09:12:03.000000+00:00", { topic: TOPIC, turnToken: "tok-later" }),
  ];
  const { rows, floor: lowered } = visitRows(endFeed, floor, screen);
  screen = mergeHistory(screen, rows);
  // The turn's own rows are on screen, in their place, before the later
  // exchange; no echo is left at the bottom.
  assert.deepEqual(screen.map((m) => m.id), ["103", "104", "105", "106", "107"]);
  assert.match(screen[1].text, /two by three metres/);
  // The visit now starts at the turn's first row: the next read keeps it.
  assert.deepEqual(lowered, { at: "2026-12-08T09:10:00.000000+00:00", id: 102 });
  const again = visitRows(endFeed, lowered, screen);
  assert.deepEqual(again.rows.map((m) => m.id), ["103", "104", "105", "106", "107"]);
  assert.deepEqual(mergeHistory(screen, again.rows), screen);
});

test("the cut at the opening floor alone never reads the re-joined turn's rows (the old behaviour)", () => {
  const floor = floorOf(bootFeed());
  const endFeed = [
    ...bootFeed(),
    row("106", "assistant", "Felt.", "2026-12-08T09:12:03.000000+00:00", { topic: TOPIC, turnToken: "tok-later" }),
  ];
  // No echo of the turn on screen: nothing to re-join, the floor stays.
  const { rows, floor: kept } = visitRows(endFeed, floor, []);
  assert.deepEqual(rows.map((m) => m.id), ["106"]);
  assert.deepEqual(kept, floor);
});

test("a re-joined turn read mid-turn: the live reply sits under its own message, not below newer rows", () => {
  const floor = floorOf(bootFeed());
  const midFeed = [
    ...bootFeed(),
    row("106", "assistant", "A note from another topic.", "2026-12-08T09:11:30.000000+00:00", {
      topic: { id: "5b7f2c1a-0d3e-4f6a-8b9c-1d2e3f4a5b6c", title: "Other" },
      turnToken: "tok-side",
    }),
  ];
  const screen = reattached("Here is the pl", true);
  const { rows } = visitRows(midFeed, floor, screen);
  const out = mergeHistory(screen, rows);
  // The saved message replaces its echo; the streaming reply stays (it is
  // live), placed ahead of the turn's saved reply row.
  assert.deepEqual(out.map((m) => m.id), ["103", "a-1795000000000-2", "104", "105", "106"]);
});

test("a re-joined turn's reply echo is never dropped because a later reply of another turn says the same words", () => {
  const screen: ChatMessage[] = [
    row("201", "user", "Ping?", "2026-12-08T10:00:00.000000+00:00", { turnToken: "tok-a" }),
    row("a-1795000000000-3", "assistant", "Done.", "2026-12-08T10:00:01.000Z", { turnToken: "tok-b" }),
  ];
  const server = [
    row("201", "user", "Ping?", "2026-12-08T10:00:00.000000+00:00", { turnToken: "tok-a" }),
    row("202", "assistant", "Done.", "2026-12-08T10:00:09.000000+00:00", { turnToken: "tok-a" }),
  ];
  const out = mergeHistory(screen, server);
  assert.ok(out.some((m) => m.id === "a-1795000000000-3"), "the echo of turn tok-b stays until its own row comes");
  // A row saved with no token (before tokens were saved) still takes it.
  const legacy = [row("203", "assistant", "Done.", "2026-12-08T10:00:09.000000+00:00")];
  assert.ok(!mergeHistory(screen, legacy).some((m) => m.id === "a-1795000000000-3"));
});

test("rows read earlier that are older than the re-joined turn stay on screen", () => {
  const floor = floorOf(bootFeed());
  // Earlier messages put the older exchange on screen, above the echoes.
  const screen = [bootFeed()[0], bootFeed()[1], ...reattached("Done.", false)];
  const feed = [
    ...bootFeed(),
    row("106", "assistant", "Felt.", "2026-12-08T09:12:03.000000+00:00", { topic: TOPIC, turnToken: "tok-later" }),
  ];
  const { rows } = visitRows(feed, floor, screen);
  assert.deepEqual(mergeHistory(screen, rows).map((m) => m.id), ["101", "102", "103", "104", "105", "106"]);
});

test("afterFloor orders by time, then row id", () => {
  const f: FeedFloor = { at: "2026-12-08T09:10:00.000000+00:00", id: 102 };
  assert.ok(afterFloor(row("103", "user", "x", f.at), f));
  assert.ok(!afterFloor(row("102", "user", "x", f.at), f));
  assert.ok(!afterFloor(row("99", "user", "x", "2026-12-08T09:09:59.000000+00:00"), f));
  assert.ok(!afterFloor(row("103", "user", "x", f.at), { at: f.at, id: null }));
});

test("the registry lane names the topic a turn runs on", () => {
  assert.equal(circlesTopicOf(`thread|7|${TOPIC.id}`), TOPIC.id);
  assert.equal(circlesTopicOf("circles|7|none"), "original");
  assert.equal(circlesTopicOf("project|7|12"), null);
  assert.equal(circlesTopicOf("workbench|7|none"), null);
  assert.equal(circlesTopicOf("session|abc"), null);
  assert.equal(circlesTopicOf(null), null);
});

test("a reload re-joins the newest turn running on ANY topic of the conversation", () => {
  const turns = [
    { status: "done", thread_key: "thread|7|aaaaaaaa-0000-4000-8000-000000000001", started_at: 300 },
    { status: "running", thread_key: "project|7|4", started_at: 250 },
    { status: "running", thread_key: `thread|7|${TOPIC.id}`, started_at: 200 },
    { status: "running", thread_key: "circles|7|none", started_at: 100 },
  ];
  assert.equal(runningTopic(turns), TOPIC.id);
  assert.equal(runningTopic(turns.slice(0, 2)), null);
  assert.equal(runningTopic(undefined), null);
});

test("the page uses both on reload: the re-read keeps a re-joined turn's rows, the boot re-joins any running topic", async () => {
  const fs = await import("node:fs");
  const host = fs.readFileSync(new URL("../src/cards/use-host-thread.ts", import.meta.url), "utf8");
  assert.ok(/visitRows\(mapThreadMessages\(r\.data\.messages, true\), was, messagesRef\.current\)/.test(host),
    "reloadFeed cuts the feed with visitRows, against what is on screen");
  assert.ok(!/\.filter\(\(m\) => m\.createdAt > floorRef\.current\)/.test(host), "no cut at the opening floor alone");
  assert.ok(/rejoinOnReload\(last, rejoinIoRef\.current\(last, \(\) => off\)\)/.test(host),
    "the boot re-joins a turn on another topic when its own topic has none");
  assert.ok(/moved: \(\) =>\s*gone\(\) \|\|\s*savedRef\.current != null \|\|\s*statusRef\.current === "submitted" \|\|\s*statusRef\.current === "streaming"/.test(host),
    "a re-join adopts no other topic once the page moved on");
});

/** The boot's re-join, with the page's reads and its state faked. */
const rejoin = (o: { runningOn: string | null; movedAfter?: "reattach" | "turns" }) => {
  const did: string[] = [];
  let moved = false;
  return {
    did,
    run: () =>
      rejoinOnReload("original", {
        reattach: async (topic) => {
          did.push(`reattach:${topic}`);
          if (o.movedAfter === "reattach") moved = true;
          return topic === o.runningOn;
        },
        turns: async () => {
          if (o.movedAfter === "turns") moved = true;
          return o.runningOn ? [{ status: "running", thread_key: `thread|7|${o.runningOn}`, started_at: 1 }] : [];
        },
        same: (a, b) => a === b,
        moved: () => moved,
        adopt: (topic) => did.push(`adopt:${topic}`),
      }),
  };
};

test("a reload re-joins the turn running on another topic, and shows that topic", async () => {
  const r = rejoin({ runningOn: TOPIC.id });
  assert.equal(await r.run(), TOPIC.id);
  assert.deepEqual(r.did, ["reattach:original", `adopt:${TOPIC.id}`, `reattach:${TOPIC.id}`]);
});

test("a reload with no turn running anywhere re-joins nothing and moves nothing", async () => {
  const r = rejoin({ runningOn: null });
  assert.equal(await r.run(), null);
  assert.deepEqual(r.did, ["reattach:original"]);
});

test("a send made while the running turns were read keeps its topic: the other topic is never adopted", async () => {
  // Adopting it moved the chat's thread key from under the send in flight.
  for (const when of ["reattach", "turns"] as const) {
    const r = rejoin({ runningOn: TOPIC.id, movedAfter: when });
    assert.equal(await r.run(), null);
    assert.deepEqual(r.did, ["reattach:original"], `moved after ${when}`);
  }
});

// The phone case: a message on a topic the Host opened for it, the phone's
// connection drops mid-turn, the page reloads. The page opens on the topic of
// the person's newest saved message, which may still be the topic before.
const PREV = "4e2a9c10-7b3d-4f21-a8c5-2d9e61b0f3a7";
const NEW = "b81f5d36-0c4e-4a9b-9e72-5c3a07d1e4f8";

/** A re-join's reads and the page's state, faked: the turn runs on
 * `runningOn`; `streaming`: this page still follows a live stream. */
const page = (o: { runningOn: string | null; streaming?: boolean }) => {
  const did: string[] = [];
  return {
    did,
    io: {
      reattach: async (topic: string) => {
        did.push(`reattach:${topic}`);
        return !o.streaming && topic === o.runningOn;
      },
      turns: async () => {
        did.push("turns");
        return o.runningOn ? [{ status: "running", thread_key: `thread|7|${o.runningOn}`, started_at: 1 }] : [];
      },
      same: (a: string, b: string) => a === b,
      moved: () => o.streaming === true,
      adopt: (topic: string) => did.push(`adopt:${topic}`),
    },
  };
};

test("a reload after a dropped connection re-joins the turn running on the new topic the Host opened", async () => {
  const p = page({ runningOn: NEW });
  assert.equal(await rejoinOnReload(PREV, p.io), NEW);
  assert.deepEqual(p.did, [`reattach:${PREV}`, "turns", `adopt:${NEW}`, `reattach:${NEW}`]);
  // The person's message already saved on the new topic: followed at once.
  const q = page({ runningOn: NEW });
  assert.equal(await rejoinOnReload(NEW, q.io), null);
  assert.deepEqual(q.did, [`reattach:${NEW}`]);
});

test("a wake on the blank page a reload opened re-joins the turn whose stream died with the connection", async () => {
  // Shows the topic the reload re-joined: its turn is followed again.
  const p = page({ runningOn: NEW });
  assert.deepEqual(await rejoinOnWake(undefined, NEW, p.io), { attached: true, other: null });
  assert.deepEqual(p.did, [`reattach:${NEW}`]);
  // Shows nothing yet, or the topic before: the turn running on any topic.
  const q = page({ runningOn: NEW });
  assert.deepEqual(await rejoinOnWake(undefined, PREV, q.io), { attached: true, other: NEW });
  assert.deepEqual(q.did, [`reattach:${PREV}`, "turns", `adopt:${NEW}`, `reattach:${NEW}`]);
  // No turn runs: nothing is followed and nothing moves (the page is read).
  const r = page({ runningOn: null });
  assert.deepEqual(await rejoinOnWake(null, "original", r.io), { attached: false, other: null });
  assert.deepEqual(r.did, ["reattach:original", "turns"]);
});

test("a wake on a page with a topic follows that topic's turn only; a live stream is left alone", async () => {
  const p = page({ runningOn: NEW });
  assert.deepEqual(await rejoinOnWake(PREV, PREV, p.io), { attached: false, other: null });
  assert.deepEqual(p.did, [`reattach:${PREV}`]);
  const q = page({ runningOn: NEW, streaming: true });
  assert.deepEqual(await rejoinOnWake(undefined, PREV, q.io), { attached: false, other: null });
  assert.deepEqual(q.did, [`reattach:${PREV}`]);
});

test("the page's wake handler re-joins with no topic too (it returned early without one)", async () => {
  const fs = await import("node:fs");
  const host = fs.readFileSync(new URL("../src/cards/use-host-thread.ts", import.meta.url), "utf8");
  const at = host.indexOf("const onWake = () => {");
  assert.ok(at > 0, "the wake handler");
  const effect = host.slice(host.lastIndexOf("useEffect(() => {", at), at);
  assert.ok(!/if \(!threadId\) return;/.test(effect), "no early return on a page with no topic");
  const body = host.slice(at, at + 700);
  assert.ok(/rejoinOnWake\(threadId, shows, rejoinIoRef\.current\(shows, \(\) => false\)\)/.test(body),
    "the wake re-joins through rejoinOnWake");
  assert.ok(/window\.addEventListener\("online", onWake\)/.test(host.slice(at, at + 1200)), "network back is a wake");
});
