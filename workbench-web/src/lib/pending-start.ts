// Starting a page from the Index ("new" mode) is two steps: the page is made
// (POST /api/projects), then its pane takes the words as its first message
// (ChatPane firstMessage). A reload between the two used to lose the words:
// the page was there, the message was sent zero times. So the start is kept in
// this tab's sessionStorage (the person's own device, one tab, cleared when the
// tab closes; the same place kept-words.ts keeps words a turn has not read)
// from just before the page is made until the pane takes the words.
//
// After a reload the book makes the page again under the SAME request id: the
// server answers a repeated id with the page the first request made
// (server/routes/projects.py create_project_once), so the reload never makes a
// second page, and it learns the page's id even when the first answer never
// arrived. The kept start is dropped the moment the pane takes the words,
// before they are sent, so a reload after that brings nothing back: the
// first message goes at most once.
//
// Pure apart from the Storage it is handed, so `node --test` pins it.

export const PENDING_START_KEY = "workbench.pending-start";
/** A start older than this is not resumed after a reload: a reload comes
 * seconds after the start, and words that come back much later would start
 * a turn the person no longer expects. The server keeps a create's answer in
 * memory as long (CREATE_REPEAT_S), and on the page for good. */
export const PENDING_START_MAX_MS = 10 * 60_000;

export interface PendingStart {
  /** The start's request id: the page is made once per id. */
  requestId: string;
  /** The words, whole: the page's first message. */
  text: string;
  /** What the page is made with (startWords: secret shapes cut). */
  title: string;
  description: string;
  /** The page load that kept it (kept-words.ts pageLoadId). */
  page: string;
  /** When it was kept (ms since the epoch). */
  at: number;
}

function read(store: Storage | null): PendingStart | null {
  if (!store) return null;
  try {
    const v = JSON.parse(store.getItem(PENDING_START_KEY) || "null");
    if (!v || typeof v !== "object") return null;
    const ok =
      typeof v.requestId === "string" && typeof v.text === "string" && typeof v.title === "string" &&
      typeof v.description === "string" && typeof v.page === "string" && typeof v.at === "number";
    return ok ? (v as PendingStart) : null;
  } catch {
    return null;
  }
}

/** Keep a start until its pane takes the words. One at a time: the Index makes
 * one page at a time (pickRequestId). */
export function keepStart(store: Storage | null, start: PendingStart): void {
  if (!store) return;
  try {
    store.setItem(PENDING_START_KEY, JSON.stringify(start));
  } catch {
    // A full or refusing store: the start simply is not resumed on a reload.
  }
}

/** Drop the kept start with this request id (another id's stays). */
export function dropStart(store: Storage | null, requestId: string): void {
  if (!store) return;
  const cur = read(store);
  if (cur && cur.requestId !== requestId) return;
  try {
    store.removeItem(PENDING_START_KEY);
  } catch {
    // nothing to do
  }
}

/** The start an earlier load of this page kept and no pane took: the one to
 * resume after a reload. This load's own start is not a reload's; a start
 * past PENDING_START_MAX_MS is dropped. */
export function reloadedStart(store: Storage | null, page: string, now = Date.now()): PendingStart | null {
  const cur = read(store);
  if (!cur || cur.page === page) return null;
  if (now - cur.at > PENDING_START_MAX_MS || now < cur.at - 60_000) {
    dropStart(store, cur.requestId);
    return null;
  }
  return cur;
}

/** POST /api/projects's body. `requestId` makes the create once per id. */
export function createProjectBody(
  name: string,
  description: string,
  adoptThread?: { kind: string; ref: string; since?: string; until?: string },
  repository?: { repo: string; fork?: boolean },
  requestId?: string,
): Record<string, unknown> {
  return {
    name,
    description,
    ...(adoptThread ? { adopt_thread: adoptThread } : {}),
    ...(repository ? { repo: repository.repo, fork: repository.fork === true } : {}),
    ...(requestId ? { request_id: requestId } : {}),
  };
}

/** The Start dialog's request id for what it is about to make: the same id
 * while the person retries the same page (a create that timed out but was
 * made is answered with that page), a fresh one once anything they chose
 * changed (the server refuses one id for two different pages). */
export function dialogRequestId(
  prev: { key: string; id: string } | null,
  choice: readonly unknown[],
  fresh: () => string,
): { key: string; id: string } {
  const key = JSON.stringify(choice);
  return prev && prev.key === key ? prev : { key, id: fresh() };
}
