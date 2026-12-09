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
export const settings: Omit<Settings, "version" | "fileRetentionDays"> = {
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
      label: "Payments and postings above a set amount",
      detail: "Any accounting entry, payment or purchase order above this value waits for a person.",
      enabled: true,
      threshold: 100000,
    },
    {
      id: "rule-new-vendor",
      label: "First transaction with a new vendor",
      detail: "The first invoice or purchase order for a vendor that is not in the vendor master.",
      enabled: true,
    },
    {
      id: "rule-external-email",
      label: "Emails sent to customers",
      detail: "Agents draft replies. A person reviews them before they are sent.",
      enabled: false,
    },
    {
      id: "rule-hr",
      label: "Leave and attendance changes",
      detail: "Leave approvals and manual attendance corrections.",
      enabled: true,
    },
  ],
  notifications: { approvals: true, failures: true, dailyDigest: true, integrationAlerts: false },
  defaultProvider: "claude",
  enabledProviders: { claude: true, openai: true, gemini: false },
  billingMode: "managed",
};
