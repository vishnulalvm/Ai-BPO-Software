import { describe, expect, it } from "vitest";
import type { AgentLevel } from "../types";
import { addNew, canMove, CARD, layout, levelsFor, mostCovered, move, sameChart, setLevel, takeOut, type Place } from "./hierarchy";

const at = (key: string, level: AgentLevel = "agent", bossKey: string | null = null): Place => ({ key, level, bossKey, version: 1 });
const shown = (places: Place[]) => Object.fromEntries(places.map((p) => [p.key, `${p.level}${p.bossKey ? ` < ${p.bossKey}` : ""}`]));

const CHART = [at("top", "manager"), at("lead", "lead", "top"), at("bills", "agent", "lead"), at("stock"), at("orders")];

describe("moving an agent", () => {
  it("makes a lead of the agent it is put under, and a manager of a lead's boss", () => {
    const once = move([at("a"), at("b"), at("c")], "a", "b");
    expect(shown(once)).toEqual({ a: "agent < b", b: "lead", c: "agent" });
    expect(shown(move(once, "b", "c"))).toEqual({ a: "agent < b", b: "lead < c", c: "manager" });
  });

  it("refuses a circle, a fourth level, and a move to where it is", () => {
    expect(canMove(CHART, "top", "bills")).toBe(false);
    expect(canMove(CHART, "lead", "lead")).toBe(false);
    expect(canMove(CHART, "stock", "bills")).toBe(false);
    expect(canMove(CHART, "bills", "lead")).toBe(false);
    expect(move(CHART, "top", "bills")).toBe(CHART);
    expect(canMove(CHART, "stock", "top")).toBe(true);
  });

  it("lowers a lead without reports that is put under a lead who has a manager", () => {
    const chart = [...CHART, at("spare", "lead")];
    expect(shown(move(chart, "spare", "lead")).spare).toBe("agent < lead");
  });

  it("can put an agent under nobody", () => {
    expect(shown(move(CHART, "bills", null)).bills).toBe("agent");
  });
});

describe("levels", () => {
  it("are above everyone below and below whoever is above", () => {
    expect(levelsFor(CHART, "lead")).toEqual(["lead"]);
    expect(levelsFor(CHART, "bills")).toEqual(["agent"]);
    expect(levelsFor(CHART, "stock")).toEqual(["manager", "lead", "agent"]);
    expect(setLevel(CHART, "bills", "manager")).toBe(CHART);
    expect(shown(setLevel(CHART, "stock", "lead")).stock).toBe("lead");
  });
});

describe("taking an agent out", () => {
  it("moves its reports up, and drops one that was never created", () => {
    expect(shown(takeOut(CHART, "lead"))).toMatchObject({ lead: "agent", bills: "agent < top" });
    const more = addNew(CHART, { name: "Stock Lead", departmentId: "d", description: "" }, null, "lead");
    expect(more.at(-1)).toMatchObject({ key: "new-1", level: "lead" });
    expect(sameChart(more, CHART)).toBe(false);
    expect(sameChart(takeOut(more, "new-1"), CHART)).toBe(true);
  });
});

describe("dropping a card", () => {
  it("takes the card it covers most, not the first one it touches", () => {
    const row = [
      { key: "left", x: 0, y: 0 },
      { key: "right", x: 260, y: 0 },
    ];
    expect(mostCovered({ x: 215, y: 20 }, row)).toBe("right");
    expect(mostCovered({ x: 60, y: 20 }, row)).toBe("left");
    expect(mostCovered({ x: 0, y: 500 }, row)).toBeNull();
    expect(mostCovered({ x: 0, y: 0 }, [])).toBeNull();
  });
});

describe("the layout", () => {
  it("stands everyone above the middle of their reports, and no two cards on each other", () => {
    const places = [...CHART, at("pay", "agent", "lead")];
    const { spots, looseY } = layout(places);
    const spot = (key: string) => spots.find((s) => s.key === key)!;
    expect(spots).toHaveLength(places.length);
    expect(spot("lead").x).toBe((spot("bills").x + spot("pay").x) / 2);
    expect(spot("top").y).toBeLessThan(spot("lead").y);
    expect(looseY).toBe(spot("stock").y);
    for (const a of spots)
      for (const b of spots) if (a !== b) expect(Math.abs(a.x - b.x) >= CARD.width || Math.abs(a.y - b.y) >= CARD.height).toBe(true);
  });
});
