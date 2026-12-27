/**
 * A stand-in for Anthropic's Messages API, for the end-to-end tests.
 *
 * The worker and the API under test are the real ones: they build their prompts, call the official SDK and
 * read the answer. Only the address differs (OPSDESK_AI_BASE_URLS), so no test reaches a provider or needs a
 * key. The answers are fixed and say where they come from: nothing here passes for an agent's real work.
 *
 * A step of a task is asked for in one piece. An answer in a chat is asked for as a stream (`stream: true`)
 * and is sent the way the real API sends it, as server-sent events. What the stand-in does in a chat follows
 * from the person's message alone (see `chatAnswer`).
 *
 * Files: the stand-in opens an attached file with `read_file`, as a model would, and reads what Opsdesk then
 * hands it. From a PDF it takes the lines "Invoice No: …" and "Total: …" (the tests' own PDFs, e2e/files.ts,
 * keep their text unpacked, so no PDF reader is needed here).
 *
 * Tally: at a step with "Tally" in its name and `post_voucher` among its tools, the stand-in posts the invoice
 * that an earlier step read as a purchase from Sharma Traders, and reports what the tool answered.
 *
 * MCP: at a step of a task whose title begins with "Open a ticket for", the stand-in opens a ticket with the rest
 * of the title at the agent's ticket desk (apps/api/tests/mcp_server.py), and reports what the tool answered.
 *
 * Flows: at a step with "as an Excel file" in its own name (e2e/flows.spec.ts) the stand-in creates that file from
 * what the stages before it left. When a person sent the work back, its result says what it was told. For a task
 * with "entered wrongly" in its title that file has a wrong amount, until a check has named the right one. At a
 * check the stand-in opens the Excel file and compares its amount with the total that was read from the bill.
 *
 * Hierarchy: at a step where it can `delegate`, on a task whose title begins with "Split", the stand-in gives a
 * part to each of two agents that report to it (leads first), and writes one result when they have reported.
 */
import { createServer } from "node:http";

/**
 * Files the stand-in writes when it is asked for one, by the word that asks for it: "… as a PDF file" in a
 * task's title (its first working step creates it), "Make a PDF file …" in a chat.
 */
const QUOTATION = `**To:** Shree Balaji Traders

| Item | HSN | Amount |
|---|---|---:|
| Black pepper, 50 kg | 0904 | ₹31,000.00 |
| Cardamom, 10 kg | 0908 | ₹24,500.00 |
| **Total** | | **₹55,500.00** |

## Terms

1. Payment within 15 days
2. Delivery in 4 days
`;
const bill = (vendor, amount) => [vendor, "2026-12-02", amount];
const WRITES = {
  pdf: (name) => ({ name: "create_document", input: { name: `${name}.pdf`, title: name, text: QUOTATION } }),
  word: (name) => ({ name: "create_document", input: { name: `${name}.docx`, title: name, text: QUOTATION } }),
  text: (name) => ({ name: "create_document", input: { name: `${name}.txt`, title: name, text: QUOTATION } }),
  excel: (name, rows = [bill("Sharma Traders", "125000"), bill("Shree Balaji", "31000.50")]) => ({
    name: "create_spreadsheet",
    input: {
      name: `${name}.xlsx`,
      sheets: [
        {
          name: "Bills",
          columns: [
            { title: "Vendor", kind: "text", total: false },
            { title: "Date", kind: "date", total: false },
            { title: "Amount", kind: "rupees", total: true },
          ],
          rows,
        },
        { name: "Notes", columns: [{ title: "Note", kind: "text", total: false }], rows: [["Two bills are open."]] },
      ],
    },
  }),
};

const PORT = Number(process.argv[2] ?? 8012);
/** Keys this stand-in accepts: the server's own, and the one a test saves for the company. */
const KEYS = /^Bearer (e2e-platform-key|sk-e2e-[\w-]+)$/;

/** The names in a list of files as Opsdesk writes one: “invoice.pdf” (PDF, 1 page, 2 KB). */
const fileNames = (text) => [...text.matchAll(/“([^”]+)” \((?!no longer kept)/g)].map((match) => match[1]);

/** What the model was given since it last spoke: the results of its tools, and the files it opened. */
function given(body) {
  const from = body.messages.findLastIndex((message) => message.role === "assistant") + 1;
  const blocks = from ? body.messages.slice(from).flatMap((message) => (Array.isArray(message.content) ? message.content : [])) : [];
  return {
    // In a chat the turns before the person's newest message end with an answer too: only results count.
    asked: blocks.some((block) => block.type === "tool_result"),
    told: blocks.map((block) => (block.type === "tool_result" && typeof block.content === "string" ? block.content : "")).join("\n"),
    documents: blocks.filter((block) => block.type === "document"),
  };
}

/** The invoice number and the total in what was opened: a PDF as it is, or a file's text. */
function invoiceIn({ told, documents }) {
  const pages = documents.map((block) =>
    [
      ...Buffer.from(block.source.data, "base64")
        .toString("latin1")
        .matchAll(/\((.*?)\) Tj/g),
    ]
      .map((match) => match[1])
      .join("\n"),
  );
  const text = [...pages, told].join("\n");
  return { number: /^Invoice No: (.+)$/m.exec(text)?.[1], total: /^Total: (.+)$/m.exec(text)?.[1] };
}

/** The name of a tool of the agent's ticket desk, whatever the company called the server. */
const deskTool = (body, name) => (body.tools ?? []).find((tool) => tool.name.endsWith(`__${name}`))?.name;

const toolUse = (name, input) => ({ type: "tool_use", id: `toolu_e2e_${Date.now()}`, name, input });

/** A check in a flow: the amount in the Excel file against the total of the bill, which the agent read before. */
function checkOf(said, opened) {
  const file = /“([^”]+\.xlsx)” \(/.exec(said)?.[1];
  if (file && !opened.asked) return { tool: toolUse("read_file", { name: file, part: 1 }) };
  const entered = /Sharma Traders.*?([\d,]+(?:\.\d+)?)\s*$/m.exec(opened.told)?.[1];
  const total = /^Total: Rs ([\d,.]*\d)/m.exec(said)?.[1];
  const passes = Number(entered?.replaceAll(",", "")) === Number(total?.replaceAll(",", ""));
  const reason = `The file says Rs ${entered} and the bill says Rs ${total}.`;
  return { json: { settled: Boolean(entered && total), passes, reason, change: passes ? null : `${reason} Enter what the bill says.` } };
}

/** One answer of a step: a call of a tool, or the step's result as `{ json }`. */
function answerTo(body) {
  const said = body.messages
    .filter((message) => message.role === "user" && typeof message.content === "string")
    .map((message) => message.content)
    .join("\n");
  const shape = body.output_config?.format?.schema?.properties ?? {};
  const title = /^Title: (.*)$/m.exec(said)?.[1] ?? "the task";
  // "Files attached to the task:", or "Files that came with it, attached to the task:" when it came from outside.
  const name = fileNames(/^Files .*attached to the task:\n((?:- .*\n?)+)/m.exec(said)?.[1] ?? "")[0];
  const opened = given(body);
  const books = (body.tools ?? []).some((tool) => tool.name === "post_voucher") && /The step to do now: “[^”]*Tally[^”]*”/.test(said);
  if (books && !opened.asked) return { tool: toolUse("post_voucher", purchaseFrom(said)) };
  if (books) {
    const posted = /(Posted|Corrected): [^\n]*/.exec(opened.told)?.[0];
    const told = opened.told.replace(/<\/?material>/g, "").trim();
    return { json: { done: Boolean(posted), summary: posted ?? told, result: posted ?? null, fields: [], check: null } };
  }
  const ticket = /^Open a ticket for (.+)$/.exec(title)?.[1];
  if (ticket && deskTool(body, "open_ticket") && shape.fields) {
    if (!opened.asked) return { tool: toolUse(deskTool(body, "open_ticket"), { title: ticket }) };
    const told = opened.told.replace(/<\/?material>/g, "").trim();
    const done = told.startsWith("Done.");
    return { json: { done, summary: told, result: done ? told : null, fields: [], check: null } };
  }
  const canDelegate = (body.tools ?? []).some((tool) => tool.name === "delegate");
  if (canDelegate && title.startsWith("Split") && !opened.asked) return { tool: toolUse("delegate", { parts: partsFor(said, title) }) };
  if (said.includes("You split this step into parts")) {
    const from = [...said.matchAll(/^Agent: (.+)$/gm)].map((match) => match[1]);
    const result = `The stand-in model put ${from.length} reports together: ${from.join(" and ")}.`;
    return { json: { done: true, summary: "Read the reports of the team.", result, fields: [], check: null } };
  }
  if (shape.passes) return checkOf(said, opened);
  const step = /The step to do now: “([^”]*)”/.exec(said)?.[1] ?? "";
  if (/\bas an Excel file\b/.test(step) && (body.tools ?? []).some((tool) => tool.name === "create_spreadsheet")) {
    const file = /(Created|Replaced) “([^”]+)”/.exec(opened.told)?.[2];
    if (opened.asked && file)
      return { json: { done: true, summary: `Created “${file}”.`, result: `The bill is in “${file}”.`, fields: [], check: null } };
    const amount = /the bill says Rs ([\d,.]*\d)/.exec(said)?.[1].replaceAll(",", "") ?? "18100";
    const rows = title.includes("entered wrongly") ? [bill("Sharma Traders", amount)] : undefined;
    const input = WRITES.excel(`Bills ${/\d+/.exec(title)?.[0] ?? ""}`.trim(), rows).input;
    if (!opened.asked) return { tool: toolUse("create_spreadsheet", input) };
  }
  const wanted = /\bas an? (PDF|Word|text|Excel) file\b/i.exec(title)?.[1]?.toLowerCase();
  if (wanted && shape.fields && !opened.asked && (body.tools ?? []).some((tool) => tool.name === "create_document")) {
    if (name) return { json: { done: true, summary: "The file is there.", result: null, fields: [], check: null } };
    const made = WRITES[wanted](`Quotation ${/\d+/.exec(title)?.[0] ?? ""}`.trim());
    return { tool: toolUse(made.name, made.input) };
  }
  const created = /Created “([^”]+)”/.exec(opened.told)?.[1];
  if (wanted && created)
    return { json: { done: true, summary: `Created “${created}”.`, result: `The quotation is in “${created}”.`, fields: [], check: null } };
  // The first step of a task with a file opens it. Later steps work from what that one found.
  if (shape.fields && name && !opened.asked && !said.includes("Invoice number: ")) {
    return { tool: toolUse("read_file", { name, part: 1 }) };
  }
  return { json: stepResult(said, shape, title, name, opened) };
}

/** Two parts of a task, for agents named in the list of those who report to this one. */
function partsFor(said, title) {
  const list = /Agents who report to you and can be given parts of this step:\n((?:- .*\n?)+)/.exec(said)?.[1] ?? "";
  const names = [...list.matchAll(/^- ([^:]+):/gm)].map((match) => match[1]);
  names.sort((a, b) => Number(b.endsWith(" Lead")) - Number(a.endsWith(" Lead")));
  return names.slice(0, 2).map((agent, i) => ({
    agent,
    title: `Part ${i + 1} of ${title}`,
    instructions: `Do part ${i + 1} and report what you found.`,
    difficulty: i ? "difficult" : "simple",
  }));
}

/**
 * The purchase voucher for the invoice an earlier step read: what is owed to the supplier, and what was bought. A person
 * who asks for the task again can say "the total is Rs …": the voucher that is in the books then (W1) is corrected.
 */
function purchaseFrom(said) {
  const number = /Invoice number: (\S+)/.exec(said)?.[1] ?? "";
  const total = (/the total is Rs ([\d,]+\.\d\d)/.exec(said) ?? /Total: Rs ([\d,.]+)/.exec(said))?.[1].replaceAll(",", "") ?? "0";
  return {
    replaces: /^- W1: /m.test(said) ? "W1" : "",
    type: "Purchase",
    date: new Date().toISOString().slice(0, 10),
    party: "Sharma Traders",
    reference: number,
    reference_date: "",
    bill: "",
    number: "",
    narration: `Invoice ${number} from Sharma Traders`,
    lines: [
      { ledger: "Sharma Traders", debit: "", credit: total },
      { ledger: "Purchase Account", debit: total, credit: "" },
    ],
  };
}

function stepResult(said, shape, title, name, opened) {
  if (opened.asked) {
    const { number, total } = invoiceIn(opened);
    if (!number) return { done: false, summary: `Could not find an invoice number in “${name}”.`, result: null, fields: [], check: null };
    return {
      done: true,
      summary: `Opened “${name}” and read invoice ${number}.`,
      result: `The stand-in model read invoice ${number} from “${name}”.`,
      fields: [
        { label: "Invoice number", value: number },
        { label: "Total", value: total ?? "not stated" },
      ],
      check: null,
    };
  }
  // A condition: the first way out, which in the standard workflow leads to a person.
  if (shape.answer) return { settled: true, answer: shape.answer.enum[0], reason: "The stand-in model sends every task to a person." };
  if (shape.body) {
    return {
      ready: true,
      to: null,
      subject: `About: ${title}`,
      attach: fileNames(/^Files this message can carry[^\n]*\n<material>\n([\s\S]*?)\n<\/material>/m.exec(said)?.[1] ?? "").slice(0, 1),
      body: "Hello,\n\nThis draft was written by the stand-in model of the tests.\n\nRegards",
      note: "A draft from the stand-in model.",
    };
  }
  // Saving lacks a place to save in. The task stops there, until a person has it tried again and says something.
  if (said.includes("The step to do now: “Save the result”") && !said.includes("had it tried again and said: ")) {
    return { done: false, summary: "Nothing is connected to save the result to.", result: null, fields: [], check: null };
  }
  const words = said.includes("This task goes through the flow") && /What they said: “([^”]*)”/.exec(said)?.[1];
  return {
    done: true,
    summary: "Read the task and noted what it asks for.",
    result: words ? `The stand-in model did it again, as it was told: ${words}` : `The stand-in model read “${title}”.`,
    fields: [{ label: "Read by", value: "Stand-in model" }],
    check: null,
  };
}

/** The standing instructions of a request, which the SDK sends as text or as blocks of text. */
const systemOf = (body) =>
  Array.isArray(body.system) ? body.system.map((block) => block.text ?? "").join("\n") : String(body.system ?? "");

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const NUMBERS =
  "One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty";

/**
 * What an agent does in a chat:
 * - "Please …" is work: it creates a task with the message as its title and the message's files, and then says so.
 * - any other message that came with a file: it opens the first file and says which invoice it is.
 * - "Make a PDF file …" (or Word, text, Excel): it creates that file, named by the number in the message.
 * - "Remember …" is something to keep: it suggests the message as a note for the company's knowledge.
 * - "What do you know …" is answered with the company's notes it was given, as they stand in its instructions.
 * - "Your description should say …" is something that should change: it reports it as an improvement, with the
 *   rest of the message as its new instructions.
 * - "What is your job …" is answered with its job as it stands in its instructions.
 * - "Which tickets are about …" is looked up at the agent's ticket desk, a server it has over MCP.
 * - a message the person wrote about a task (Opsdesk says "while looking at task …"): it reads that task and
 *   says which one it is.
 * - "… slowly …" is answered a word at a time, slowly enough for a test to stop it.
 * - anything else is answered at once.
 *
 * The team designer (its instructions begin with "You are the team designer") proposes a team of two agents
 * when the message has "propose" in it, named after the number in the message, and asks a question otherwise.
 * With "lead" in that message too, the team is a lead and two agents that report to it. With "flow" in it the two
 * agents come with a flow through them, called "Supplier invoices" and the number.
 *
 * The Opsdesk assistant (its instructions begin with "You are the Opsdesk assistant") proposes to change the
 * company's location for "Move the company to <place>", says the first lines of what it was told about the
 * company for a message with "overview" in it, proposes a hierarchy for "Put the <agent> under the <agent>", and says who it is otherwise. It only proposes: the person
 * confirms the change on the card under its answer.
 *
 * A message is read first by the provider's smaller model, which is given the tools that look things up and
 * `hand_over` (apps/api: runtime/economy.py). The stand-in is both models: as the first reader it answers what
 * it can with the tools it was given, and hands over whatever needs a tool it was not given.
 */
function chatAnswer(body) {
  const answer = chatAnswerWithEveryTool(body);
  const mine = (body.tools ?? []).map((tool) => tool.name);
  const handsOver = mine.includes("hand_over") && answer.tool && !mine.includes(answer.tool.name);
  return handsOver ? { tool: { name: "hand_over", input: {} } } : answer;
}

/** What the person wrote last. */
function personSaid(body) {
  const theirs = body.messages.filter((message) => message.role === "user" && typeof message.content === "string");
  return [...String(theirs.at(-1)?.content).matchAll(/<task>\n([\s\S]*?)\n<\/task>/g)].at(-1)?.[1] ?? "";
}

function chatAnswerWithEveryTool(body) {
  const opened = given(body);
  if (systemOf(body).startsWith("You are the team designer")) return designerAnswer(body, opened);
  if (systemOf(body).startsWith("You are the Opsdesk assistant")) return assistantAnswer(body, opened);
  if (opened.asked) {
    // Its tools have run.
    const ref = /Created task (\S+)/.exec(opened.told)?.[1];
    if (ref) return { text: `I created task ${ref} for this. I am the **stand-in model** of the tests.` };
    const created = /Created “([^”]+)”/.exec(opened.told)?.[1];
    if (created) return { text: `Here is “${created}”. I am the **stand-in model** of the tests.` };
    const { number, total } = invoiceIn(opened);
    if (number) return { text: `I opened the file. It is invoice **${number}**, with a total of ${total ?? "nothing stated"}.` };
    if (opened.told.includes("under Settings, Improvements"))
      return { text: "I reported that. Someone decides about it under Settings, Improvements." };
    if (opened.told.includes("Kept as a suggestion")) return { text: "I suggested a note for that. It counts once it is approved." };
    if (/^Which tickets are about /m.test(String(personSaid(body)))) {
      return { text: `The ticket desk says: ${opened.told.replace(/<\/?material>/g, "").trim()}` };
    }
    const read = /^Reference: (\S+)\nTitle: (.*)\nStatus: (\S+)/m.exec(opened.told);
    if (read) return { text: `I read task ${read[1]}: “${read[2]}”. Its status is ${read[3]}.` };
    return { text: `The stand-in model's tool answered: ${opened.told.trim() || "nothing"}` };
  }
  // What the person wrote is the last thing in <task> tags, and the files it came with are named before it.
  const last = String(body.messages.at(-1).content);
  const asked = personSaid(body);
  const files = fileNames(/^Note from Opsdesk: the message came with these files: (.*)$/m.exec(last)?.[1] ?? "");
  const about = /^Note from Opsdesk: the person wrote this while looking at task (\S+), /m.exec(last)?.[1];
  if (about) return { tool: { name: "read_task", input: { reference: about } } };
  if (/^please\b/i.test(asked)) {
    const title = asked.split("\n")[0].slice(0, 80);
    return { tool: { name: "create_task", input: { title, description: asked, priority: "medium", files } } };
  }
  const wanted = /^make an? (pdf|word|text|excel) file\b/i.exec(asked)?.[1]?.toLowerCase();
  if (wanted) return { tool: WRITES[wanted](`Quotation ${/\d+/.exec(asked)?.[0] ?? ""}`.trim()) };
  if (files.length) return { tool: { name: "read_file", input: { name: files[0], part: 1 } } };
  if (/^remember\b/i.test(asked)) {
    const text = asked.replace(/^remember( that)?\s*/i, "");
    return { tool: { name: "suggest_note", input: { title: text.slice(0, 60), text, only_for_me: false } } };
  }
  if (/^your description should say\b/i.test(asked)) {
    const text = asked.replace(/^your description should say\s*/i, "");
    const input = { kind: "instructions", title: text.slice(0, 60), problem: asked, suggestion: `Say: ${text}`, new_instructions: text };
    return { tool: { name: "suggest_improvement", input } };
  }
  if (/^what is your job\b/i.test(asked)) {
    // A few words stand in a sentence, a document in a tag.
    const job = /<job_description>\n([\s\S]*?)\n<\/job_description>/.exec(systemOf(body))?.[1];
    return { text: job ?? /^Your job: .*$/m.exec(systemOf(body))?.[0] ?? "I was told no job." };
  }
  const word = /^which tickets are about (.+?)\??$/i.exec(asked)?.[1];
  if (word && deskTool(body, "find_tickets")) return { tool: { name: deskTool(body, "find_tickets"), input: { word } } };
  if (/^what do you know\b/i.test(asked)) {
    const notes = /<company_notes>\n([\s\S]*?)\n<\/company_notes>/.exec(systemOf(body))?.[1];
    return { text: notes ? `The company's notes say:\n\n${notes}` : "The company has no notes for me." };
  }
  if (/slowly/i.test(asked)) return { text: NUMBERS, gap: 150 };
  return { text: `This is the **stand-in model** of the tests. You wrote: “${asked}”` };
}

function assistantAnswer(body, opened) {
  if (opened.asked) {
    return opened.told.includes("Proposed, not done")
      ? { text: "I propose that change. Nothing happens until you confirm it below." }
      : { text: `The stand-in model's proposal was not kept: ${opened.told.replace(/<\/?material>/g, "").trim()}` };
  }
  const last = String(body.messages.at(-1).content);
  const asked = [...last.matchAll(/<task>\n([\s\S]*?)\n<\/task>/g)].at(-1)?.[1] ?? "";
  const place = /^move the company to (.+?)\.?$/i.exec(asked)?.[1];
  if (place) return { tool: { name: "change_company", input: { name: null, industry: null, location: place, timezone: null } } };
  const under = /^put the (.+) under the (.+?)\.?$/i.exec(asked);
  if (under) {
    const places = [{ agent: under[1], reports_to: under[2], level: null }];
    return { tool: { name: "arrange_agents", input: { hierarchy: "on", new_agents: [], places } } };
  }
  if (/overview/i.test(asked)) {
    const told = /The company as it stands now\n<material>\n([\s\S]*?)\n<\/material>/.exec(systemOf(body))?.[1] ?? "";
    const lines = told.split("\n").filter((line) => /^(Company|Tasks in all|Approval requests that wait)/.test(line));
    return { text: `The stand-in model was told this about the company:\n\n${lines.map((line) => `- ${line}`).join("\n")}` };
  }
  return { text: `This is the **stand-in model** of the tests, as the Opsdesk assistant. You wrote: “${asked}”` };
}

function designerAnswer(body, opened) {
  if (opened.asked) {
    return opened.told.includes("Kept as a proposal")
      ? {
          text: `I propose ${opened.told.includes("and the flow “") ? "a flow through " : ""}${opened.told.includes("Store Lead") ? "a lead and two agents that report to it" : "two agents: one takes the invoices in, the other prepares the payments"}. Open the proposal below.`,
        }
      : { text: `The stand-in model's proposal was not kept: ${opened.told.trim()}` };
  }
  const last = String(body.messages.at(-1).content);
  const asked = [...last.matchAll(/<task>\n([\s\S]*?)\n<\/task>/g)].at(-1)?.[1] ?? "";
  if (!/propose/i.test(asked)) return { text: "Which work repeats every week in your company?" };
  const mark = /\d{6,}/.exec(asked)?.[0] ?? "";
  const agent = (name, more) => ({
    name: `${name} ${mark}`.trim(),
    department: "Finance",
    job: `You are the ${name}. You do your steps and say what you found.`,
    approval: "always",
    connections: [],
    passes_to: "",
    level: "agent",
    reports_to: "",
    ...more,
  });
  if (/\blead\b/i.test(asked)) {
    const lead = `Store Lead ${mark}`.trim();
    const steps = (title) => [{ title, instruction: "Do it and say what you found." }];
    const agents = [
      agent("Store Lead", { level: "lead", steps: steps("Lead the work") }),
      agent("Shelf Agent", { reports_to: lead, steps: steps("Count the shelves") }),
      agent("Returns Agent", { reports_to: lead, steps: steps("Check the returns") }),
    ];
    const summary = "A store with a lead.";
    return { tool: { name: "propose_team", input: { summary, assumptions: [], questions: [], agents, flow: null } } };
  }
  const through = (name, who, leaves, looks) => ({ name, agent: `${who} ${mark}`.trim(), leaves, looks });
  const flow = {
    name: `Supplier invoices ${mark}`.trim(),
    purpose: "From an invoice to a payment.",
    stages: [
      through("Check the invoice", "Invoice Intake Agent", "What is wrong with the invoice, or that it is right.", "manager"),
      through("Prepare the payment", "Payment Agent", "What is paid, and when.", null),
    ],
  };
  return {
    tool: {
      name: "propose_team",
      input: {
        summary: "Supplier invoices arrive, are checked against the order and are paid after approval.",
        assumptions: ["An owner approves every payment."],
        questions: ["Which bank is used for payments?"],
        agents: [
          agent("Invoice Intake Agent", {
            steps: [{ title: "Check the invoice", instruction: "Compare it with the order." }],
            passes_to: `Payment Agent ${mark}`.trim(),
          }),
          agent("Payment Agent", {
            department: "Treasury",
            steps: [{ title: "Prepare the payment", instruction: "List what is to be paid and when." }],
          }),
        ],
        flow: /\bflow\b/i.test(asked) ? flow : null,
      },
    },
  };
}

/** Sends an answer the way the Messages API streams one. */
async function stream(response, body, { text, tool, gap = 10 }) {
  let open = true;
  response.on("close", () => (open = false));
  response.writeHead(200, {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    "request-id": `req_e2e_${Date.now()}`,
  });
  const say = (type, data) => open && response.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...data })}\n\n`);
  const usage = { input_tokens: 1200, output_tokens: 1 };
  const message = { id: `msg_e2e_${Date.now()}`, type: "message", role: "assistant", model: body.model, content: [] };
  say("message_start", { message: { ...message, stop_reason: null, stop_sequence: null, usage } });
  if (tool) {
    const block = { type: "tool_use", id: `toolu_e2e_${Date.now()}`, name: tool.name, input: {} };
    say("content_block_start", { index: 0, content_block: block });
    say("content_block_delta", { index: 0, delta: { type: "input_json_delta", partial_json: JSON.stringify(tool.input) } });
  } else {
    say("content_block_start", { index: 0, content_block: { type: "text", text: "" } });
    for (const [index, word] of text.split(" ").entries()) {
      if (!open) return; // the answer was stopped
      say("content_block_delta", { index: 0, delta: { type: "text_delta", text: index ? ` ${word}` : word } });
      await pause(gap);
    }
  }
  say("content_block_stop", { index: 0 });
  say("message_delta", { delta: { stop_reason: tool ? "tool_use" : "end_turn", stop_sequence: null }, usage: { output_tokens: 150 } });
  say("message_stop", {});
  response.end();
}

const send = (response, status, body) => {
  response.writeHead(status, { "Content-Type": "application/json", "request-id": `req_e2e_${Date.now()}` });
  response.end(JSON.stringify(body));
};

createServer((request, response) => {
  if (request.method === "GET") return send(response, 200, { ok: true });
  let raw = "";
  request.on("data", (chunk) => (raw += chunk));
  request.on("end", () => {
    if (request.url !== "/v1/messages")
      return send(response, 404, { type: "error", error: { type: "not_found_error", message: request.url } });
    if (!KEYS.test(request.headers.authorization ?? "")) {
      return send(response, 401, { type: "error", error: { type: "authentication_error", message: "invalid x-api-key" } });
    }
    const body = JSON.parse(raw);
    if (body.stream) return void stream(response, body, chatAnswer(body));
    const { tool, json } = answerTo(body);
    send(response, 200, {
      id: `msg_e2e_${Date.now()}`,
      type: "message",
      role: "assistant",
      model: body.model,
      content: [tool ?? { type: "text", text: JSON.stringify(json) }],
      stop_reason: tool ? "tool_use" : "end_turn",
      stop_sequence: null,
      usage: { input_tokens: 1200, output_tokens: 150 },
    });
  });
}).listen(PORT, "127.0.0.1");
