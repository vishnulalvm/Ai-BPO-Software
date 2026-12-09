import { ArrowRightLeft, Bell, CircleCheckBig, Clock, MessageSquare, Play, Repeat, Split, Zap, type LucideIcon } from "lucide-react";
import type { Agent, NodeKind, Workflow, WorkflowNode } from "../types";
import { uid } from "./format";

export interface NodeField {
  key: string;
  label: string;
  type: "text" | "textarea" | "select" | "segmented" | "tool" | "agent";
  options?: string[];
  placeholder?: string;
}

export interface NodeSpec {
  label: string;
  /** One line under the label in the library. */
  help: string;
  icon: LucideIcon;
  fields: NodeField[];
  defaults: Record<string, string>;
}

/** Library order is the order shown in the left panel. */
export const NODE_SPECS: Record<NodeKind, NodeSpec> = {
  trigger: {
    label: "Trigger",
    help: "Start the workflow",
    icon: Zap,
    fields: [
      {
        key: "source",
        label: "Starts when",
        type: "select",
        options: ["New email arrives", "New file in folder", "On a schedule", "New row in a sheet", "Started by hand"],
      },
      { key: "detail", label: "Details", type: "text" },
    ],
    defaults: { source: "New email arrives", detail: "" },
  },
  action: {
    label: "Action",
    help: "Do a step with a tool",
    icon: Play,
    fields: [
      { key: "tool", label: "Tool", type: "tool" },
      {
        key: "instruction",
        label: "Instruction",
        type: "textarea",
        placeholder: "Read the invoice and pull out the vendor, amount and due date.",
      },
    ],
    defaults: { tool: "", instruction: "" },
  },
  condition: {
    label: "Condition",
    help: "Branch the workflow",
    icon: Split,
    fields: [{ key: "rule", label: "Check", type: "text", placeholder: "Amount is above ₹50,000" }],
    defaults: { rule: "" },
  },
  approval: {
    label: "Approval",
    help: "Wait for a person",
    icon: CircleCheckBig,
    fields: [
      {
        key: "approver",
        label: "Approver",
        type: "select",
        options: ["Operations manager", "Finance head", "Department lead", "Anyone on the team"],
      },
      {
        key: "timeout",
        label: "If nobody answers",
        type: "select",
        options: ["Keep waiting", "Remind after 4 hours", "Reject after 1 day"],
      },
    ],
    defaults: { approver: "Operations manager", timeout: "Remind after 4 hours" },
  },
  message: {
    label: "Message",
    help: "Draft an email or reply",
    icon: MessageSquare,
    fields: [
      { key: "channel", label: "Channel", type: "segmented", options: ["Email", "Chat"] },
      { key: "send", label: "Sending", type: "select", options: ["Save as draft", "Send after approval", "Send right away"] },
    ],
    defaults: { channel: "Email", send: "Save as draft" },
  },
  notification: {
    label: "Notification",
    help: "Send an alert",
    icon: Bell,
    fields: [
      { key: "to", label: "Notify", type: "text", placeholder: "Operations manager" },
      { key: "via", label: "Via", type: "select", options: ["In-app", "Email", "WhatsApp"] },
    ],
    defaults: { to: "", via: "In-app" },
  },
  delay: {
    label: "Delay",
    help: "Pause the workflow",
    icon: Clock,
    fields: [
      { key: "amount", label: "Wait for", type: "text", placeholder: "2" },
      { key: "unit", label: "Unit", type: "select", options: ["Minutes", "Hours", "Days"] },
    ],
    defaults: { amount: "1", unit: "Hours" },
  },
  loop: {
    label: "Loop",
    help: "Repeat for each item",
    icon: Repeat,
    fields: [{ key: "over", label: "For each", type: "text", placeholder: "Attachment in the email" }],
    defaults: { over: "" },
  },
  handoff: {
    label: "Hand off",
    help: "Pass the task to another agent",
    icon: ArrowRightLeft,
    fields: [
      { key: "agent", label: "Hand off to", type: "agent" },
      { key: "note", label: "Handover note", type: "textarea", placeholder: "Invoice is posted. Raise the payment for the vendor." },
    ],
    defaults: { agent: "", note: "" },
  },
};

/** What a field is called and what stands under it, where that depends on the step's other choices. */
export interface FieldNote {
  label?: string;
  placeholder?: string;
  hint?: string;
}

const TRIGGER_DETAIL: Record<string, FieldNote> = {
  "New email arrives": {
    label: "Only email that matches",
    placeholder: "from:vendor.com has:attachment",
    hint: "Words from Gmail's search box. Leave empty to start for every new email in the inbox. Needs Gmail connected and among this agent's tools. Opsdesk looks about once a minute.",
  },
  "New row in a sheet": {
    label: "Sheet link",
    placeholder: "https://docs.google.com/spreadsheets/d/…",
    hint: "Open the tab in Google Sheets and paste its address. The first row is read as headings. Needs Google Sheets connected and among this agent's tools.",
  },
  "New file in folder": {
    label: "Folder name",
    placeholder: "Invoices",
    hint: "The name the folder was shared under on the office computer. Leave empty to start for a new file in any shared folder. Needs Local folders connected and among this agent's tools. Files that are in the folder already start nothing.",
  },
  "On a schedule": { hint: "Opsdesk does not read a schedule from here yet. Add a repeating task for this agent instead." },
  "Started by hand": { hint: "Starts when someone adds a task for this agent, in the workspace or in chat." },
};

const SENDING: Record<string, string> = {
  "Save as draft": "Saved in Gmail's Drafts when this agent has Gmail. Nothing is sent.",
  "Send after approval": "A person reads the draft and approves it. Then it is sent from the connected Gmail.",
  "Send right away": "Sent without asking only by an agent that works on its own. Any other agent waits for approval.",
};

export function fieldNote(kind: NodeKind, key: string, config: Record<string, string>): FieldNote {
  if (kind === "trigger" && key === "detail") return TRIGGER_DETAIL[config.source ?? ""] ?? {};
  if (kind === "message" && key === "send") {
    if (config.channel === "Chat") return { hint: "Opsdesk cannot send chat messages yet. The draft stays in the task's result." };
    return { hint: SENDING[config.send ?? ""] };
  }
  return {};
}

export const NODE_KINDS = Object.keys(NODE_SPECS) as NodeKind[];

export function makeNode(kind: NodeKind, x: number, y: number, patch: Partial<WorkflowNode> = {}): WorkflowNode {
  const spec = NODE_SPECS[kind];
  return {
    id: uid("node"),
    kind,
    x,
    y,
    title: spec.label,
    description: "",
    config: { ...spec.defaults },
    branches: kind === "condition" ? ["Yes", "No"] : undefined,
    ...patch,
  };
}

const TRIGGER_BY_TOOL: Record<string, string> = {
  gmail: "New email arrives",
  folders: "New file in folder",
  sheets: "New row in a sheet",
  crm: "New row in a sheet",
  tally: "On a schedule",
};

/**
 * A sensible starting flow for an agent that has no saved workflow yet.
 *
 * The engine runs the same flow for such an agent (`standard_graph` in `apps/api/src/opsdesk_api/engine/plan.py`):
 * change the steps or their order in both places.
 *
 * `kindOf` says what kind of system a tool is ("gmail", "tally"): an agent's tools are integration ids.
 */
export function defaultWorkflow(
  agent: Pick<Agent, "description" | "tools" | "approvalPolicy">,
  kindOf: (toolId: string) => string | undefined = (toolId) => toolId,
): Workflow {
  const firstTool = agent.tools[0] ?? "";
  const lastTool = agent.tools.find((t) => ["tally", "sheets", "crm"].includes(kindOf(t) ?? "")) ?? firstTool;
  const starts = TRIGGER_BY_TOOL[kindOf(firstTool) ?? ""] ?? "Started by hand";
  const trigger = makeNode("trigger", 0, 120, { title: starts, config: { source: starts, detail: "" } });
  const work = makeNode("action", 320, 120, {
    title: "Do the work",
    description: agent.description,
    showOnNode: true,
    config: { tool: firstTool, instruction: agent.description },
  });
  const save = makeNode("action", 1280, 120, { title: "Save the result", config: { tool: lastTool, instruction: "" } });
  const report = makeNode("notification", 1600, 120, { title: "Report back", config: { to: "Operations manager", via: "In-app" } });

  if (agent.approvalPolicy === "autonomous") {
    save.x = 640;
    report.x = 960;
    return {
      nodes: [trigger, work, save, report],
      edges: [link(trigger.id, work.id), link(work.id, save.id), link(save.id, report.id)],
    };
  }

  const check = makeNode("condition", 680, 100, {
    title: agent.approvalPolicy === "always" ? "Changes outside data?" : "Matches an approval rule?",
    branches: ["Yes", "No"],
  });
  const approve = makeNode("approval", 980, 300, { title: "Approval" });
  return {
    nodes: [trigger, work, check, approve, save, report],
    edges: [
      link(trigger.id, work.id),
      link(work.id, check.id),
      link(check.id, approve.id, "b0"),
      link(check.id, save.id, "b1"),
      link(approve.id, save.id),
      link(save.id, report.id),
    ],
  };
}

function link(source: string, target: string, sourceHandle?: string) {
  return { id: uid("edge"), source, target, sourceHandle };
}

export const starterWorkflow = (): Workflow => ({ nodes: [makeNode("trigger", 0, 120, { title: "New email arrives" })], edges: [] });
