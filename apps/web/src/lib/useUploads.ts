import { useCallback, useEffect, useRef, useState } from "react";
import * as api from "../api/writes";
import { errorMessage } from "./api";
import { refusal, uploadFile, UploadFailed, UploadStopped } from "./files";
import type { Attachment } from "../types";

/** A file on its way to the server, or there and not attached to anything yet. */
export interface Upload {
  /** This browser's own name for it, from the moment the file is picked. */
  key: string;
  name: string;
  size: number;
  /** `sending` its bytes, the server `checking` it, `ready` to attach, or `failed` with `problem`. */
  state: "sending" | "checking" | "ready" | "failed";
  /** The part of the bytes that is sent, 0 to 1. */
  sent: number;
  /** The file as the server has it, once it knows of it. */
  file?: Attachment;
  /** Why it failed: a sentence to show as it is. */
  problem?: string;
}

let count = 0;

/** Says why in a sentence that names the file. The server's reasons already do. */
const named = (name: string, message: string) => (message.startsWith("“") ? message : `“${name}” was not attached. ${message}`);

/**
 * The files a form is about to attach. Each one starts uploading when it is added, so sending the form does
 * not wait for it. A file that is removed, or left behind when the form goes away, is taken back from the server.
 */
export function useUploads(limit: number) {
  const [uploads, setUploads] = useState<Upload[]>([]);
  const stops = useRef(new Map<string, AbortController>());
  // The list as it is now, for the actions below and for the clean-up when the form goes away.
  const latest = useRef(uploads);
  useEffect(() => {
    latest.current = uploads;
  });

  const patch = useCallback((key: string, change: Partial<Upload>) => {
    setUploads((list) => list.map((upload) => (upload.key === key ? { ...upload, ...change } : upload)));
  }, []);

  /** Starts uploading the picked files. Gives back a sentence when some of them did not fit. */
  const add = useCallback(
    (picked: FileList | File[] | null): string | null => {
      const files = [...(picked ?? [])];
      if (!files.length) return null;
      const room = Math.max(0, limit - latest.current.filter((upload) => upload.state !== "failed").length);
      const added: Upload[] = [];
      for (const file of files.slice(0, room)) {
        const key = `upload-${(count += 1)}`;
        const problem = refusal(file);
        added.push({
          key,
          name: file.name,
          size: file.size,
          state: problem ? "failed" : "sending",
          sent: 0,
          problem: problem ?? undefined,
        });
        if (problem) continue;
        const stop = new AbortController();
        stops.current.set(key, stop);
        uploadFile(
          file,
          (step) =>
            patch(key, {
              ...(step.file ? { file: step.file } : {}),
              ...(step.sent === undefined ? {} : { sent: step.sent }),
              ...(step.checking ? { state: "checking" } : {}),
            }),
          stop.signal,
        )
          .then((checked) =>
            patch(
              key,
              checked.status === "ready"
                ? { state: "ready", file: checked }
                : { state: "failed", file: checked, problem: named(file.name, checked.problem ?? "Opsdesk could not read it.") },
            ),
          )
          .catch((error: unknown) => {
            if (error instanceof UploadStopped || stop.signal.aborted) return;
            patch(key, { state: "failed", problem: named(file.name, error instanceof UploadFailed ? error.message : errorMessage(error)) });
          })
          .finally(() => stops.current.delete(key));
      }
      setUploads((list) => [...list, ...added]);
      return files.length > room ? `You can attach up to ${limit} files here.` : null;
    },
    [limit, patch],
  );

  const takeBack = (upload: Upload) => {
    stops.current.get(upload.key)?.abort();
    // Not attached to anything, so nobody needs it. If this does not get through, the server tidies it away itself.
    if (upload.file && upload.file.status !== "rejected") void api.discardFile(upload.file.id).catch(() => undefined);
  };

  /** Takes one file out of the list and back from the server. */
  const remove = useCallback((key: string) => {
    const upload = latest.current.find((one) => one.key === key);
    if (upload) takeBack(upload);
    setUploads((list) => list.filter((one) => one.key !== key));
  }, []);

  /** Forgets files that are attached now (all of them, or the named ones). They stay on the server. */
  const forget = useCallback((keys?: string[]) => {
    const left = (list: Upload[]) => (keys ? list.filter((upload) => !keys.includes(upload.key)) : []);
    // At once, and not at the next render: the form may go away first, and what it leaves behind is taken back.
    latest.current = left(latest.current);
    setUploads(left);
  }, []);

  /** Puts files back that were forgotten for a send that then failed. */
  const restore = useCallback((list: Upload[]) => setUploads((now) => (now.length ? now : list)), []);

  const fail = useCallback((key: string, problem: string) => patch(key, { state: "failed", problem }), [patch]);

  // The form went away with files that were never attached.
  useEffect(
    () => () => {
      for (const upload of latest.current) takeBack(upload);
    },
    [],
  );

  return {
    uploads,
    add,
    remove,
    forget,
    restore,
    fail,
    /** The files that can be attached now. */
    ready: uploads.flatMap((upload) => (upload.state === "ready" && upload.file ? [upload.file] : [])),
    /** Some file is still on its way or being checked. */
    busy: uploads.some((upload) => upload.state === "sending" || upload.state === "checking"),
    /** Some file was not attached, and its reason is still shown. */
    failed: uploads.some((upload) => upload.state === "failed"),
  };
}

export type Uploads = ReturnType<typeof useUploads>;
