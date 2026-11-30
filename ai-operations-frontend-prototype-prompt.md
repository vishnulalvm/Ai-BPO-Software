
# AI Business Operations Platform --- Frontend Prototype Build Prompt

## Project objective

Build a polished, interactive **frontend-only prototype** of a
desktop-first AI Business Operations Platform.

The purpose is to demonstrate how a business owner or operations manager
can monitor AI agents, inspect tasks, approve or reject actions, and
understand what each agent is doing.

This is a showcase and product-validation prototype only. The user's
computer currently has limited disk space, so keep the project
lightweight and do not build or install any backend infrastructure.

## Important scope restrictions

Build **frontend only**.

-   No backend server.
-   No FastAPI.
-   No database.
-   No Temporal.
-   No LangGraph.
-   No real AI API calls.
-   No API keys or secrets.
-   No real Gmail, Tally, ERP, CRM or file-system integrations.
-   No Docker.
-   No cloud deployment.
-   No authentication provider.

Use realistic, locally defined mock data and simulate interactions in
the browser. Do not imply that agents are genuinely executing AI tasks.
Clearly label the experience as a prototype/demo where appropriate.

## Recommended frontend stack

-   React
-   TypeScript
-   Vite
-   Tailwind CSS
-   shadcn/ui components where useful
-   Lucide icons
-   Zustand or React Context for lightweight UI state
-   Recharts for simple charts, only if needed
-   Local mock data in TypeScript files

Use the package manager already present in the project. Avoid adding
large or unnecessary dependencies. Do not use Tauri yet; first make the
web UI responsive and ready to be embedded in a future Tauri desktop
shell.

## Product concept

The platform is a customizable AI operations workspace for businesses.

Different businesses have different departments, agents, workflows and
approval policies. Therefore, the UI must be data-driven. Do not
hardcode a fixed set of departments or agents into the page layout.

The prototype should demonstrate a sample company called **Northstar
Distribution**. Its departments and agents are demo data and should be
easy to replace.

## Main application layout

Create a professional desktop-first SaaS interface with:

-   A collapsible left sidebar.
-   A compact top bar with company switcher, global search,
    notifications and user profile.
-   A central content area.
-   A consistent design system with reusable components.
-   Responsive behavior for smaller screens, while prioritizing desktop.

Suggested sidebar navigation:

1.  Overview
2.  Agents
3.  Tasks
4.  Approvals
5.  Activity
6.  Integrations
7.  Reports
8.  Settings

Use a clean, modern enterprise visual style: light neutral background,
white surfaces, subtle borders, restrained shadows, clear typography,
compact spacing, and a restrained indigo/violet accent. Avoid excessive
gradients, oversized cards, visual clutter and decorative charts that do
not communicate useful information.

## Screen 1 --- Operations Overview

Show a concise summary of the business's AI operations.

Include: - Total agents - Agents currently working - Tasks running -
Tasks waiting for approval - Completed tasks today - Failed tasks - AI
usage/cost for the current billing period (mock value) - Recent activity
feed - Tasks requiring attention - Agent health/status summary

Use believable mock values. Make metric cards clickable so they navigate
to the relevant filtered screen.

## Screen 2 --- Agents Workspace

This is the primary screen and should be the most polished.

Create a workspace where each agent or department has its own
section/column, inspired by a task board.

Example demo agents: - Accounts Agent - Sales Operations Agent -
Purchase Agent - Inventory Agent - HR & Attendance Agent - Customer
Support Agent

Each agent section should show: - Agent name and icon -
Department/category - Online, idle, working, paused or
attention-required status - Current task - Number of queued tasks -
Number of completed tasks today - Small progress indicator where
applicable - Last activity time - A clear way to open agent details

Each task card should show: - Task title - Short description - Status -
Priority - Assigned agent - Created/updated time - Progress, if
running - Approval-needed indicator, if relevant

Provide filters for: - All agents - Working - Waiting for approval -
Idle - Failed / attention required

Also include search, sort and an obvious "Add agent" or "Configure
agents" action. These actions can open a functional demo modal.

Make the agent sections configurable from mock data. A customer should
conceptually be able to add, rename, reorder, disable or configure
agents without changing frontend source code.

## Screen 3 --- Task Detail Drawer

When a user clicks a task card, open a right-side detail drawer. Keep
the Agents Workspace visible behind it with a subtle overlay. Do not
navigate away from the board.

The drawer should be detailed and realistic.

Include:

### Task header

-   Task title
-   Task ID
-   Agent name
-   Department
-   Status
-   Priority
-   Created time
-   Last updated time

### Progress

-   Progress percentage
-   Current execution step
-   Progress timeline or stepper
-   Estimated remaining time (mock)

### Execution steps

Example invoice task: 1. Invoice received 2. Document extracted 3.
Vendor details validated 4. Duplicate check completed 5. Waiting for
approval 6. Accounting entry prepared 7. Completed

Show completed, current and pending steps distinctly.

### Input and output

-   Source document name
-   Source channel (email, uploaded file, folder, etc.)
-   Extracted invoice number
-   Vendor
-   Invoice date
-   Subtotal
-   Tax
-   Total
-   Validation result

### Activity / execution log

Show timestamped events such as: - Task created - Document retrieved -
Extraction completed - Validation passed - Approval requested

### Approval panel

If the task needs approval, show: - What action is being requested - Why
approval is required - Relevant extracted data - Approve and Reject
buttons - Optional comment field

Approving or rejecting must update the local mock state immediately and
show a toast/confirmation. Do not perform any real external action.

For non-approval tasks, show relevant actions such as Pause, Retry,
Cancel or View output, depending on status. Keep actions logically
enabled/disabled.

## Screen 4 --- Approvals Inbox

Create a dedicated approval queue.

Show: - Pending approvals - Requesting agent - Task name - Requested
action - Priority - Amount/value where relevant - Requested time -
Approve and Reject actions

Allow opening the task detail drawer from an approval item. After
approval/rejection, update the task and approval lists consistently
throughout the app.

## Screen 5 --- Agent Details

When an agent is opened, show: - Agent purpose and description - Current
status - Tasks completed today - Success/failure counts - Recent tasks -
Available tools/integrations - Configured model provider (mock) -
Approval policy - Agent activity history

Include an "Edit agent" modal with editable mock configuration: - Agent
name - Description - Department - Enabled/disabled - Model provider
selector (Claude, OpenAI, Gemini) - Approval policy (always require
approval / approval for selected actions / autonomous for permitted
low-risk actions) - Connected tools list

Do not expose or request actual API keys in the prototype.

## Screen 6 --- Integrations

Show integration cards for: - Gmail - Google Sheets - Microsoft Excel -
Tally - Generic ERP - CRM - Local folders

Each integration should show a demo state such as Connected, Not
connected or Needs attention. "Connect" should open a mock setup modal.
Clearly indicate that no real integration is taking place.

## Screen 7 --- Activity

Show a searchable, filterable chronological activity log across agents
and tasks. Include event type, agent, task, timestamp and outcome.

## Screen 8 --- Settings / Customization

Demonstrate that the platform can be customized to each business.

Include mock settings for: - Company profile - Departments - Agent
configuration - Task statuses - Approval rules - Notification
preferences - AI provider preferences - Usage and billing mode (BYOK or
platform-managed)

All settings should be local demo state only.

## Mock data requirements

Create separate typed mock data files, for example:

-   `src/data/company.ts`
-   `src/data/agents.ts`
-   `src/data/tasks.ts`
-   `src/data/approvals.ts`
-   `src/data/activity.ts`
-   `src/data/integrations.ts`

Use TypeScript interfaces/types for: - Company - Department - Agent -
Task - TaskStep - TaskEvent - Approval - Integration - UsageRecord

Include at least: - 6 agents - 15 tasks across different statuses - 4
pending approvals - 12 activity events - 6 integrations

Make the data realistic and internally consistent. For example, a task
in "Waiting for approval" must also appear in the Approvals Inbox.
Approving or rejecting it must remove it from pending approvals and
update its task state.

## Required interactions

The prototype must be genuinely interactive, not just a static
screenshot.

Implement: - Sidebar navigation - Agent filters - Task search - Task
card click to open detail drawer - Close drawer - Approve / reject
task - Approval inbox updates - Agent details view - Edit agent modal -
Add agent modal - Integration setup modal - Settings controls - Toast
feedback - Responsive sidebar behavior

Use a single source of truth for mock state so updates appear
consistently across screens. Persist demo changes in browser
localStorage if convenient, but do not add a database.

Provide a "Reset demo data" action in Settings.

## UX and design quality

Prioritize: - Clear information hierarchy - Readable task status and
priority - Compact but useful task cards - Excellent empty, loading and
error states - Accessible contrast and keyboard-friendly controls -
Consistent spacing, typography, icon sizes and button styles - Useful
tooltips for unfamiliar agent terms - Avoiding unnecessary animations

Use subtle transitions for drawer opening, modal opening and status
changes. Do not over-animate the interface.

## Suggested reusable components

-   `AppShell`
-   `Sidebar`
-   `Topbar`
-   `MetricCard`
-   `AgentSection`
-   `AgentCard`
-   `TaskCard`
-   `TaskDetailDrawer`
-   `TaskProgressStepper`
-   `ExecutionTimeline`
-   `ApprovalCard`
-   `ApprovalActions`
-   `AgentDetailsPanel`
-   `AgentConfigModal`
-   `IntegrationCard`
-   `StatusBadge`
-   `PriorityBadge`
-   `EmptyState`
-   `ConfirmDialog`

## Code quality requirements

-   Use strict TypeScript.
-   Keep components small and reusable.
-   Separate UI, mock data, types and state management.
-   Avoid giant components and duplicated state.
-   Use semantic HTML and accessible labels.
-   Do not create fake backend API services.
-   Add a clear README with run instructions and prototype limitations.
-   Ensure the project builds without TypeScript errors.
-   Test the main user journey manually.

## Main demo journey

The following journey must work smoothly:

1.  Open the Operations Overview.
2.  Navigate to Agents Workspace.
3.  Find the Accounts Agent processing invoices.
4.  Click a task card.
5.  Inspect the task detail drawer, execution steps, extracted invoice
    data and logs.
6.  Approve or reject the task.
7.  See the task status update in the board and Approvals Inbox.
8.  Open Agent Details and edit its demo configuration.
9.  Navigate to Integrations and open a mock connection dialog.
10. Reset the demo data.

## Final deliverables

Build: 1. A complete frontend prototype. 2. Typed and realistic mock
data. 3. Functional navigation, drawers, modals and approval
interactions. 4. A README explaining setup, commands, screens and
limitations. 5. A `FUTURE_IMPLEMENTATION.md` file documenting the
intended production architecture and future backend integration points.

Do not implement the production backend now. Keep the frontend
architecture clean so it can later connect to FastAPI APIs, a local
Python runtime, Temporal workflows, LangGraph agents, PostgreSQL and
cloud synchronization.

Before finishing: - Run the production build. - Fix all TypeScript and
build errors. - Confirm the main demo journey works. - Report what was
built, how to run it, and what is mocked.
