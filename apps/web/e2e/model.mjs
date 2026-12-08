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
 */
import { createServer } from "node:http";

const PORT = Number(process.argv[2] ?? 8012);
/** Keys this stand-in accepts: the server's own, and the one a test saves for the company. */
const KEYS = /^Bearer (e2e-platform-key|sk-e2e-[\w-]+)$/;

function answerTo(body) {
  const said = body.messages
    .filter((message) => message.role === "user" && typeof message.content === "string")
    .map((message) => message.content)
    .join("\n");
  const shape = body.output_config?.format?.schema?.properties ?? {};
  const title = /^Title: (.*)$/m.exec(said)?.[1] ?? "the task";
  // A condition: the first way out, which in the standard workflow leads to a person.
  if (shape.answer) return { answer: shape.answer.enum[0], reason: "The stand-in model sends every task to a person." };
  if (shape.body) {
    return {
      ready: true,
      to: null,
      subject: `About: ${title}`,
      body: "Hello,\n\nThis draft was written by the stand-in model of the tests.\n\nRegards",
      note: "A draft from the stand-in model.",
    };
  }
  if (said.includes("The step to do now: “Save the result”")) {
    return { done: false, summary: "Nothing is connected to save the result to.", result: null, fields: [], check: null };
  }
  return {
    done: true,
    summary: "Read the task and noted what it asks for.",
    result: `The stand-in model read “${title}”.`,
    fields: [{ label: "Read by", value: "Stand-in model" }],
    check: null,
  };
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const NUMBERS =
  "One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty";

/**
 * What an agent does in a chat:
 * - "Please …" is work: it creates a task with the message as its title, and then says so.
 * - "… slowly …" is answered a word at a time, slowly enough for a test to stop it.
 * - anything else is answered at once.
 */
function chatAnswer(body) {
  const last = body.messages.at(-1);
  if (Array.isArray(last.content)) {
    // Its tools have run. What they gave is the content of the results.
    const told = last.content.map((block) => (typeof block.content === "string" ? block.content : "")).join("\n");
    const ref = /Created task (\S+)/.exec(told)?.[1];
    return { text: ref ? `I created task ${ref} for this. I am the **stand-in model** of the tests.` : "The task was not created." };
  }
  // What the person wrote is the last thing in <task> tags.
  const asked = [...String(last.content).matchAll(/<task>\n([\s\S]*?)\n<\/task>/g)].at(-1)?.[1] ?? "";
  if (/^please\b/i.test(asked)) {
    const title = asked.split("\n")[0].slice(0, 80);
    return { tool: { name: "create_task", input: { title, description: asked, priority: "medium" } } };
  }
  if (/slowly/i.test(asked)) return { text: NUMBERS, gap: 150 };
  return { text: `This is the **stand-in model** of the tests. You wrote: “${asked}”` };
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
    send(response, 200, {
      id: `msg_e2e_${Date.now()}`,
      type: "message",
      role: "assistant",
      model: body.model,
      content: [{ type: "text", text: JSON.stringify(answerTo(body)) }],
      stop_reason: "end_turn",
      stop_sequence: null,
      usage: { input_tokens: 1200, output_tokens: 150 },
    });
  });
}).listen(PORT, "127.0.0.1");
