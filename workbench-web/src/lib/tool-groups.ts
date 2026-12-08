// The Workbench chat folds a turn's tool calls the way Circles does: one line
// per kind that counts up ("Read · 40"), not one card per call. The fold is the
// kit's (app-web-kit/tool-groups.ts); this binds it to the Workbench
// ToolInvocation and names the calls that keep their own card.
import type { ToolInvocation } from "./types";
import {
  groupTools as kitGroupTools,
  type ToolGroup as KitToolGroup,
} from "../../../app-web-kit/tool-groups.ts";
import { isFanOutChip } from "./fan-out.ts";

export { groupState, operatedTool, prettyToolName } from "../../../app-web-kit/tool-groups.ts";
export type ToolGroup = KitToolGroup<ToolInvocation>;

/** A build or a compare keeps its own card: its live terminals mount under
 * it (chat-pane.tsx RunTerminal / CompareTerminals), and a fold would put the
 * running work behind a click. Decided by the call's name, so a build does
 * not jump out of a group when its task id arrives mid-turn. */
export function keepsOwnCard(t: Pick<ToolInvocation, "name" | "args" | "sessionId" | "result">): boolean {
  return t.name === "build" || isFanOutChip(t);
}

export function groupTools(tools: readonly ToolInvocation[]): ToolGroup[] {
  return kitGroupTools(tools, keepsOwnCard);
}
