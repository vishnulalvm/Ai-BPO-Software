/**
 * Files: what Opsdesk takes, how a file gets to the server, and how its bytes come back.
 *
 * The server is the authority on what a file is (it looks inside). The checks here only save a round trip
 * for what its name and size already say.
 */
import * as api from "../api/writes";
import { toFile } from "../api/adapt";
import { shell } from "../platform/shell";
import { ApiError, atApi } from "./api";
import { pluralize } from "./format";
import type { Attachment } from "../types";

/** The endings the server reads. Keep in step with `modules/files/kinds.py`. */
export const ENDINGS = [".pdf", ".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".xlsx", ".csv", ".docx", ".txt", ".md", ".eml"];
export const ACCEPT = ENDINGS.join(",");
export const ACCEPTED = "PDF, JPG, PNG, HEIC, WebP, XLSX, CSV, DOCX, TXT, MD or EML";
export const MAX_MB = 25;
const MAX_BYTES = MAX_MB * 1024 * 1024;

export function fileSize(bytes: number) {
  if (bytes < 1000) return `${bytes} bytes`;
  if (bytes < 1_000_000) return `${Math.round(bytes / 1000)} KB`;
  return `${(bytes / 1_000_000).toFixed(1)} MB`;
}

/** What a file is, in a few words: "2 pages, 184 KB". */
export function fileFacts(file: Attachment): string {
  const facts: string[] = [];
  if (file.pages && file.kind === "pdf") facts.push(pluralize(file.pages, "page"));
  if (file.pages && file.kind === "sheet") facts.push(pluralize(file.pages, "sheet"));
  facts.push(fileSize(file.size));
  return facts.join(", ");
}

/** What a file is, by a name people use for it. The kind is the server's; which of two it is, its ending says. */
export function fileWhat(file: Attachment): string {
  const ends = (ending: string) => file.name.toLowerCase().endsWith(ending);
  switch (file.kind) {
    case "pdf":
      return "PDF";
    case "image":
      return "Image";
    case "sheet":
      return ends(".csv") ? "CSV file" : "Excel workbook";
    case "email":
      return "Email";
    case "document":
      return ends(".txt") || ends(".md") ? "Text file" : "Word document";
    default:
      return "File";
  }
}

/** Why this file cannot be attached, as far as its name and size say. Null: send it. */
export function refusal(file: { name: string; size: number }): string | null {
  const dot = file.name.lastIndexOf(".");
  const ending = dot > 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!ENDINGS.includes(ending)) {
    const what = ending ? `${ending} files` : "files without an ending such as .pdf";
    return `“${file.name}” was not attached. Opsdesk cannot read ${what}. Attach a ${ACCEPTED} file.`;
  }
  if (file.size === 0) return `“${file.name}” is empty.`;
  if (file.size > MAX_BYTES) return `“${file.name}” is ${fileSize(file.size)}. The largest file you can attach is ${MAX_MB} MB.`;
  return null;
}

/** The upload was given up by the person. Nothing to say about it. */
export class UploadStopped extends Error {}

/** The bytes did not arrive. `message` is written for people. */
export class UploadFailed extends Error {}

/**
 * Sends a file's bytes to the address the server reserved. An XMLHttpRequest and not `fetch`, which cannot
 * say how far an upload is. `onProgress` gets the part that is sent, 0 to 1.
 */
export function sendBytes(
  url: string,
  headers: Record<string, string>,
  file: Blob,
  onProgress: (sent: number) => void,
  signal: AbortSignal,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("PUT", url);
    for (const [name, value] of Object.entries(headers)) request.setRequestHeader(name, value);
    request.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress(event.loaded / event.total);
    };
    request.onload = () => {
      if (request.status >= 200 && request.status < 300) resolve();
      else reject(new UploadFailed("The upload did not go through. Attach the file again."));
    };
    request.onerror = () => reject(new UploadFailed("We couldn't reach the server. Check your connection and attach the file again."));
    request.onabort = () => reject(new UploadStopped());
    if (signal.aborted) {
      reject(new UploadStopped());
      return;
    }
    signal.addEventListener("abort", () => request.abort(), { once: true });
    request.send(file);
  });
}

/**
 * Uploads one file: reserves its place, sends the bytes, waits for the server's check. Gives back the file as
 * the server has it, `ready` or `rejected`. `onStep` is told each time there is something new to show.
 */
export async function uploadFile(
  file: File,
  onStep: (step: { file?: Attachment; sent?: number; checking?: boolean }) => void,
  signal: AbortSignal,
): Promise<Attachment> {
  const started = await api.startFile({ name: file.name, size: file.size });
  onStep({ file: toFile(started.file) });
  await sendBytes(atApi(started.upload.url), started.upload.headers, file, (sent) => onStep({ sent }), signal);
  onStep({ sent: 1, checking: true });
  return toFile(await api.completeFile(started.file.id));
}

/**
 * A PDF's or an image's bytes, for the viewer to draw. The address lasts a few minutes, so it is asked for
 * each time. An image comes as something a browser can show (a HEIC photo as its JPEG).
 */
export async function fileBytes(file: Attachment, signal: AbortSignal): Promise<Blob> {
  const { url } = await api.fileLink(file.id, true);
  signal.throwIfAborted();
  try {
    const answer = await fetch(atApi(url), { signal });
    if (answer.ok) return await answer.blob();
  } catch (error) {
    // The person closed the viewer. Anything else is the connection's fault, and said below.
    if (signal.aborted) throw error;
  }
  throw new ApiError(0, "network", "The file did not arrive. Check your connection and try again.");
}

/**
 * Downloads a file. The address lasts a few minutes, so it is asked for each time. Throws when the file cannot
 * be had.
 *
 * The desktop app's window shows Opsdesk only: there the person's browser saves the file.
 */
export async function downloadFile(file: Attachment): Promise<void> {
  const { url } = await api.fileLink(file.id, false);
  if (shell().desktop) await shell().open(atApi(url));
  else window.location.assign(atApi(url));
}
