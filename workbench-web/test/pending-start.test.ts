// Starting a page from the Index: the create carries the start's request id
// (so a retry makes no second page), a reload before the pane took the words
// resumes the start once, and never after its pane took the words. Invented
// words only.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  PENDING_START_MAX_MS,
  createProjectBody,
  dialogRequestId,
  dropStart,
  keepStart,
  reloadedStart,
} from "../src/lib/pending-start.ts";

class MemStore {
  m = new Map<string, string>();
  get length() { return this.m.size; }
  clear() { this.m.clear(); }
  getItem(k: string) { return this.m.has(k) ? this.m.get(k)! : null; }
  key(i: number) { return [...this.m.keys()][i] ?? null; }
  removeItem(k: string) { this.m.delete(k); }
  setItem(k: string, v: string) { this.m.set(k, String(v)); }
}
const store = () => new MemStore() as unknown as Storage;

const start = (over: Partial<Parameters<typeof keepStart>[1]> = {}) => ({
  requestId: "rq1", text: "plan the garden shed", title: "Garden shed", description: "plan the garden shed",
  page: "pg-a", at: 1_000_000, ...over,
});

test("the create carries the start's request id, and only when there is one", () => {
  assert.deepEqual(createProjectBody("Garden shed", "words", undefined, undefined, "rq1"),
    { name: "Garden shed", description: "words", request_id: "rq1" });
  assert.deepEqual(createProjectBody("Garden shed", "words"), { name: "Garden shed", description: "words" });
  assert.deepEqual(createProjectBody("A", "", { kind: "app", ref: "workbench" }, { repo: "o/r" }, "x"),
    { name: "A", description: "", adopt_thread: { kind: "app", ref: "workbench" }, repo: "o/r", fork: false,
      request_id: "x" });
});

test("a reload resumes the start this tab kept; the load that kept it does not", () => {
  const s = store();
  keepStart(s, start());
  assert.equal(reloadedStart(s, "pg-a", 1_000_500), null, "the same load is not a reload");
  const got = reloadedStart(s, "pg-b", 1_000_500);
  assert.equal(got?.requestId, "rq1");
  assert.equal(got?.text, "plan the garden shed");
});

test("once the pane took the words, a reload brings nothing back (no second send)", () => {
  const s = store();
  keepStart(s, start());
  dropStart(s, "rq1");
  assert.equal(reloadedStart(s, "pg-b", 1_000_500), null);
});

test("dropping another start's id leaves the kept one", () => {
  const s = store();
  keepStart(s, start({ requestId: "rq2" }));
  dropStart(s, "rq1");
  assert.equal(reloadedStart(s, "pg-b", 1_000_500)?.requestId, "rq2");
});

test("a start kept too long ago is not resumed, and is dropped", () => {
  const s = store();
  keepStart(s, start());
  assert.equal(reloadedStart(s, "pg-b", 1_000_000 + PENDING_START_MAX_MS + 1), null);
  assert.equal(reloadedStart(s, "pg-b", 1_000_500), null, "it was dropped");
});

test("a broken or missing store resumes nothing", () => {
  const s = store();
  s.setItem("workbench.pending-start", "{not json");
  assert.equal(reloadedStart(s, "pg-b"), null);
  assert.equal(reloadedStart(null, "pg-b"), null);
  keepStart(null, start());
});

test("the Start dialog reuses its id for the same page and takes a new one when the choice changes", () => {
  let n = 0;
  const fresh = () => `id${++n}`;
  const a = dialogRequestId(null, ["Garden shed", "words", false, null, false], fresh);
  const b = dialogRequestId(a, ["Garden shed", "words", false, null, false], fresh);
  const c = dialogRequestId(b, ["Garden shed", "other words", false, null, false], fresh);
  assert.equal(a.id, "id1");
  assert.equal(b.id, "id1");
  assert.equal(c.id, "id2");
});
