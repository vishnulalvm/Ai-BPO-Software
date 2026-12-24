import { useCallback, useState } from "react";
import { useStore } from "../store/useStore";
import type { Attachment } from "../types";
import { errorMessage } from "./api";
import { downloadFile } from "./files";

/** Downloads a file when the person asks, once at a time, and says so when it cannot be had. */
export function useDownload(file: Attachment) {
  const toast = useStore((s) => s.toast);
  const [downloading, setDownloading] = useState(false);

  const download = useCallback(async () => {
    if (downloading) return;
    setDownloading(true);
    try {
      await downloadFile(file);
    } catch (error) {
      toast(errorMessage(error), "failure");
    } finally {
      setDownloading(false);
    }
  }, [downloading, file, toast]);

  return { downloading, download };
}
