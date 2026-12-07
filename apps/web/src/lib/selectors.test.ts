import { describe, expect, it } from "vitest";
import type { Agent, Task, TaskStatus } from "../types";
import { agentStatus, byBoardOrder, isOpen } from "./selectors";

const agent = (patch: Partial<Agent> = {}): Agent => ({ id: "acc", enabled: true, paused: false, ...patch }) as Agent;

const task = (status: TaskStatus, patch: Partial<Task> = {}): Task =>
  ({ id: `t-${status}`, agentId: "acc", status, updatedAt: "2026-01-01T00:00:00Z", ...patch }) as Task;

describe("agentStatus", () => {
  it("is disabled before anything else", () => {
    expect(agentStatus(agent({ enabled: false, paused: true }), [task("failed")])).toBe("disabled");
  });

  it("is paused when paused, even with failures", () => {
    expect(agentStatus(agent({ paused: true }), [task("failed")])).toBe("paused");
  });

  it("needs attention when one of its tasks failed", () => {
    expect(agentStatus(agent(), [task("running"), task("failed")])).toBe("attention");
  });

  it("is working while a task runs", () => {
    expect(agentStatus(agent(), [task("running"), task("queued")])).toBe("working");
  });

  it("is ready with queued or waiting work", () => {
    expect(agentStatus(agent(), [task("waiting_approval")])).toBe("ready");
  });

  it("is idle with only finished work", () => {
    expect(agentStatus(agent(), [task("completed"), task("cancelled")])).toBe("idle");
  });

  it("ignores other agents' tasks", () => {
    expect(agentStatus(agent(), [task("failed", { agentId: "other" })])).toBe("idle");
  });
});

describe("isOpen", () => {
  it.each<[TaskStatus, boolean]>([
    ["queued", true],
    ["running", true],
    ["waiting_approval", true],
    ["paused", true],
    ["failed", true],
    ["completed", false],
    ["rejected", false],
    ["cancelled", false],
  ])("%s → %s", (status, open) => {
    expect(isOpen(task(status))).toBe(open);
  });
});

describe("byBoardOrder", () => {
  it("puts tasks that need a person first, then newest first", () => {
    const tasks = [
      task("completed", { id: "a" }),
      task("running", { id: "b", updatedAt: "2026-01-01T00:00:00Z" }),
      task("running", { id: "c", updatedAt: "2026-01-02T00:00:00Z" }),
      task("waiting_approval", { id: "d" }),
      task("failed", { id: "e" }),
    ];
    expect(tasks.sort(byBoardOrder).map((t) => t.id)).toEqual(["d", "e", "c", "b", "a"]);
  });
});
