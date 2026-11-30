import type { ActivityEvent, ActivityType, EventTone } from "../types";
import { ago } from "./clock";

type Row = [minutesAgo: number, type: ActivityType, outcome: EventTone, agentId: string | null, taskId: string | null, message: string];

const rows: Row[] = [
  [1, "task", "info", "inventory", "INV-5540", "Stock updated for 3 of 5 goods received notes"],
  [2, "task", "success", "accounts", "ACC-7842", "Invoice KPL/3391 validated, no duplicate found"],
  [5, "approval", "warning", "accounts", "ACC-7839", "Approval requested to post a ₹1,84,500 invoice"],
  [6, "task", "info", "sales", "SAL-3311", "6 of 15 leads enriched"],
  [11, "approval", "warning", "purchase", "PUR-1024", "Approval requested to send purchase order PO-1024"],
  [18, "task", "failure", "support", "SUP-2207", "Task stopped: the CRM sign-in has expired"],
  [20, "integration", "failure", null, null, "CRM connection needs attention: sign-in expired"],
  [34, "approval", "warning", "hr", "HR-0912", "Approval requested for 3 leave requests"],
  [48, "task", "info", "accounts", "ACC-7842", "Started processing 18 supplier invoices"],
  [52, "approval", "warning", "accounts", "ACC-7836", "Approval requested for the ₹8,42,500 payment run"],
  [95, "task", "success", "dispatch", "DSP-0418", "9 e-way bills prepared and shared with transporters"],
  [140, "task", "warning", "inventory", "INV-5533", "Cycle count variance report paused by Meera Kulkarni"],
  [214, "task", "success", "accounts", "ACC-7820", "GST input credit summary written to Google Sheets"],
  [232, "task", "success", "inventory", "INV-5538", "12 low-stock items sent to the Purchase Agent"],
  [233, "approval", "success", "inventory", "INV-5538", "Meera Kulkarni approved sharing the low-stock list"],
  [251, "task", "success", "support", "SUP-2203", "22 tickets tagged and routed"],
  [286, "task", "success", "hr", "HR-0910", "Attendance synced for 28 of 28 staff"],
  [365, "task", "success", "sales", "SAL-3302", "Weekly sales report shared with the sales team"],
  [420, "agent", "info", "dispatch", null, "Dispatch Agent schedule changed to run twice a day"],
  [480, "system", "info", null, null, "Daily digest sent to meera@northstar.example"],
];

export const activity: ActivityEvent[] = rows.map(([minutes, type, outcome, agentId, taskId, message], i) => ({
  id: `EVT-${9000 - i}`,
  at: ago(minutes),
  type,
  outcome,
  agentId: agentId ?? undefined,
  taskId: taskId ?? undefined,
  message,
}));
