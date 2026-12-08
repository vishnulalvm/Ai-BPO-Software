import { beforeEach, describe, expect, it } from "vitest";
import { loadDemo } from "../test/workspace";
import { useStore } from "./useStore";

const state = () => useStore.getState();

const pendingApproval = () => {
  const approval = state().approvals.find((a) => a.status === "pending");
  if (!approval) throw new Error("Seed data needs at least one pending approval");
  return approval;
};

const taskById = (id: string) => {
  const task = state().tasks.find((t) => t.id === id);
  if (!task) throw new Error(`No task ${id}`);
  return task;
};

beforeEach(loadDemo);

describe("seed data", () => {
  it("points every pending approval at a task waiting for approval", () => {
    for (const approval of state().approvals.filter((a) => a.status === "pending")) {
      expect(taskById(approval.taskId).status).toBe("waiting_approval");
    }
  });
});

describe("decideApproval", () => {
  it("approving marks the approval and moves the task on", () => {
    const approval = pendingApproval();
    state().decideApproval(approval.id, "approved", "  looks right  ");

    const decided = state().approvals.find((a) => a.id === approval.id)!;
    expect(decided.status).toBe("approved");
    expect(decided.comment).toBe("looks right");
    expect(decided.decidedAt).toBeDefined();

    const task = taskById(approval.taskId);
    expect(["running", "completed"]).toContain(task.status);
    expect(task.log.at(-1)?.message ?? "").toMatch(/Approved by|Task completed/);
    expect(state().activity[0]?.type).toBe("approval");
  });

  it("rejecting fails the current step and the task", () => {
    const approval = pendingApproval();
    state().decideApproval(approval.id, "rejected");

    const task = taskById(approval.taskId);
    expect(task.status).toBe("rejected");
    expect(task.steps.some((s) => s.state === "current")).toBe(false);
    expect(task.steps.some((s) => s.state === "failed")).toBe(true);
  });

  it("ignores a second decision", () => {
    const approval = pendingApproval();
    state().decideApproval(approval.id, "approved");
    const after = taskById(approval.taskId);
    state().decideApproval(approval.id, "rejected");
    expect(taskById(approval.taskId)).toEqual(after);
  });
});

describe("runTaskAction", () => {
  it("pauses and resumes a task", () => {
    const task = state().tasks.find((t) => t.status === "running")!;
    state().runTaskAction(task.id, "pause");
    expect(taskById(task.id).status).toBe("paused");
    state().runTaskAction(task.id, "resume");
    expect(taskById(task.id).status).toBe("running");
  });

  it("retrying a failed task clears the failure and restarts the failed step", () => {
    const task = state().tasks.find((t) => t.status === "failed")!;
    state().runTaskAction(task.id, "retry");
    const retried = taskById(task.id);
    expect(retried.status).toBe("running");
    expect(retried.failure).toBeUndefined();
    expect(retried.steps.some((s) => s.state === "failed")).toBe(false);
  });

  it("cancels a task", () => {
    const task = state().tasks.find((t) => t.status === "queued" || t.status === "running")!;
    state().runTaskAction(task.id, "cancel");
    expect(taskById(task.id).status).toBe("cancelled");
  });
});

describe("addTask", () => {
  it("queues a new task at the top for the chosen agent", () => {
    const agentId = state().agents[0]!.id;
    const id = state().addTask({ title: "Reconcile November", description: "", agentId, priority: "high", quiet: true });

    const task = state().tasks[0]!;
    expect(task.id).toBe(id);
    expect(task).toMatchObject({ title: "Reconcile November", agentId, priority: "high", status: "queued", progress: 0 });
    expect(task.steps.length).toBeGreaterThan(0);
    expect(state().activity[0]?.taskId).toBe(id);
  });
});

describe("reorderAgent", () => {
  it("moves an agent to the target's position", () => {
    const ids = state().agents.map((a) => a.id);
    const [first, second, third] = ids;
    state().reorderAgent(first!, third!);
    expect(
      state()
        .agents.map((a) => a.id)
        .slice(0, 3),
    ).toEqual([second, third, first]);
  });

  it("does nothing for an unknown agent", () => {
    const before = state().agents;
    state().reorderAgent("nope", before[0]!.id);
    expect(state().agents).toBe(before);
  });
});
