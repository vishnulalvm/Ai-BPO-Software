/**
 * A stand-in for Anthropic's Messages API, for the end-to-end tests.
 *
 * The worker under test is the real one: it builds its prompts, calls the official SDK and reads the answer.
 * Only the address differs (OPSDESK_AI_BASE_URLS), so no test reaches a provider or needs a key. The answers
 * are fixed and say where they come from: nothing here passes for an agent's real work.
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
