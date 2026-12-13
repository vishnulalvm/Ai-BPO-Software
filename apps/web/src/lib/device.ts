/**
 * Whether this computer could run an open model itself. Opsdesk does not offer one yet: this is the check a
 * person can run beforehand, from what the browser (or the desktop app's window) says about the computer.
 * It is an estimate. Nothing is downloaded and nothing leaves the computer.
 */

/** What could be read. A value that is missing could not be read here. */
export interface Device {
  /** Memory in GB as the browser rounds it: 0.25 to 8, and never more than 8 however much there is. */
  memoryGb?: number;
  /** Processor threads. */
  cores?: number;
  /** Whether a graphics chip can be used for computing (WebGPU). */
  graphics?: boolean;
}

export type Fit = "good" | "slow" | "no" | "unknown";
export type Mark = "ok" | "warn" | "bad" | "unknown";

export interface DeviceLine {
  label: string;
  value: string;
  mark: Mark;
  note: string;
}

export interface DeviceReport {
  fit: Fit;
  verdict: string;
  lines: DeviceLine[];
}

/** What a small open model needs to run at all, and to run at a speed people will wait for. */
const MEMORY_AT_LEAST = 8;
const CORES_AT_LEAST = 4;
const CORES_COMFORTABLE = 8;

interface WithMemory {
  deviceMemory?: number;
  gpu?: { requestAdapter(): Promise<unknown> };
}

/** Reads what this computer says about itself. Never throws: what cannot be read is left out. */
export async function readDevice(from: Navigator = navigator): Promise<Device> {
  const told = from as Navigator & WithMemory;
  const device: Device = {};
  if (typeof told.deviceMemory === "number") device.memoryGb = told.deviceMemory;
  if (typeof told.hardwareConcurrency === "number" && told.hardwareConcurrency > 0) device.cores = told.hardwareConcurrency;
  if (told.gpu) {
    try {
      device.graphics = (await told.gpu.requestAdapter()) != null;
    } catch {
      device.graphics = false;
    }
  }
  return device;
}

function memoryLine(gb: number | undefined): DeviceLine {
  const label = "Memory";
  if (gb === undefined) {
    return {
      label,
      value: "Not known",
      mark: "unknown",
      note: `This browser does not say how much memory the computer has. An open model needs ${MEMORY_AT_LEAST} GB or more.`,
    };
  }
  if (gb >= MEMORY_AT_LEAST) {
    return {
      label,
      value: `${MEMORY_AT_LEAST} GB or more`,
      mark: "ok",
      note: "Enough for a small open model. With 16 GB it leaves room for your other programs.",
    };
  }
  return { label, value: `About ${gb} GB`, mark: "bad", note: `An open model needs ${MEMORY_AT_LEAST} GB or more.` };
}

function coresLine(cores: number | undefined): DeviceLine {
  const label = "Processor";
  if (cores === undefined) return { label, value: "Not known", mark: "unknown", note: "This browser does not say." };
  const value = `${cores} ${cores === 1 ? "core" : "cores"}`;
  if (cores >= CORES_COMFORTABLE) return { label, value, mark: "ok", note: "Fast enough to answer while you wait." };
  if (cores >= CORES_AT_LEAST) return { label, value, mark: "warn", note: "It would work, and answers would come slowly." };
  return { label, value, mark: "bad", note: `An open model needs ${CORES_AT_LEAST} cores or more.` };
}

function graphicsLine(graphics: boolean | undefined): DeviceLine {
  const label = "Graphics chip";
  if (graphics === undefined) {
    return { label, value: "Not known", mark: "unknown", note: "This browser cannot tell whether a graphics chip can help." };
  }
  return graphics
    ? { label, value: "Can be used", mark: "ok", note: "A graphics chip makes answers come much faster." }
    : { label, value: "Not found", mark: "warn", note: "The model would run on the processor alone, which is slow." };
}

/** What the readings mean for running an open model on this computer. */
export function judgeDevice(device: Device): DeviceReport {
  const lines = [memoryLine(device.memoryGb), coresLine(device.cores), graphicsLine(device.graphics)];
  const marks = lines.map((line) => line.mark);
  if (marks.includes("bad")) return { fit: "no", verdict: "This computer is not suited to an open model.", lines };
  if (device.memoryGb === undefined) {
    return {
      fit: "unknown",
      verdict: `Opsdesk could not tell. If this computer has ${MEMORY_AT_LEAST} GB of memory or more, it can probably run a small open model.`,
      lines,
    };
  }
  if (marks.every((mark) => mark === "ok")) return { fit: "good", verdict: "This computer should run a small open model well.", lines };
  return { fit: "slow", verdict: "This computer could run a small open model, slowly.", lines };
}
