import { expect, test, type Page } from "@playwright/test";
import { chooseAgent } from "./agents";
import { MCP_URL } from "./env";
import { attach } from "./files";
import { shown } from "./task";

/**
 * An agent's settings: a person creates an agent in one window, with a job description written as Markdown,
 * a skill, a file it keeps and the tools of an MCP server (a pretend ticket desk, apps/api/tests/mcp_server.py),
 * and the agent then works with them. It answers through the stand-in model (e2e/model.mjs): "What is your
 * job" is answered with the job it was told, "Which tickets are about …" is looked up at the ticket desk,
 * and a task called "Open a ticket for …" opens one there. Change both together.
 */

/** How long a run of a few steps may take: the worker gives each working step a second (see `workerEnv`). */
const RUN = { timeout: 30_000 };

async function ask(page: Page, agent: string, text: string) {
  await page.goto("/#/chat");
  await chooseAgent(page, agent);
  await page.getByLabel("Message to your agents").fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page).toHaveURL(/#\/chat\/.+/);
}

test("an agent gets its job, a skill, a file and an MCP server in its settings, and works with them", async ({ page }) => {
  // From the empty settings to a finished task: longer than a test's usual time on a computer that is busy.
  test.setTimeout(90_000);
  const stamp = Date.now();
  const name = `Desk Agent ${stamp}`;
  const desk = `Ticket desk ${stamp}`;
  const skill = `Write a good ticket ${stamp}`;

  // A new agent opens at its settings, which are a window of their own.
  await page.goto("/#/agents/new");
  const settings = page.getByRole("dialog", { name: "Agent settings" });
  const tab = (label: RegExp) => settings.getByRole("tab", { name: label });
  await settings.getByLabel("Name", { exact: true }).fill(name);

  // The job description is a document, written beside a view of how it reads.
  await settings.getByRole("button", { name: "Write it" }).click();
  const editor = page.getByRole("dialog", { name: "Job description and rules" });
  await editor
    .getByRole("textbox", { name: "Job description and rules" })
    .fill(`# Your work\nYou keep the ticket desk ${stamp}.\n\n## Rules\n- Never close a ticket without asking.`);
  await expect(editor.getByRole("heading", { name: "Your work" })).toBeVisible();
  await editor.getByRole("button", { name: "Done" }).click();
  await expect(settings.getByRole("heading", { name: "Your work" })).toBeVisible();

  await tab(/^Skills/).click();
  await settings.getByRole("button", { name: "New skill" }).click();
  const writing = page.getByRole("dialog", { name: "New skill" });
  await writing.getByLabel("Name", { exact: true }).fill(skill);
  await writing.getByLabel("When to use it").fill("When a ticket is opened.");
  await writing.getByLabel("Guide").fill("Say what is broken and where.");
  await writing.getByRole("button", { name: "Add skill" }).click();
  await expect(settings.getByRole("checkbox", { name: new RegExp(skill) })).toBeChecked();

  await tab(/^Context/).click();
  const file = { name: `floors-${stamp}.md`, mimeType: "text/markdown", buffer: Buffer.from("# Floors\nThe printer is on the second.") };
  await attach(settings.getByLabel("Files for this agent"), file, settings);

  await tab(/^Tools and MCP/).click();
  await settings.getByRole("button", { name: "Add MCP server" }).click();
  const adding = page.getByRole("dialog", { name: "Add an MCP server" });
  await adding.getByLabel("Web address").fill(MCP_URL);
  await adding.getByLabel(/^Name/).fill(desk);
  await adding.getByRole("button", { name: "Add server" }).click();
  await expect(settings.getByRole("checkbox", { name: new RegExp(desk) })).toBeChecked();
  // A tool counts as changing something until a person agrees with the server that it only looks things up.
  await expect(settings.getByLabel("What agents may do with Find tickets")).toHaveValue("change");
  await settings.getByRole("button", { name: "It only looks things up" }).click();
  await expect(settings.getByLabel("What agents may do with Find tickets")).toHaveValue("look");
  await settings.getByRole("button", { name: "Create agent" }).click();
  await expect(settings).toBeHidden();

  // All of it is there after the page is loaded again.
  await page.goto("/#/agents");
  await page.reload();
  await page.getByRole("link", { name }).click();
  await page.getByRole("button", { name: "Agent settings" }).click();
  await expect(settings.getByRole("heading", { name: "Your work" })).toBeVisible();
  for (const label of ["Tools and MCP 1", "Skills 1", "Context 1"]) await expect(settings.getByRole("tab", { name: label })).toBeVisible();
  await settings.getByRole("button", { name: "Close", exact: true }).last().click();

  // The agent is told its job as the document it is, and looks things up at the ticket desk without asking.
  await ask(page, name, "What is your job?");
  await expect(page.getByText(`You keep the ticket desk ${stamp}.`)).toBeVisible();
  await ask(page, name, `Which tickets are about lamp ${stamp}?`);
  await expect(page.getByText("The ticket desk says: No ticket.")).toBeVisible();

  // Opening one changes something there: a person reads all that would be sent, and says yes.
  const broken = `the lamp ${stamp}`;
  const title = `Open a ticket for ${broken}`;
  await page.goto("/#/board");
  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should the agent do?").fill(title);
  await form.getByLabel("Agent", { exact: true }).selectOption({ label: name });
  await form.getByRole("button", { name: "Add task" }).click();
  await page.getByRole("button", { name: title, exact: true }).first().click();
  const drawer = page.getByRole("dialog", { name: new RegExp(title) });
  const sent = drawer.getByRole("region", { name: "What it would send" });
  await expect(sent.getByText(`What it would send to ${desk}, with “Open a ticket”`)).toBeVisible(RUN);
  await expect(sent.getByText(broken, { exact: true })).toBeVisible();
  await drawer.getByRole("button", { name: "Approve" }).click();
  await shown(drawer, "Task completed", { ...RUN });
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();

  await ask(page, name, `Which tickets are about lamp ${stamp}?`);
  await expect(page.getByText(`The ticket desk says: ${broken}`)).toBeVisible();
});
