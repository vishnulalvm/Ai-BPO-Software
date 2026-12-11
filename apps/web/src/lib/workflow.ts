import { ArrowRightLeft, Bell, CircleCheckBig, Clock, MessageSquare, Play, Repeat, Split, Zap, type LucideIcon } from "lucide-react";
import type { Agent, NodeKind, Workflow, WorkflowNode } from "../types";
import { uid } from "./format";

export interface NodeField {
  key: string;
  label: string;
  type: "text" | "textarea" | "select" | "segmented" | "tool" | "agent";
  options?: string[];
  placeholder?: string;
  /** A select whose saved value may be none of the options (it was typed before there were options): it stays a choice. */
  keepsOther?: boolean;
}

export interface NodeSpec {
  label: string;
  /** One line under the label in the library. */
  help: string;
  icon: LucideIcon;
  fields: NodeField[];
  defaults: Record<string, string>;
}

const TO_STARTER = "Whoever started the task";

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
        // Only what starts something. Work at fixed times is a repeating task, added in the workspace.
        options: ["New email arrives", "New file in folder", "New row in a sheet", "Started by hand"],
        keepsOther: true,
      },
      { key: "detail", label: "Details", type: "text" },
    ],
    defaults: { source: "Started by hand", detail: "" },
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
        // The server reads these words (`APPROVERS` in `apps/api/src/opsdesk_api/engine/plan.py`): change both.
        options: ["Anyone who may approve", "An admin or the owner", "The owner"],
      },
      {
        key: "timeout",
        label: "If nobody answers",
        type: "select",
        // Also read by the server (`PATIENCE` in the same file).
        options: ["Keep waiting", "Remind after 4 hours", "Pass it up after 1 day", "Reject after 1 day"],
      },
    ],
    defaults: { approver: "Anyone who may approve", timeout: "Remind after 4 hours" },
  },
  message: {
    label: "Message",
    help: "Draft an email or reply",
    icon: MessageSquare,
    // Email is the one channel Opsdesk can send on, so there is nothing to choose: `channel` stays in the
    // step for the server, which reads it.
    fields: [{ key: "send", label: "Sending", type: "select", options: ["Save as draft", "Send after approval", "Send right away"] }],
    defaults: { channel: "Email", send: "Save as draft" },
  },
  notification: {
    label: "Notification",
    help: "Send an alert",
    icon: Bell,
    fields: [
      {
        key: "to",
        label: "Notify",
        type: "select",
        // The server reads these words (`TO_STARTER` and `TO_ROLES` in
        // `apps/api/src/opsdesk_api/modules/notifications/routing.py`): change both.
        options: [TO_STARTER, "Managers, admins and owners", "Admins and owners", "Owners", "Everyone in the company"],
        keepsOther: true,
      },
      { key: "via", label: "Via", type: "select", options: ["In-app", "Email"], keepsOther: true },
    ],
    defaults: { to: TO_STARTER, via: "In-app" },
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
  // No longer offered. A workflow that was saved with it still says why nothing starts.
  "On a schedule": {
    hint: "Opsdesk does not read a schedule from here. Add a repeating task for this agent instead, or choose another way to start.",
  },
  "Started by hand": { hint: "Starts when someone adds a task for this agent, in the workspace or in chat." },
};

const SENDING: Record<string, string> = {
  "Save as draft": "Saved in Gmail's Drafts when this agent has Gmail. Nothing is sent.",
  "Send after approval": "A person reads the draft and approves it. Then it is sent from the connected Gmail.",
  "Send right away":
    "Sent without asking by an agent that works on its own. An agent that asks before every change waits for approval, and so does one that asks when a rule matches while the company has a rule about emails.",
};

const APPROVER: Record<string, string> = {
  "Anyone who may approve": "A manager, an admin or the owner decides.",
  "An admin or the owner": "A manager sees the request and cannot decide it.",
  "The owner": "Only an owner of the company can decide.",
};

const NOBODY_ANSWERS: Record<string, string> = {
  "Keep waiting": "The task waits until someone decides.",
  "Remind after 4 hours": "Every 4 hours the task's log and the activity feed say that it still waits.",
  "Pass it up after 1 day": "After a day the request needs the next level: an admin instead of a manager, the owner instead of an admin.",
  "Reject after 1 day": "After a day the request is rejected and the task ends.",
};

const NOTIFY: Record<string, string> = {
  [TO_STARTER]:
    "The person who added the task, in the workspace or in chat. A task that started by itself (a repeating task, an email, a new row or file) tells nobody.",
  "Managers, admins and owners": "Everyone in the company with one of these roles.",
  "Admins and owners": "Everyone in the company with one of these roles.",
  Owners: "The owners of the company.",
  "Everyone in the company": "Every member, viewers too.",
};

const VIA: Record<string, string> = {
  "In-app": "They see it under the bell in Opsdesk.",
  Email: "Under the bell, and as an email to the address each person signs in with. While Opsdesk cannot send email, the step says so.",
  // No longer offered. A workflow that was saved with it still says what happens.
  WhatsApp: "Opsdesk cannot send WhatsApp messages. The step tells nobody and says so in the task. Choose In-app or Email.",
};

export function fieldNote(kind: NodeKind, key: string, config: Record<string, string>): FieldNote {
  if (kind === "trigger" && key === "detail") return TRIGGER_DETAIL[config.source ?? ""] ?? {};
  if (kind === "message" && key === "send") {
    // Saved when the builder still offered it.
    if (config.channel === "Chat")
      return {
        hint: "This step was saved for chat, which Opsdesk cannot send. The draft stays in the task's result. Remove the step and add a new one to send email.",
      };
    return { hint: SENDING[config.send ?? ""] };
  }
  // A workflow saved before these choices existed names a job title: the server takes it as the first choice.
  if (kind === "approval" && key === "approver") return { hint: APPROVER[config.approver ?? ""] ?? APPROVER["Anyone who may approve"] };
  if (kind === "approval" && key === "timeout") return { hint: NOBODY_ANSWERS[config.timeout ?? ""] ?? NOBODY_ANSWERS["Keep waiting"] };
  if (kind === "notification" && key === "to") {
    const to = config.to?.trim() ?? "";
    // Typed before there were choices. The server still looks for the people it names.
    const typed = `Everyone with this job title, name or email address. When there is nobody, whoever started the task.`;
    return { hint: NOTIFY[to] ?? (to ? typed : NOTIFY[TO_STARTER]) };
  }
  if (kind === "notification" && key === "via") return { hint: VIA[config.via ?? ""] ?? VIA["In-app"] };
  return {};
}

/** What the library offers. A loop step does no work (the engine says "Not run"), so it is not offered; one that
 * was saved is still drawn, from its entry in `NODE_SPECS`. */
export const NODE_KINDS = (Object.keys(NODE_SPECS) as NodeKind[]).filter((kind) => kind !== "loop");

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
};

/**
 * A sensible starting flow for an agent that has no saved workflow yet.
 *
 * The engine runs the same flow for such an agent (`standard_graph` in `apps/api/src/opsdesk_api/engine/plan.py`):
 * change the steps or their order in both places. It has no approval step: whether an action waits for a person
 * is decided when it is about to happen, by the agent's approval setting and the company's rules.
 *
 * `kindOf` says what kind of system a tool is ("gmail", "tally"): an agent's tools are integration ids.
 */
export function defaultWorkflow(
  agent: Pick<Agent, "description" | "tools">,
  kindOf: (toolId: string) => string | undefined = (toolId) => toolId,
): Workflow {
  const firstTool = agent.tools[0] ?? "";
  const lastTool = agent.tools.find((t) => ["tally", "sheets", "excel"].includes(kindOf(t) ?? "")) ?? firstTool;
  const starts = TRIGGER_BY_TOOL[kindOf(firstTool) ?? ""] ?? "Started by hand";
  const trigger = makeNode("trigger", 0, 120, { title: starts, config: { source: starts, detail: "" } });
  const work = makeNode("action", 320, 120, {
    title: "Do the work",
    description: agent.description,
    showOnNode: true,
    config: { tool: firstTool, instruction: agent.description },
  });
  const save = makeNode("action", 640, 120, { title: "Save the result", config: { tool: lastTool, instruction: "" } });
  const report = makeNode("notification", 960, 120, { title: "Report back", config: { to: TO_STARTER, via: "In-app" } });
  return {
    nodes: [trigger, work, save, report],
    edges: [link(trigger.id, work.id), link(work.id, save.id), link(save.id, report.id)],
  };
}

function link(source: string, target: string, sourceHandle?: string) {
  return { id: uid("edge"), source, target, sourceHandle };
}

/**
 * What a new agent's canvas starts with: a flow that does the task it is given and says so. It starts by hand,
 * because every other way needs a connection first. The step has no instruction of its own: the agent goes by
 * its description and by what the task asks.
 */
export function starterWorkflow(): Workflow {
  const trigger = makeNode("trigger", 0, 120, { title: "Started by hand", config: { source: "Started by hand", detail: "" } });
  const work = makeNode("action", 320, 120, { title: "Do the work" });
  const report = makeNode("notification", 640, 120, { title: "Report back", config: { to: TO_STARTER, via: "In-app" } });
  return { nodes: [trigger, work, report], edges: [link(trigger.id, work.id), link(work.id, report.id)] };
}
