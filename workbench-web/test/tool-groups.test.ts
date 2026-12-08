// The Workbench chat folds a turn's tool calls into one line per kind, the
// same fold Circles uses (app-web-kit/tool-groups.ts): forty reads are one
// line that counts up, not forty cards. A build or a compare keeps its own
// card, because its terminals mount under it. Invented calls only.
import assert from "node:assert/strict";
import { test } from "node:test";
import { groupState, groupTools, keepsOwnCard } from "../src/lib/tool-groups.ts";
import { groupTools as circlesGroupTools } from "../../circles-web/src/lib/tool-groups.ts";
import type { ToolInvocation } from "../src/lib/types.ts";

const call = (id: string, name: string, extra: Partial<ToolInvocation> = {}): ToolInvocation => ({
  id, name, args: {}, summary: "", state: "output-available", ...extra,
});

test("forty reads in a Workbench turn are one group that counts", () => {
  const tools = [call("s0", "search")];
  for (let i = 0; i < 40; i++) tools.push(call(`r${i}`, "read"));
  tools.push(call("s1", "search"));
  const g = groupTools(tools);
  assert.deepEqual(g.map((x) => [x.label, x.tools.length]), [["Search", 2], ["Read", 40]]);
});

test("a build and a compare each keep their own card, between the folded kinds", () => {
  const tools = [
    call("r0", "read"),
    call("b0", "build", { taskId: "41", state: "input-available" }),
    call("r1", "read"),
    call("c0", "build", { args: { action: "run", variants: ["one", "two"] } }),
    call("b1", "build", { state: "input-available" }),
    call("h0", "review.fan_out"),
  ];
  const g = groupTools(tools);
  assert.deepEqual(g.map((x) => [x.key, x.tools.length]),
    [["tool:read", 2], ["own:b0", 1], ["own:c0", 1], ["own:b1", 1], ["own:h0", 1]]);
  assert.ok(g.filter((x) => x.key.startsWith("own:")).every((x) => keepsOwnCard(x.tools[0])));
});

test("operate calls fold by the action they ran, not by the door", () => {
  const g = groupTools([
    call("o0", "operate", { args: { tool: "workspace_file" } }),
    call("o1", "operate", { operateTool: "workspace_file" }),
    call("o2", "operate", { args: { tool: "revoke_rule" } }),
  ]);
  assert.deepEqual(g.map((x) => [x.label, x.tools.length]),
    [["Operate workspace file", 2], ["Operate revoke rule", 1]]);
});

test("a dispatched agent is never folded", () => {
  const g = groupTools([call("a0", "dispatch", { kind: "agent" }), call("a1", "dispatch", { kind: "agent" })]);
  assert.deepEqual(g.map((x) => x.key), ["agent:a0", "agent:a1"]);
});

test("a group fails when any call failed, else runs while any runs", () => {
  assert.equal(groupState([call("r0", "read"), call("r1", "read", { state: "output-error" })]), "output-error");
  assert.equal(groupState([call("r0", "read"), call("r1", "read", { state: "input-available" })]), "input-available");
  assert.equal(groupState([call("r0", "read")]), "output-available");
});

test("Circles and the Workbench fold the same calls the same way (one shared fold)", () => {
  const tools = [call("r0", "read"), call("o0", "operate", { args: { tool: "workspace_file" } }), call("r1", "read")];
  const strip = (gs: { key: string; label: string; tools: { id: string }[] }[]) =>
    gs.map((x) => [x.key, x.label, x.tools.map((t) => t.id)]);
  assert.deepEqual(strip(groupTools(tools)), strip(circlesGroupTools(tools)));
});
