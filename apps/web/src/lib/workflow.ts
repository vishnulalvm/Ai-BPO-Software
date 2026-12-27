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
  /** Folded away under "More options": right as it is for most steps. */
  more?: boolean;
}

/** What a step's own text (`description`) is called on the screen, and what becomes of it. */
export interface StepNote {
  label: string;
  hint: string;
  placeholder?: string;
  /**
   * Where the step's panel asks for it. `first`: before everything else, because the step does little
   * without it. `inline`: after the step's other fields. `more`: folded away under "More options".
   */
  place: "first" | "inline" | "more";
}

export interface NodeSpec {
  label: string;
  /** One line under the label in the list of steps. */
  help: string;
  /** What this kind of step does, in a sentence or two, at the top of the step's panel. */
  about: string;
  /** The server decides what a step's `description` is for (`runtime/agent.py`, `engine/executors.py`): keep these true. */
  note: StepNote;
  icon: LucideIcon;
  fields: NodeField[];
  defaults: Record<string, string>;
}

const TO_STARTER = "Whoever started the task";

/**
 * What becomes of the task when a step cannot be done. A task stops unless its step says otherwise. The server reads the
 * second choice (`LEAVE_IT_OUT` in `apps/api/src/opsdesk_api/engine/plan.py`): change both. A decision and an approval
 * do not have it: what follows depends on them, so they always wait for a person.
 */
export const STOP_AND_ASK = "Stop and ask a person";
export const LEAVE_IT_OUT = "Leave it out and go on";
const OTHERWISE: NodeField = {
  key: "otherwise",
  label: "If this step cannot be done",
  type: "select",
  options: [STOP_AND_ASK, LEAVE_IT_OUT],
  more: true,
};

/** A step whose text no agent reads. */
const FOR_PEOPLE: StepNote = { label: "Note for your team", hint: "Only people read this. The agent does not.", place: "more" };

/** Library order is the order shown in the left panel. */
export const NODE_SPECS: Record<NodeKind, NodeSpec> = {
  trigger: {
    label: "Start",
    help: "When the agent begins",
    about: "Every workflow has one start. It says what makes the agent begin: a task someone gives it, or something new arriving.",
    note: FOR_PEOPLE,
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
    label: "Work",
    help: "The agent does one part of the job",
    about: "The agent does one part of the job: it reads, checks, works something out or writes. Say what in plain words.",
    note: {
      label: "Anything else it should know",
      hint: "The agent reads this together with what you wrote above.",
      place: "more",
    },
    icon: Play,
    fields: [
      {
        key: "instruction",
        label: "What the agent should do",
        type: "textarea",
        placeholder: "Read the invoice and pull out the vendor, amount and due date.",
      },
      { key: "tool", label: "App to use", type: "tool" },
      OTHERWISE,
    ],
    defaults: { tool: "", instruction: "" },
  },
  condition: {
    label: "Decision",
    help: "Take one path or another",
    about: "The agent answers a question, and the workflow goes on along the line of that answer.",
    note: { label: "How to decide", hint: "The agent reads this together with the question.", place: "more" },
    icon: Split,
    fields: [{ key: "rule", label: "Question to decide", type: "text", placeholder: "Is the amount above ₹50,000?" }],
    defaults: { rule: "" },
  },
  approval: {
    label: "Approval",
    help: "Wait for a person to say yes",
    about: "The work stops here until a person approves or rejects it. Nothing after this step happens before that.",
    note: FOR_PEOPLE,
    icon: CircleCheckBig,
    fields: [
      {
        key: "approver",
        label: "Who approves",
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
    label: "Email",
    help: "The agent writes an email",
    about: "The agent writes an email to the person the task names. You choose whether it is only saved as a draft or sent.",
    note: {
      label: "What the email is for",
      hint: "The agent writes the email from this and from the work done in the steps before.",
      placeholder: "Tell the vendor that the invoice is booked and when it will be paid.",
      place: "first",
    },
    icon: MessageSquare,
    // Email is the one channel Opsdesk can send on, so there is nothing to choose: `channel` stays in the
    // step for the server, which reads it.
    fields: [
      { key: "send", label: "After it is written", type: "select", options: ["Save as draft", "Send after approval", "Send right away"] },
      OTHERWISE,
    ],
    defaults: { channel: "Email", send: "Save as draft" },
  },
  notification: {
    label: "Notification",
    help: "Tell people where the work stands",
    about: "People are told where the task stands, under the bell in Opsdesk and by email if you choose.",
    note: {
      label: "What to tell them",
      hint: "Leave empty to tell them the result of the work so far.",
      placeholder: "The evening briefing is ready.",
      place: "inline",
    },
    icon: Bell,
    fields: [
      {
        key: "to",
        label: "Who to tell",
        type: "select",
        // The server reads these words (`TO_STARTER` and `TO_ROLES` in
        // `apps/api/src/opsdesk_api/modules/notifications/routing.py`): change both.
        options: [TO_STARTER, "Managers, admins and owners", "Admins and owners", "Owners", "Everyone in the company"],
        keepsOther: true,
      },
      { key: "via", label: "How", type: "select", options: ["In-app", "Email"], keepsOther: true },
      OTHERWISE,
    ],
    defaults: { to: TO_STARTER, via: "In-app" },
  },
  delay: {
    label: "Wait",
    help: "Pause before the next step",
    about: "The work pauses here for the time you set, then goes on with the next step.",
    note: FOR_PEOPLE,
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
    about: "Opsdesk cannot repeat steps yet. A task stops when it comes to this step, so take the step out of the workflow.",
    note: FOR_PEOPLE,
    icon: Repeat,
    fields: [{ key: "over", label: "For each", type: "text", placeholder: "Attachment in the email" }],
    defaults: { over: "" },
  },
  handoff: {
    label: "Hand off",
    help: "Pass the task to another agent",
    about: "This agent's part ends here. The task moves to another agent, which starts its own workflow from the top.",
    note: FOR_PEOPLE,
    icon: ArrowRightLeft,
    fields: [
      { key: "agent", label: "Pass the task to", type: "agent" },
      {
        key: "note",
        label: "Note for the next agent",
        type: "textarea",
        placeholder: "Invoice is posted. Raise the payment for the vendor.",
      },
      OTHERWISE,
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
    hint: "Words from Gmail's search box. Leave empty to start for every new email in the inbox. Needs Gmail connected and ticked under this agent's apps. Opsdesk looks about once a minute.",
  },
  "New row in a sheet": {
    label: "Sheet link",
    placeholder: "https://docs.google.com/spreadsheets/d/…",
    hint: "Open the tab in Google Sheets and paste its address. The first row is read as headings. Needs Google Sheets connected and ticked under this agent's apps.",
  },
  "New file in folder": {
    label: "Folder name",
    placeholder: "Invoices",
    hint: "The name the folder was shared under on the office computer. Leave empty to start for a new file in any shared folder. Needs Local folders connected and ticked under this agent's apps. Files that are in the folder already start nothing.",
  },
  // No longer offered. A workflow that was saved with it still says why nothing starts.
  "On a schedule": {
    hint: "Opsdesk does not read a schedule from here. Add a repeating task for this agent instead, or choose another way to start.",
  },
  "Started by hand": { hint: "Starts when someone adds a task for this agent, in the workspace or in chat." },
};

const SENDING: Record<string, string> = {
  "Save as draft": "Saved in Gmail's Drafts when Gmail is among this agent's apps. Nothing is sent.",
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
  WhatsApp: "Opsdesk cannot send WhatsApp messages, so a task stops at this step. Choose In-app or Email.",
};

const CANNOT_BE_DONE: Record<string, string> = {
  [STOP_AND_ASK]:
    "The task waits, and says what is missing. A person adds it and has the step done again, or lets the task go on without it.",
  [LEAVE_IT_OUT]:
    "The task goes on with the next step and says that this one was left out. Only for a step that nothing after it depends on.",
};

export function fieldNote(kind: NodeKind, key: string, config: Record<string, string>): FieldNote {
  if (key === OTHERWISE.key) return { hint: CANNOT_BE_DONE[config.otherwise ?? ""] ?? CANNOT_BE_DONE[STOP_AND_ASK] };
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

const STARTS: Record<string, string> = {
  "New email arrives": "When a new email arrives",
  "New file in folder": "When a new file is put in the folder",
  "New row in a sheet": "When a row is added to the sheet",
  "Started by hand": "When someone gives it a task",
};

const WAITS_FOR: Record<string, string> = {
  "An admin or the owner": "Waits for an admin or the owner to approve",
  "The owner": "Waits for the owner to approve",
};

/** The names a step's summary needs: its values are ids. */
export interface StepNames {
  agent: (id: string) => string | undefined;
}

/**
 * What a step will do, in one line, for its card on the canvas. It says what the step's settings say and
 * no more: an empty instruction is not an empty step, because the agent then goes by its own description
 * and by what the task asks.
 */
export function stepSummary(step: Pick<WorkflowNode, "kind" | "config">, names: StepNames): string {
  const config = step.config;
  const said = (key: string) => config[key]?.trim() ?? "";
  switch (step.kind) {
    case "trigger":
      return STARTS[said("source")] ?? said("source");
    case "action":
      return said("instruction") || "Goes by the agent's job description and what the task asks";
    case "condition":
      return said("rule") || "No question yet";
    case "approval":
      return WAITS_FOR[said("approver")] ?? "Waits for a manager, an admin or the owner to approve";
    case "message":
      return config.channel === "Chat" ? "Writes a draft into the task's result" : `Writes an email. ${said("send") || "Save as draft"}.`;
    case "notification": {
      const to = said("to") || TO_STARTER;
      const offered = NODE_SPECS.notification.fields[0]?.options?.includes(to);
      const whom = offered ? `${to.charAt(0).toLowerCase()}${to.slice(1)}` : to;
      return `Tells ${whom}${said("via") === "Email" ? ", by email too" : ""}`;
    }
    case "delay": {
      const amount = said("amount");
      const unit = (said("unit") || "Hours").toLowerCase();
      return amount ? `Waits ${amount} ${amount === "1" ? unit.replace(/s$/, "") : unit}` : "No waiting time yet";
    }
    case "loop":
      return "Stops here: Opsdesk cannot repeat steps yet";
    case "handoff":
      return `Passes the task to ${names.agent(said("agent")) ?? "an agent you have not chosen yet"}`;
  }
}

/** What the list of steps offers. A task stops at a loop step, which Opsdesk cannot do, so it is not offered; one that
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

/**
 * The steps that come after `from` along the lines, `from` itself included. When a step is put in before
 * `from`, these are the ones that make room for it. `except` is never among them, even where a line leads
 * back to it.
 */
export function stepsFrom(edges: Pick<Workflow["edges"][number], "source" | "target">[], from: string, except?: string): Set<string> {
  const found = new Set<string>();
  const waiting = [from];
  while (waiting.length > 0) {
    const id = waiting.pop()!;
    if (id === except || found.has(id)) continue;
    found.add(id);
    for (const edge of edges) if (edge.source === id) waiting.push(edge.target);
  }
  return found;
}

/**
 * Where a scroll bar's thumb stands. `content` is where the steps begin and end and `view` the part of the
 * canvas on screen, both in the canvas's own measure. The bar stands for everything from `low` to `high`:
 * the steps, and the part on screen where that lies beyond them. `at` and `size` are parts of the bar's
 * length, from 0 to 1. Nothing when all of it is on screen: there is nowhere to scroll to.
 */
export function scrollThumb(
  content: [number, number],
  view: [number, number],
): { at: number; size: number; low: number; high: number } | null {
  const low = Math.min(content[0], view[0]);
  const high = Math.max(content[1], view[1]);
  const size = (view[1] - view[0]) / (high - low);
  if (!(size > 0) || size > 0.995) return null;
  return { at: (view[0] - low) / (high - low), size, low, high };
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
  agent: Pick<Agent, "tools">,
  kindOf: (toolId: string) => string | undefined = (toolId) => toolId,
): Workflow {
  const firstTool = agent.tools[0] ?? "";
  const starts = TRIGGER_BY_TOOL[kindOf(firstTool) ?? ""] ?? "Started by hand";
  const trigger = makeNode("trigger", 0, 120, { title: starts, config: { source: starts, detail: "" } });
  const work = makeNode("action", 320, 120, {
    title: "Do the work",
    // No instruction of its own: the agent goes by its job description, which it is told with every step.
    config: { tool: firstTool, instruction: "" },
  });
  const report = makeNode("notification", 640, 120, { title: "Report back", config: { to: TO_STARTER, via: "In-app" } });
  return {
    nodes: [trigger, work, report],
    edges: [link(trigger.id, work.id), link(work.id, report.id)],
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
