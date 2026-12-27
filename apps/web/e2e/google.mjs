/**
 * A stand-in for Google, for the end-to-end tests: its sign-in and consent page, its token address, and
 * the Gmail API of one mailbox.
 *
 * The API and the worker under test are the real ones. They send a person to Google's consent page, trade
 * the code for tokens and call the Gmail API exactly as they would: only the address differs
 * (OPSDESK_INTEGRATION_BASE_URLS). No test reaches Google or needs a Google account.
 *
 * The addresses under /e2e/ are the tests' own: they let a message arrive in the mailbox, show what was
 * drafted and sent, and empty everything (a run may reuse a stand-in that an earlier run left running).
 */
import { createHash } from "node:crypto";
import { createServer } from "node:http";

const PORT = Number(process.argv[2] ?? 8014);
const CLIENT = { id: "e2e-google-client", secret: "e2e-google-secret" };
const ACCOUNT = "accounts@northstar.example";

/** @type {{ codes: Map<string, {challenge: string, scope: string}>, access: Set<string>, refresh: Set<string>, letters: any[], drafts: Map<string, any>, sent: any[], searches: string[], issued: number }} */
let state;
const reset = () =>
  (state = { codes: new Map(), access: new Set(), refresh: new Set(), letters: [], drafts: new Map(), sent: [], searches: [], issued: 0 });
reset();

const b64url = (text) => Buffer.from(text).toString("base64url");
const escapeHtml = (text) => text.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

function send(response, status, body, headers = {}) {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  response.writeHead(status, { "Content-Type": typeof body === "string" ? "text/html; charset=utf-8" : "application/json", ...headers });
  response.end(text);
}

const apiError = (response, status, message, word) => send(response, status, { error: { code: status, message, status: word } });

function tokens(scope, withRefresh) {
  state.issued += 1;
  const access = `e2e-access-${state.issued}`;
  state.access.add(access);
  const body = { access_token: access, expires_in: 3599, token_type: "Bearer", scope };
  if (withRefresh) {
    body.refresh_token = `e2e-refresh-${state.issued}`;
    state.refresh.add(body.refresh_token);
  }
  return body;
}

/** The consent page: what Opsdesk asks for, and the person's two answers. */
function consent(response, query) {
  const code = `e2e-code-${state.codes.size + 1}`;
  const scope = query.get("scope") ?? "";
  state.codes.set(code, { challenge: query.get("code_challenge") ?? "", scope });
  const back = (more) => `${query.get("redirect_uri")}?${new URLSearchParams({ state: query.get("state") ?? "", ...more })}`;
  send(
    response,
    200,
    `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sign in (stand-in Google)</title></head><body>
<main>
  <h1>Opsdesk wants access to ${escapeHtml(ACCOUNT)}</h1>
  <p>This is the tests' stand-in for Google. It asks for:</p>
  <ul>${scope
    .split(" ")
    .map((one) => `<li>${escapeHtml(one)}</li>`)
    .join("")}</ul>
  <p><a href="${escapeHtml(back({ code }))}">Allow</a> <a href="${escapeHtml(back({ error: "access_denied" }))}">Cancel</a></p>
</main></body></html>`,
  );
}

function token(response, form) {
  if (form.get("client_id") !== CLIENT.id || form.get("client_secret") !== CLIENT.secret)
    return send(response, 401, { error: "invalid_client" });
  if (form.get("grant_type") === "authorization_code") {
    const asked = state.codes.get(form.get("code") ?? "");
    const challenge = createHash("sha256")
      .update(form.get("code_verifier") ?? "")
      .digest("base64url");
    if (!asked || asked.challenge !== challenge) return send(response, 400, { error: "invalid_grant", error_description: "Bad Request" });
    state.codes.delete(form.get("code"));
    return send(response, 200, tokens(asked.scope, true));
  }
  if (!state.refresh.has(form.get("refresh_token") ?? "")) {
    return send(response, 400, { error: "invalid_grant", error_description: "Token has been expired or revoked." });
  }
  return send(response, 200, tokens("", false));
}

/** A message the way the Gmail API gives one. */
function letterJson(letter, format) {
  const headers = [
    { name: "From", value: letter.from },
    { name: "To", value: ACCOUNT },
    { name: "Subject", value: letter.subject },
    { name: "Date", value: new Date(letter.at).toUTCString() },
    { name: "Message-ID", value: `<${letter.id}@mail.example>` },
  ];
  const words = { mimeType: "text/plain", filename: "", body: { size: letter.text.length } };
  if (format === "full") words.body.data = b64url(letter.text);
  const files = letter.files.map(({ name, type, data }, n) => ({
    mimeType: type,
    filename: name,
    body: { attachmentId: `e2e-file-${n}`, size: Buffer.from(data, "base64").length },
  }));
  const payload = files.length
    ? { mimeType: "multipart/mixed", filename: "", headers, body: { size: 0 }, parts: [{ ...words, headers: [] }, ...files] }
    : { ...words, headers };
  return {
    id: letter.id,
    threadId: letter.thread,
    labelIds: ["INBOX", "UNREAD"],
    snippet: letter.text.slice(0, 100),
    internalDate: String(letter.at),
    payload,
  };
}

/** Gmail's search, as far as Opsdesk's look for new mail uses it. */
function matches(letter, words) {
  return words.split(/\s+/).every((word) => {
    const [name, value] = word.includes(":") ? word.split(/:(.*)/) : ["", word];
    if (name === "in") return value === "inbox";
    if (name === "after") return letter.at / 1000 > Number(value);
    if (name === "subject") return letter.subject.toLowerCase().includes(value.toLowerCase());
    return `${letter.from} ${letter.subject} ${letter.text}`.toLowerCase().includes(word.toLowerCase());
  });
}

/** The headers and the text of a message as Opsdesk wrote it (RFC 5322, as far as the tests read it). */
function parsed(raw) {
  const [head, ...rest] = Buffer.from(raw, "base64url")
    .toString("utf8")
    .split(/\r?\n\r?\n/);
  const headers = Object.fromEntries(
    head
      .replace(/\r?\n[ \t]+/g, " ")
      .split(/\r?\n/)
      .map((line) => line.split(/:\s*(.*)/).slice(0, 2)),
  );
  const text = rest.join("\n\n").trim();
  const files = [...text.matchAll(/^Content-Disposition: attachment; filename="([^"]+)"/gm)].map((match) => match[1]);
  return { to: headers.To ?? "", subject: headers.Subject ?? "", inReplyTo: headers["In-Reply-To"] ?? "", text, files };
}

/** A "multipart upload", as Gmail takes a message with files: what is known about it as JSON, then the message. */
function uploaded(raw, contentType) {
  const line = /boundary=(\S+)/.exec(contentType)?.[1];
  const [about, message] = raw
    .split(`--${line}`)
    .slice(1, 3)
    .map((part) => part.replace(/^\r\n[\s\S]*?\r\n\r\n/, "").replace(/\r\n$/, ""));
  return { message: { ...JSON.parse(about).message, raw: Buffer.from(message).toString("base64url") } };
}

function gmail(request, response, path, query, body) {
  const parts = path.split("/").filter(Boolean);
  if (parts[0] === "profile") return send(response, 200, { emailAddress: ACCOUNT, messagesTotal: state.letters.length });
  if (parts[0] === "messages" && parts.length === 1) {
    const words = query.get("q") ?? "";
    state.searches.push(words);
    const found = state.letters.filter((letter) => matches(letter, words)).sort((a, b) => b.at - a.at);
    return send(
      response,
      200,
      found.length ? { messages: found.map(({ id, thread }) => ({ id, threadId: thread })) } : { resultSizeEstimate: 0 },
    );
  }
  if (parts[0] === "messages" && parts.length === 2) {
    const letter = state.letters.find((one) => one.id === parts[1]);
    if (letter) return send(response, 200, letterJson(letter, query.get("format") ?? "full"));
  }
  if (parts[0] === "messages" && parts[2] === "attachments") {
    const file = state.letters.find((one) => one.id === parts[1])?.files[Number(parts[3]?.replace("e2e-file-", ""))];
    if (file) {
      const bytes = Buffer.from(file.data, "base64");
      return send(response, 200, { size: bytes.length, data: bytes.toString("base64url") });
    }
  }
  if (parts[0] === "drafts" && parts.length === 1 && request.method === "POST") {
    const id = `e2e-draft-${state.drafts.size + state.sent.length + 1}`;
    const thread = body.message.threadId ?? `e2e-thread-${id}`;
    state.drafts.set(id, { ...parsed(body.message.raw), thread });
    return send(response, 200, { id, message: { id: `m-${id}`, threadId: thread, labelIds: ["DRAFT"] } });
  }
  if (parts[0] === "drafts" && parts[1] === "send" && request.method === "POST") {
    const draft = state.drafts.get(body.id);
    if (!draft) return apiError(response, 404, "Requested entity was not found.", "NOT_FOUND");
    state.drafts.delete(body.id);
    state.sent.push(draft);
    return send(response, 200, { id: `sent-${body.id}`, threadId: draft.thread, labelIds: ["SENT"] });
  }
  if (parts[0] === "drafts" && parts.length === 2 && state.drafts.has(parts[1])) {
    return send(response, 200, { id: parts[1], message: { id: `m-${parts[1]}` } });
  }
  return apiError(response, 404, "Requested entity was not found.", "NOT_FOUND");
}

/** The tests' own addresses. */
function control(request, response, path, body) {
  if (path === "/e2e/reset" && request.method === "POST") {
    reset();
    return send(response, 200, { ok: true });
  }
  if (path === "/e2e/mail" && request.method === "POST") {
    const number = state.letters.length + 1;
    const letter = {
      id: `e2emsg${number}`,
      thread: `e2ethread${number}`,
      at: Date.now(),
      from: body.from,
      subject: body.subject,
      text: body.text ?? "",
      // Each as { name, type, data }, the bytes in base64.
      files: body.files ?? [],
    };
    state.letters.push(letter);
    return send(response, 200, { id: letter.id, thread: letter.thread });
  }
  if (path === "/e2e/state") {
    return send(response, 200, { searches: state.searches, drafts: [...state.drafts.values()], sent: state.sent });
  }
  return send(response, 404, { error: path });
}

createServer((request, response) => {
  const url = new URL(request.url ?? "/", `http://localhost:${PORT}`);
  let raw = "";
  request.on("data", (chunk) => (raw += chunk));
  request.on("end", () => {
    const path = url.pathname;
    if (path === "/") return send(response, 200, { ok: true });
    if (path === "/o/oauth2/v2/auth") return consent(response, url.searchParams);
    if (path === "/token") return token(response, new URLSearchParams(raw));
    if (path === "/revoke") {
      state.refresh.delete(new URLSearchParams(raw).get("token") ?? "");
      return send(response, 200, {});
    }
    const json = raw && request.headers["content-type"]?.includes("json") ? JSON.parse(raw) : {};
    if (path.startsWith("/e2e/")) return control(request, response, path, json);
    const bearer = (request.headers.authorization ?? "").replace(/^Bearer /, "");
    if (!state.access.has(bearer)) {
      return path === "/v1/userinfo"
        ? send(response, 401, { error: "invalid_token" })
        : apiError(response, 401, "Request had invalid authentication credentials.", "UNAUTHENTICATED");
    }
    if (path === "/v1/userinfo") return send(response, 200, { sub: "e2e-1077", email: ACCOUNT, email_verified: true });
    if (path.startsWith("/gmail/v1/users/me/"))
      return gmail(request, response, path.slice("/gmail/v1/users/me".length), url.searchParams, json);
    if (path === "/upload/gmail/v1/users/me/drafts" && url.searchParams.get("uploadType") === "multipart")
      return gmail(request, response, "/drafts", url.searchParams, uploaded(raw, request.headers["content-type"]));
    return apiError(response, 404, `No stand-in for ${path}`, "NOT_FOUND");
  });
}).listen(PORT, "127.0.0.1");
