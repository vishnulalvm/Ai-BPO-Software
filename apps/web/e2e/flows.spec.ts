import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { API_URL } from "./env";
import { attach, invoice } from "./files";
import { showTab } from "./task";

/**
 * A flow, "Supplier bills": one agent checks a bill that was uploaded as a PDF, a person looks, a second agent
 * writes to the supplier and a third puts the bill in an Excel file. What the agents say is the stand-in model's
 * (e2e/model.mjs). Change both together.
 */

/** Three agents, one after the other: the worker gives each of their steps a second. */
const RUN = { timeout: 45_000 };
const api = (path: string) => `${API_URL}/api/v1${path}`;
const made: { id: string; version: number }[] = [];

async function asCompany(request: APIRequestContext) {
  const me = await (await request.get(api("/me"))).json();
  return { "X-Company-ID": me.memberships[0].company.id as string };
}

/** An agent with one step of its own after the start. */
async function agent(request: APIRequestContext, name: string, kind: string, title: string, config: Record<string, string>) {
  const headers = await asCompany(request);
  const company = await (await request.get(api("/company"), { headers })).json();
  const node = { description: "", y: 120 };
  const created = await request.post(api("/agents"), {
    headers: { ...headers, "Idempotency-Key": randomUUID() },
    data: {
      name,
      description: "Does its stage of the supplier bills.",
      departmentId: company.departments[0].id,
      provider: "claude",
      approvalPolicy: "selected",
      icon: "receipt",
      hue: "teal",
      tools: [],
      workflow: {
        nodes: [
          { ...node, id: "start", kind: "trigger", title: "Task received", x: 0, config: { source: "Manual", detail: "" } },
          { ...node, id: "work", kind, title, x: 320, config },
        ],
        edges: [{ id: "e1", source: "start", target: "work", sourceHandle: null }],
      },
    },
  });
  expect(created.status(), await created.text()).toBe(201);
  made.push((await created.json()).agent);
}

// The tests that follow find the company as it was: no flow, and no more agents at work than before.
test.afterAll(async ({ request }) => {
  const headers = await asCompany(request);
  for (const flow of (await (await request.get(api("/flows"), { headers })).json()) as { id: string }[])
    await request.delete(api(`/flows/${flow.id}`), { headers });
  for (const one of made) await request.patch(api(`/agents/${one.id}`), { headers, data: { version: one.version, enabled: false } });
});

async function stage(page: Page, at: number, name: string, agentName: string, leaves: string, then?: string) {
  const card = page.getByRole("main").locator("form ol > li").nth(at);
  await card.getByLabel("Stage", { exact: true }).fill(name);
  await card.getByLabel("Who does it").selectOption({ label: agentName });
  await card.getByLabel("What must be there when it is done").fill(leaves);
  if (then) await card.getByLabel("Then", { exact: true }).selectOption({ label: then });
}

test("a supplier's bill goes from a PDF to an email draft and an Excel file, with a person who looks in between", async ({
  page,
  request,
}) => {
  test.setTimeout(150_000);
  const stamp = Date.now();
  const [checker, writer, keeper] = [`Bill Checker ${stamp}`, `Supplier Mail ${stamp}`, `Book Keeper ${stamp}`];
  await agent(request, checker, "action", "Check the bill", { tool: "", instruction: "" });
  await agent(request, writer, "message", "Write to the supplier", { channel: "Email", send: "Save as draft" });
  await agent(request, keeper, "action", "Enter the bill as an Excel file", { tool: "", instruction: "" });

  // Made as a list of stages. The third one is added first in the wrong place, and dragged to the end.
  await page.goto("/#/agents");
  await page.getByRole("group", { name: "Show agents as" }).getByRole("button", { name: "Flows" }).click();
  await page.getByRole("button", { name: "Make a flow" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Supplier bills");
  await page.getByLabel(/^What it is for/).fill("Checks a supplier's bill, writes to the supplier and puts it in the books.");
  await page.getByRole("button", { name: "Add a stage" }).click();
  await stage(
    page,
    0,
    "Check the bill",
    checker,
    "What is wrong with the bill, or that it is right.",
    "A manager, admin or owner looks first",
  );
  await stage(page, 1, "Update the books", keeper, "The bill in an Excel file.");
  await stage(page, 2, "Write to the supplier", writer, "The email to the supplier, as a draft.");
  const grip = (await page.getByRole("button", { name: /^Move Update the books/ }).boundingBox())!;
  const below = (await page.getByRole("button", { name: /^Move Write to the supplier/ }).boundingBox())!;
  await page.mouse.move(grip.x + grip.width / 2, grip.y + grip.height / 2);
  await page.mouse.down();
  await page.mouse.move(below.x + below.width / 2, below.y + below.height + 40, { steps: 12 });
  await page.mouse.up();
  await expect(page.getByLabel("Stage", { exact: true }).last()).toHaveValue("Update the books");
  await page.screenshot({ path: "test-results/flow-form.png", fullPage: true });
  await page.getByRole("button", { name: "Create flow" }).click();
  const chain = page.getByRole("list", { name: "The stages of Supplier bills" }).getByRole("listitem");
  await expect(chain).toHaveCount(3);
  await expect(chain.first()).toContainText("A person looks");
  await page.screenshot({ path: "test-results/flow-list.png" });

  // It is given a task as an agent is, with the bill.
  const bill = invoice(stamp);
  const title = `Bill ${stamp} from Sharma Traders`;
  await page.getByRole("button", { name: "Give it a task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should be done?").fill(title);
  await attach(form.getByLabel("Files for the task"), bill.file, form);
  await page.screenshot({ path: "test-results/flow-new-task.png" });
  await form.getByRole("button", { name: "Add task" }).click();
  await page.getByRole("button", { name: "See its tasks" }).click();

  // The first stage is done, and nothing goes on before a person has looked.
  const row = page.getByRole("row", { name: new RegExp(title) });
  const cell = (at: number) => row.getByRole("cell").nth(at);
  await expect(cell(0)).toContainText("Waits for you", RUN);
  await expect(cell(0)).toContainText(bill.number);
  await expect(cell(1)).toContainText("Not begun");
  await page.screenshot({ path: "test-results/flow-board.png" });
  await row.getByRole("button", { name: "Look and decide" }).click();
  const drawer = page.getByRole("dialog", { name: new RegExp(title) });
  const request1 = drawer.getByRole("region", { name: "Approval request" });
  await expect(request1.getByText(`The stand-in model read invoice ${bill.number}`, { exact: false })).toBeVisible();
  await page.waitForTimeout(400); // the panel has slid in
  await page.screenshot({ path: "test-results/flow-task.png" });

  // Not right yet: the person says what must change, and the agent works from those words.
  await request1.getByRole("button", { name: "Send back" }).click();
  await request1.getByLabel("What must change?").fill("Name the supplier too.");
  await page.screenshot({ path: "test-results/flow-send-back.png" });
  await request1.getByRole("button", { name: "Send back to “Check the bill”" }).click();
  await expect(request1.getByText("as it was told: Name the supplier too.", { exact: false })).toBeVisible(RUN);
  const stages = drawer.getByRole("list", { name: "Stages" }).getByRole("listitem");
  await expect(stages.first()).toContainText(/Round 2/);
  await request1.getByRole("button", { name: "Approve" }).click();

  // The other two go on by themselves, each with what the one before it left.
  await expect(drawer.getByRole("heading", { name: "Result" })).toBeVisible(RUN);
  await expect(drawer.getByText("The bill is in", { exact: false }).first()).toBeVisible(RUN);
  await expect(stages.nth(1)).toContainText("This draft was written by the stand-in model");
  const file = drawer.getByRole("tabpanel", { name: "Overview" }).getByRole("button", { name: new RegExp(`^Bills ${stamp}\\.xlsx`) });
  await expect(file).toBeVisible();
  await page.screenshot({ path: "test-results/flow-done.png" });
  await file.click();
  const viewer = page.getByRole("dialog", { name: `Bills ${stamp}.xlsx` });
  await expect(viewer.getByText("₹1,56,000.50")).toBeVisible();
  await viewer.getByRole("button", { name: "Close file" }).click();
  await showTab(drawer, "Steps");
  await expect(drawer.getByText("The flow went on with “Update the books”")).toBeVisible();
  await drawer.getByRole("button", { name: "Close task details" }).click();

  // Counted as finished, and folded away.
  await expect(page.getByRole("list", { name: "How Supplier bills stands" })).toContainText(/1\s*finished this week/);
  await expect(row).toHaveCount(0);
  await page.getByRole("button", { name: /^1.finished task$/ }).click();
  await expect(cell(2)).toContainText("Done");

  // On a phone each task is a card with the stage it is in, and the others when they are asked for.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Show all 3 stages" }).click();
  await expect(cell(0)).toBeVisible();
  await page.screenshot({ path: "test-results/flow-phone.png" });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
