import type { Integration } from "../types";
import { ago } from "./clock";

// Whether one can be connected is the server's to say: it depends on what that server is registered with.
export const integrations: Omit<Integration, "connectable" | "setup">[] = [
  {
    id: "gmail",
    kind: "gmail",
    name: "Gmail",
    description: "Read invoices, orders and enquiries from a mailbox, and save reply drafts.",
    // A real connection now: the demo company has none until somebody signs in at Google.
    status: "not_connected",
    permissions: [
      "Read the messages and attachments of this mailbox",
      "Save drafts in this mailbox",
      "Send a message only after a person approved it",
    ],
  },
  {
    id: "sheets",
    kind: "sheets",
    name: "Google Sheets",
    description: "Read order books, rosters and request forms. Add rows and write reports.",
    status: "not_connected",
    permissions: ["Read the spreadsheets of this account", "Add and change rows in them", "No access to other Drive files"],
  },
  {
    id: "excel",
    kind: "excel",
    name: "Microsoft Excel",
    description: "Work with workbooks stored in OneDrive or SharePoint.",
    status: "not_connected",
    permissions: ["Read selected workbooks", "Write to selected workbooks"],
  },
  {
    id: "tally",
    kind: "tally",
    name: "Tally",
    description: "Look up ledgers, vouchers and stock in the company's books, and post vouchers after approval.",
    // Real now: it is connected when the company's office computer runs Opsdesk Connector and is paired.
    status: "not_connected",
    permissions: [
      "Read ledgers, vouchers and stock items of the company that is open in Tally",
      "Post purchase, sales, payment, receipt and journal vouchers",
      "Nothing in Tally is changed or deleted, and no other company's books are opened",
    ],
  },
  {
    id: "erp",
    kind: "erp",
    name: "Generic ERP",
    description: "Connect an ERP through its REST API or a scheduled file exchange.",
    status: "not_connected",
    permissions: ["Read master data", "Read and create transactions"],
  },
  {
    id: "crm",
    kind: "crm",
    name: "CRM",
    description: "Look up customers, orders and enquiries. Update lead status and owners.",
    status: "attention",
    account: "Northstar sales workspace",
    lastSyncAt: ago(200),
    note: "Sign-in expired about 3 hours ago. Tasks that need the CRM will fail until it is reconnected.",
    permissions: ["Read contacts, orders and enquiries", "Update lead status and owner"],
  },
  {
    id: "folders",
    kind: "folders",
    name: "Local folders",
    description: "Take in files that are put in the office's shared folders, and save files there.",
    status: "not_connected",
    permissions: [
      "Read the files in the folders that were shared at the office computer",
      "Save new files in those folders",
      "No other folder is opened, and no file is changed or deleted",
    ],
  },
];
