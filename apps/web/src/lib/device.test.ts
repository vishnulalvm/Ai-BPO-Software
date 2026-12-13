import { describe, expect, it } from "vitest";
import { judgeDevice, readDevice } from "./device";

const computer = (told: object) => told as unknown as Navigator;

describe("reading the computer", () => {
  it("takes what the browser says", async () => {
    const gpu = { requestAdapter: () => Promise.resolve({}) };

    expect(await readDevice(computer({ deviceMemory: 8, hardwareConcurrency: 10, gpu }))).toEqual({
      memoryGb: 8,
      cores: 10,
      graphics: true,
    });
  });

  it("leaves out what the browser does not say", async () => {
    expect(await readDevice(computer({ hardwareConcurrency: 4 }))).toEqual({ cores: 4 });
    expect(await readDevice(computer({}))).toEqual({});
  });

  it("finds no graphics chip when the browser offers none or fails to ask", async () => {
    const none = { requestAdapter: () => Promise.resolve(null) };
    const broken = { requestAdapter: () => Promise.reject(new Error("blocked")) };

    expect((await readDevice(computer({ gpu: none }))).graphics).toBe(false);
    expect((await readDevice(computer({ gpu: broken }))).graphics).toBe(false);
  });
});

describe("what the readings mean", () => {
  it("says a computer with enough of everything should run one well", () => {
    const report = judgeDevice({ memoryGb: 8, cores: 8, graphics: true });

    expect(report.fit).toBe("good");
    expect(report.lines.map((line) => [line.label, line.value, line.mark])).toEqual([
      ["Memory", "8 GB or more", "ok"],
      ["Processor", "8 cores", "ok"],
      ["Graphics chip", "Can be used", "ok"],
    ]);
  });

  it("says slowly when the processor is small or no graphics chip helps", () => {
    expect(judgeDevice({ memoryGb: 8, cores: 4, graphics: true }).fit).toBe("slow");
    expect(judgeDevice({ memoryGb: 8, cores: 12, graphics: false }).fit).toBe("slow");
    expect(judgeDevice({ memoryGb: 8, cores: 12 }).fit).toBe("slow"); // nothing known about the graphics chip
  });

  it("says no when there is too little memory or too small a processor", () => {
    const little = judgeDevice({ memoryGb: 4, cores: 8, graphics: true });

    expect(little.fit).toBe("no");
    expect(little.lines[0]).toMatchObject({ value: "About 4 GB", mark: "bad" });
    expect(judgeDevice({ memoryGb: 8, cores: 2, graphics: true }).fit).toBe("no");
  });

  it("does not guess when the memory is not known", () => {
    const report = judgeDevice({ cores: 10, graphics: true });

    expect(report.fit).toBe("unknown");
    expect(report.verdict).toMatch(/could not tell/);
    expect(report.lines[0]).toMatchObject({ value: "Not known", mark: "unknown" });
    // Too small a processor is known, whatever the memory.
    expect(judgeDevice({ cores: 2 }).fit).toBe("no");
  });
});
