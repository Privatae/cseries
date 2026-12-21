import type { ChatMessage, FeedTopic } from "./types";

/** True when the id was minted by localId() (an optimistic echo no server row
 * backs yet). Server-backed ids — numeric turn-row ids, UUIDs — never match
 * this shape. The history merge keys on this distinction. */
export const isLocalEcho = (id: string): boolean => /^[a-z]+-\d+-\d+$/.test(id);

/**
 * Merge a fetched history window into what's on screen, preserving OBJECT
 * IDENTITY for turns the server re-sent unchanged. This is the whole fix for
 * "the conversation reloads between responses": with server turn ids as React
 * keys and unchanged rows kept as the same object, adopting a refetch is a
 * no-op diff — React touches only the turns that actually changed.
 *
 * Shape handled:
 *   [older local rows outside the fetched window] ++ [the fetched window,
 *   identity-preserved] ++ [optimistic tail the server hasn't persisted yet]
 *
 * The same merge therefore serves full-window refetches AND `since=` delta
 * fetches (where `server` holds only the newest few rows).
 *
 * Never-wipe: a window whose newest row is OLDER than the newest server-backed
 * row on screen is a stale read — ignored. Optimistic-tail rows are dropped
 * only when a server row with the same role and text has arrived (the write
 * landed; the real row replaces the echo and carries the durable id).
 * Twin: workbench-web/src/lib/history-merge.ts.
 */
export function mergeHistory(
  local: ChatMessage[],
  server: ChatMessage[],
): ChatMessage[] {
  if (local.length === 0) return server;
  if (server.length === 0) return local;

  const newestBacked = (() => {
    for (let i = local.length - 1; i >= 0; i--) {
      if (!isLocalEcho(local[i].id)) return local[i];
    }
    return null;
  })();
  const serverNewest = server[server.length - 1];
  if (newestBacked && serverNewest.createdAt < newestBacked.createdAt) {
    return local; // stale window — never adopt backwards
  }

  const byId = new Map(local.map((m) => [m.id, m]));
  const serverIds = new Set(server.map((m) => m.id));

  // Server-backed rows on screen that fell outside this window (it's a
  // newest-N or delta fetch) — keep them; the reload must not shrink the top.
  // Rows are ordered by (timestamp, id), so a row SHARING the window's first
  // timestamp but not in the window sorts before it: it is older and stays
  // (`<` alone would drop it from the screen).
  const firstServer = server[0];
  const olderPrefix = local.filter(
    (m) =>
      !isLocalEcho(m.id) &&
      !serverIds.has(m.id) &&
      m.createdAt <= firstServer.createdAt,
  );

  // A row the Host re-filed in another topic (pick_thread from_turn=) comes
  // back with that topic: the screen takes the new one, since your Host's
  // back shows one topic at a time.
  const merged = server.map((s) => {
    const l = byId.get(s.id);
    return l && l.text === s.text && l.tools.length === s.tools.length && l.topic?.id === s.topic?.id ? l : s;
  });

  // The echoes on screen: the trailing run (a send or reattach echo) plus any
  // echo already placed with its turn by an earlier merge (below) — collecting
  // the trailing run alone dropped those one refresh later.
  const tail: ChatMessage[] = [];
  let trailing = true;
  for (let i = local.length - 1; i >= 0; i--) {
    const m = local[i];
    if (!isLocalEcho(m.id)) {
      trailing = false;
      continue;
    }
    if (trailing || m.turnToken != null) tail.unshift(m);
  }
  // An echo is replaced by the saved row of the SAME TURN (turnToken + role).
  // Text equality is only the fallback for rows saved before the token was.
  // On the kernels that wrote those rows the saved reply was not always the
  // streamed one (text streamed ahead of a tool call was left out), and an
  // echo that never matched stayed on screen for good — a second copy, pinned
  // below every newer message. A row saved now holds every piece the turn
  // sent, exactly as streamed (session.py records each piece as it is sent).
  // A nudge is saved as a user row when the running turn reads it
  // (session.py's drain): that row replaces
  // its echo; until it is there the echo stays beside its turn.
  const savedTurns = new Set(
    server.filter((s) => s.turnToken).map((s) => `${s.role}:${s.turnToken}`),
  );
  const recent = server.slice(-10);
  const keep = tail.filter((m) => {
    if (m.streaming) return true;
    if (m.nudge) {
      return !recent.some((s) => s.role === "user" && s.nudge && s.text.trim() === m.text.trim());
    }
    // Its own turn's row is saved: the row replaces it, even when the bubble
    // errored (a connection that died while the turn finished server-side).
    if (m.turnToken != null && savedTurns.has(`${m.role}:${m.turnToken}`)) return false;
    // The text fallback never takes a row of ANOTHER turn: an echo that knows
    // its turn is matched by text only against rows saved with no token. A
    // later reply that happened to say the same words removed this turn's
    // reply from the screen.
    return (
      m.error != null ||
      !recent.some(
        (s) =>
          s.role === m.role &&
          (m.turnToken == null || s.turnToken == null) &&
          s.text.trim() === m.text.trim(),
      )
    );
  });

  // An echo that stays sits WITH ITS TURN, not at the bottom: ahead of the
  // turn's saved reply when there is one (a nudge, an errored bubble), else
  // after the turn's last row (a reply stopped before any row was written).
  // Echoes with no turn on screen keep the tail, in order.
  const out = [...olderPrefix, ...merged];
  const loose: ChatMessage[] = [];
  for (const m of keep) {
    const t = m.turnToken;
    if (t != null) {
      const reply = out.findIndex(
        (r) => r.turnToken === t && r.role === "assistant" && !isLocalEcho(r.id),
      );
      if (reply >= 0) {
        out.splice(reply, 0, m);
        continue;
      }
      let last = -1;
      out.forEach((r, i) => {
        if (r.turnToken === t) last = i;
      });
      if (last >= 0) {
        out.splice(last + 1, 0, m);
        continue;
      }
    }
    loose.push(m);
  }
  return [...out, ...loose];
}

/** Where this visit's part of your Host's feed starts: the rows after
 * (`at`, `id`) in the feed's own order (created_at, then id; routes/circles.py
 * read_feed). `id` null: rows sharing `at` are not after it. */
export interface FeedFloor {
  at: string;
  id: number | null;
}

const rowNumber = (m: ChatMessage): number | null => (/^\d+$/.test(m.id) ? Number(m.id) : null);

export function afterFloor(m: ChatMessage, floor: FeedFloor): boolean {
  if (m.createdAt !== floor.at) return m.createdAt > floor.at;
  const n = rowNumber(m);
  return floor.id != null && n != null && n > floor.id;
}

/** This visit's rows of a feed read, and the floor they were cut at.
 *
 * A turn the page re-joined after a reload (reattach) is on screen as echoes
 * that carry its token (the session frame's turn_token). Its saved rows were
 * dated before the page opened: the person's message when the turn started,
 * the reply when the reply began (session.py writes it at the end, or before
 * a pop-up hold and again after it, keeping that date). Cut at the opening
 * floor, they were never read, so the turn's reply could not replace its
 * echo. When the read holds a row of a turn whose echo is on screen and the
 * row is not after the floor, the visit starts at that turn's first row: the
 * floor comes down to just before it, and every row from there on is read
 * (and read again, so a row rewritten in place is seen). */
export function visitRows(
  feed: ChatMessage[],
  floor: FeedFloor,
  onScreen: ChatMessage[],
): { rows: ChatMessage[]; floor: FeedFloor } {
  const live = new Set<string>();
  for (const m of onScreen) if (m.turnToken && isLocalEcho(m.id)) live.add(m.turnToken);
  let f = floor;
  if (live.size) {
    const first = feed.find((m) => m.turnToken != null && live.has(m.turnToken) && !afterFloor(m, floor));
    if (first) f = { at: first.createdAt, id: (rowNumber(first) ?? 0) - 1 };
  }
  return { rows: feed.filter((m) => afterFloor(m, f)), floor: f };
}

/** The Circles topic a turn of your Host's one conversation runs on, from
 * its registry lane (server/turn_registry.py compose_thread_key):
 * `thread|{entity}|{thread id}` is a topic, `circles|{entity}|none` the
 * original conversation. Null for every other lane (a project, the
 * Workbench, another app). */
export function circlesTopicOf(threadKey: string | null | undefined): string | null {
  const parts = (threadKey ?? "").split("|");
  if (parts.length < 3) return null;
  if (parts[0] === "thread") return parts.slice(2).join("|") || null;
  if (parts[0] === "circles" && parts[parts.length - 1] === "none") return "original";
  return null;
}

/** The topic of the newest turn RUNNING on any topic of the conversation, from
 * GET /api/circles/turns/active's entity-wide `turns`; null when none runs.
 * A reload re-joins it when the topic it looked at first has no turn. */
export function runningTopic(
  turns: ReadonlyArray<{ status?: string; thread_key?: string | null; started_at?: number }> | null | undefined,
): string | null {
  let best: { at: number; topic: string } | null = null;
  for (const t of turns ?? []) {
    if (t.status !== "running") continue;
    const topic = circlesTopicOf(t.thread_key);
    if (topic == null) continue;
    const at = t.started_at ?? 0;
    if (!best || at > best.at) best = { at, topic };
  }
  return best ? best.topic : null;
}

/** What a re-join reads and does (use-host-thread): `reattach` follows the
 * turn running on a topic (false when none runs there, or the page is busy);
 * `turns` reads the entity-wide running turns; `moved` says the page moved on
 * while this read (a send is under way, a page was opened, the page closed);
 * `adopt` moves the chat's thread key to a topic. */
export type RejoinIo = {
  reattach: (topic: string) => Promise<boolean>;
  turns: () => Promise<Parameters<typeof runningTopic>[0]>;
  same: (a: string, b: string) => boolean;
  moved: () => boolean;
  adopt: (topic: string) => void;
};

/** The turn running on `opened`, else the newest turn running on any other
 * topic of the conversation. `attached`: a turn is followed now; `other`: the
 * other topic it runs on, when it was that one.
 *
 * The other topic is not adopted when the page moved on while the turns were
 * read: adopting it moves the chat's thread key, and a send in flight would
 * have its stream, its pop-ups and its held words filed under a topic it is
 * not in. */
async function rejoin(opened: string, io: RejoinIo): Promise<{ attached: boolean; other: string | null }> {
  if (await io.reattach(opened)) return { attached: true, other: null };
  if (io.moved()) return { attached: false, other: null };
  const other = runningTopic(await io.turns());
  if (other == null || io.same(other, opened) || io.moved()) return { attached: false, other: null };
  io.adopt(other);
  return (await io.reattach(other)) ? { attached: true, other } : { attached: false, other: null };
}

/** A reload's re-join (use-host-thread boot): the turn running on the topic
 * the page opened on (`opened`), else the newest turn running on any other
 * topic, whose topic the page then shows. Returns that other topic when it
 * was re-joined, else null (one was re-joined on `opened`, or none runs). */
export async function rejoinOnReload(opened: string, io: RejoinIo): Promise<string | null> {
  return (await rejoin(opened, io)).other;
}

/** A wake's re-join (the tab shown again, the network back): a page on a
 * topic (`topic`) follows the turn running on that topic. A page with no
 * topic (the blank page a reload opens, where a turn on another topic may
 * have been re-joined) re-joins as a reload does, from the topic it shows
 * (`shows`), else the newest turn running on any topic: its stream may have
 * died with the connection while the turn ran on. */
export async function rejoinOnWake(
  topic: string | null | undefined,
  shows: string,
  io: RejoinIo,
): Promise<{ attached: boolean; other: string | null }> {
  if (topic) return { attached: await io.reattach(topic), other: null };
  return rejoin(shows, io);
}

/** Stamp a turn's token on its assistant echo, on the user echo that prompted
 * it, and on any nudge bubbles drawn between the two. Only local echoes are
 * touched, and only ones without a token; a saved row carries its own. */
export function stampTurnToken(
  messages: ChatMessage[],
  asstId: string,
  token: string,
): ChatMessage[] {
  const idx = messages.findIndex((m) => m.id === asstId);
  if (idx < 0) return messages;
  const stamp = new Set<number>();
  if (messages[idx].turnToken !== token) stamp.add(idx);
  for (let i = idx - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role !== "user" || !isLocalEcho(m.id)) break;
    if (m.turnToken == null) stamp.add(i);
    if (!m.nudge) break; // the message that prompted the turn
  }
  if (stamp.size === 0) return messages;
  return messages.map((m, i) => (stamp.has(i) ? { ...m, turnToken: token } : m));
}

/** Keys for saved rows that arrive with no id (the circle branch of Circles'
 * get_thread sends none). Built from the row itself — time, writer, text —
 * plus a count for exact repeats, so a row keeps its key across fetches even
 * when the window slides, and the key is never echo-shaped (isLocalEcho would
 * take the row for an unsaved echo and re-append it on every fetch). */
export function historyKeys(
  rows: Array<{ createdAt?: string | null; author?: string | null; text?: string | null }>,
): string[] {
  const seen = new Map<string, number>();
  return rows.map((r) => {
    let h = 5381;
    const body = r.text ?? "";
    for (let i = 0; i < body.length; i++) h = ((h * 33) ^ body.charCodeAt(i)) >>> 0;
    // Time and writer are escaped, so neither can carry a separator into the
    // next field; repeats take `#n`, which no base36 hash contains.
    const base = `h:${encodeURIComponent(r.createdAt ?? "")}:${encodeURIComponent(r.author ?? "")}:${h.toString(36)}`;
    const n = seen.get(base) ?? 0;
    seen.set(base, n + 1);
    return n === 0 ? base : `${base}#${n}`;
  });
}

/** A turn's echoes moved to topic `to` (the Host's pick_thread filed the
 * exchange there: the thread_moved frame): the reply, and the person's
 * words and nudge lines of the same turn (its token, else the run of local
 * words just before the reply). Saved rows carry their topic from the
 * server and are left as they are. */
export function retagTurn(prev: ChatMessage[], asstId: string, to: FeedTopic): ChatMessage[] {
  const i = prev.findIndex((m) => m.id === asstId);
  if (i < 0) return prev;
  const token = prev[i].turnToken;
  const mine = new Set<number>([i]);
  for (let k = i - 1; k >= 0 && prev[k].role === "user" && isLocalEcho(prev[k].id); k--) {
    mine.add(k);
    if (!prev[k].nudge) break;
  }
  prev.forEach((m, k) => {
    if (token && m.turnToken === token && isLocalEcho(m.id)) mine.add(k);
  });
  return prev.map((m, k) => (mine.has(k) ? { ...m, topic: to } : m));
}
