import type { Company, Settings, UsageRecord } from "../types";
import { SEED_NOW } from "./clock";

export const company: Omit<Company, "version"> = {
  id: "northstar",
  name: "Northstar Distribution",
  industry: "Wholesale distribution, packaging and industrial supplies",
  location: "Pune, Maharashtra",
  timezone: "Asia/Kolkata (IST)",
  currency: "INR",
  departments: [
    { id: "finance", name: "Finance" },
    { id: "sales", name: "Sales" },
    { id: "procurement", name: "Procurement" },
    { id: "warehouse", name: "Warehouse" },
    { id: "people", name: "People" },
    { id: "support", name: "Customer support" },
    { id: "logistics", name: "Logistics" },
  ],
  user: { name: "Meera Kulkarni", role: "Operations manager", email: "meera@northstar.example" },
};

const period = new Intl.DateTimeFormat("en-IN", { month: "long", year: "numeric" }).format(new Date(SEED_NOW));

export const usage: UsageRecord = {
  periodLabel: period,
  actionsUsed: 7420,
  actionsLimit: 10000,
  cost: 18640,
  byAgent: [
    { agentId: "accounts", actions: 2310 },
    { agentId: "support", actions: 1640 },
    { agentId: "sales", actions: 1180 },
    { agentId: "inventory", actions: 960 },
    { agentId: "purchase", actions: 720 },
    { agentId: "hr", actions: 380 },
    { agentId: "dispatch", actions: 230 },
  ],
};

// How long files are kept is not part of the demo: a company starts with "until somebody removes them".
export const settings: Omit<Settings, "version" | "fileRetentionDays" | "hierarchy"> = {
  statusLabels: {
    queued: "Queued",
    running: "Running",
    waiting_approval: "Waiting for approval",
    paused: "Paused",
    completed: "Completed",
    failed: "Failed",
    rejected: "Rejected",
    cancelled: "Cancelled",
  },
  approvalRules: [
    {
      id: "rule-amount",
      label: "Entries and payments above an amount",
      detail: "An entry in the books or a payment above this amount waits for a person.",
      enabled: true,
      actions: ["posting", "payment"],
      threshold: 100000,
      parties: "any",
      partyNames: [],
      approver: "manager",
      approvalsNeeded: 1,
    },
    {
      id: "rule-new-vendor",
      label: "First time with a vendor or customer",
      detail: "An entry or payment for a party that Opsdesk has done nothing with before.",
      enabled: true,
      actions: ["posting", "payment"],
      parties: "new",
      partyNames: [],
      approver: "manager",
      approvalsNeeded: 1,
    },
    {
      id: "rule-external-email",
      label: "Emails that are sent",
      detail: "The agent writes the email. A person reads it before it goes out.",
      enabled: true,
      actions: ["email"],
      parties: "any",
      partyNames: [],
      approver: "manager",
      approvalsNeeded: 1,
    },
    {
      id: "rule-sheet",
      label: "Changes to a spreadsheet",
      detail: "Rows an agent adds and cells it changes in Google Sheets or Excel.",
      enabled: false,
      actions: ["sheet"],
      parties: "any",
      partyNames: [],
      approver: "manager",
      approvalsNeeded: 1,
    },
  ],
  notifications: { approvals: true, failures: true, dailyDigest: true, integrationAlerts: false, usage: true },
  defaultProvider: "claude",
  enabledProviders: { claude: true, openai: true, gemini: false },
  billingMode: "managed",
};
