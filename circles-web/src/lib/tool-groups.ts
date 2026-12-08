// The fold of a turn's tool calls into one line per kind is the kit's
// (app-web-kit/tool-groups.ts), shared with the Workbench chat; this binds it
// to the Circles ToolInvocation.
import type { ToolInvocation } from "@/lib/types";
import type { ToolGroup as KitToolGroup } from "../../../app-web-kit/tool-groups.ts";

export { groupState, groupTools, operatedTool, prettyToolName } from "../../../app-web-kit/tool-groups.ts";
export type ToolGroup = KitToolGroup<ToolInvocation>;
