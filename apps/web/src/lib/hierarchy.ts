/**
 * The agent hierarchy as a person arranges it: who reports to whom, before and after it is saved. Pure.
 *
 * The rules are the server's (`check_places` in the API's `modules/hierarchy/service.py`): an agent reports
 * to one of a higher level, so a chart is three levels deep at most. Moving an agent sets the levels that the
 * move makes necessary, so a person drags a card and does not think about levels.
 */
import type { Agent, AgentLevel, ID } from "../types";

export interface NewAgent {
  name: string;
  departmentId: ID;
  description: string;
}

/** One agent's place. `key`: the agent's id, or "new-1" for one that is created when the chart is saved. */
export interface Place {
  key: string;
  level: AgentLevel;
  bossKey: string | null;
  /** The agent's version as it was read. Missing for a new agent. */
  version?: number;
  newAgent?: NewAgent;
}

export const LEVELS: AgentLevel[] = ["manager", "lead", "agent"];
export const LEVEL_LABEL: Record<AgentLevel, string> = { manager: "Manager", lead: "Lead", agent: "Agent" };
export const LEVEL_GROUP: Record<AgentLevel, string> = { manager: "Managers", lead: "Leads", agent: "Agents" };
const RANK: Record<AgentLevel, number> = { manager: 2, lead: 1, agent: 0 };
const BY_RANK: AgentLevel[] = ["agent", "lead", "manager"];

export const placesOf = (agents: Agent[]): Place[] =>
  agents.map((agent) => ({ key: agent.id, level: agent.level ?? "agent", bossKey: agent.managerId ?? null, version: agent.version }));

export const reportsOf = (places: Place[], key: string) => places.filter((place) => place.bossKey === key);

/** An agent nobody reports to and that reports to nobody: it works alone, as without a hierarchy. */
export const isLoose = (places: Place[], place: Place) =>
  place.bossKey === null && place.level === "agent" && reportsOf(places, place.key).length === 0;

/** How many levels there are under an agent. */
function height(places: Place[], key: string): number {
  return Math.max(0, ...reportsOf(places, key).map((place) => 1 + height(places, place.key)));
}

function depth(places: Place[], key: string | null): number {
  const place = places.find((p) => p.key === key);
  return place ? 1 + depth(places, place.bossKey) : 0;
}

function isUnder(places: Place[], key: string, above: string): boolean {
  const boss = places.find((place) => place.key === key)?.bossKey ?? null;
  return boss !== null && (boss === above || isUnder(places, boss, above));
}

/** Gives everyone a level that fits their place, and changes no more than that needs. */
function settle(places: Place[]): Place[] {
  const level = new Map<string, number>();
  const wish = (place: Place): number =>
    Math.min(2, Math.max(RANK[place.level], ...reportsOf(places, place.key).map((report) => wish(report) + 1)));
  const walk = (place: Place, most: number) => {
    const mine = Math.min(most, Math.max(wish(place), height(places, place.key)));
    level.set(place.key, mine);
    for (const report of reportsOf(places, place.key)) walk(report, mine - 1);
  };
  for (const place of places) if (place.bossKey === null) walk(place, 2);
  return places.map((place) => ({ ...place, level: BY_RANK[level.get(place.key) ?? 0] ?? "agent" }));
}

/** Whether an agent can be put under another one, with everyone who reports to it. */
export function canMove(places: Place[], key: string, bossKey: string): boolean {
  if (key === bossKey || isUnder(places, bossKey, key)) return false;
  if (places.find((place) => place.key === key)?.bossKey === bossKey) return false;
  return depth(places, bossKey) + 1 + height(places, key) <= 3;
}

/** Puts an agent under another one, or under nobody. What cannot be is left as it was. */
export function move(places: Place[], key: string, bossKey: string | null): Place[] {
  if (bossKey !== null && !canMove(places, key, bossKey)) return places;
  return settle(places.map((place) => (place.key === key ? { ...place, bossKey } : place)));
}

/** The levels an agent can have where it stands: above everyone who reports to it, below whom it reports to. */
export function levelsFor(places: Place[], key: string): AgentLevel[] {
  const place = places.find((p) => p.key === key);
  const boss = places.find((p) => p.key === place?.bossKey);
  const least = Math.max(0, ...reportsOf(places, key).map((report) => RANK[report.level] + 1));
  return LEVELS.filter((level) => RANK[level] >= least && (!boss || RANK[level] < RANK[boss.level]));
}

export const setLevel = (places: Place[], key: string, level: AgentLevel): Place[] =>
  levelsFor(places, key).includes(level) ? places.map((place) => (place.key === key ? { ...place, level } : place)) : places;

/** Takes an agent out of the chart. Those who reported to it move up to whom it reported to. A new agent is dropped. */
export function takeOut(places: Place[], key: string): Place[] {
  const out = places.find((place) => place.key === key);
  if (!out) return places;
  const rest = places.map((place) => (place.bossKey === key ? { ...place, bossKey: out.bossKey } : place));
  return settle(
    out.newAgent
      ? rest.filter((place) => place.key !== key)
      : rest.map((place) => (place.key === key ? { ...place, bossKey: null, level: "agent" as const } : place)),
  );
}

export function addNew(places: Place[], newAgent: NewAgent, bossKey: string | null, level: AgentLevel = "agent"): Place[] {
  const number = 1 + Math.max(0, ...places.map((place) => (place.newAgent ? Number(place.key.replace("new-", "")) || 0 : 0)));
  const added: Place[] = [...places, { key: `new-${number}`, level, bossKey: null, newAgent }];
  return bossKey ? move(added, `new-${number}`, bossKey) : added;
}

export const sameChart = (a: Place[], b: Place[]) =>
  a.length === b.length &&
  a.every((place) => {
    const other = b.find((p) => p.key === place.key);
    return other !== undefined && other.level === place.level && other.bossKey === place.bossKey && !place.newAgent;
  });

/** Everyone who has a place, from the top down, with how deep they stand. Who works alone is left out. */
export function outline(places: Place[]): { place: Place; depth: number }[] {
  const below = (place: Place, depth: number): { place: Place; depth: number }[] => [
    { place, depth },
    ...reportsOf(places, place.key).flatMap((report) => below(report, depth + 1)),
  ];
  return places.filter((place) => place.bossKey === null && !isLoose(places, place)).flatMap((place) => below(place, 0));
}

// Where the cards are

export const CARD = { width: 232, height: 104 };
const GAP = { x: 28, y: 76 };
const LOOSE_IN_A_ROW = 4;

export interface Spot {
  key: string;
  x: number;
  y: number;
}

/**
 * The chart from the top down: everyone stands in the middle above those who report to them. The agents
 * without a place stand in rows below it. `looseY`: where those rows begin, or null when there are none.
 */
export function layout(places: Place[]): { spots: Spot[]; looseY: number | null } {
  const spots: Spot[] = [];
  let deepest = 0;
  /** Places an agent and everyone under it from `left` on. Gives back how wide that is. */
  const lay = (place: Place, left: number, row: number): number => {
    deepest = Math.max(deepest, row + 1);
    let width = 0;
    for (const report of reportsOf(places, place.key))
      width += (width ? GAP.x : 0) + lay(report, left + (width ? width + GAP.x : 0), row + 1);
    const whole = Math.max(width, CARD.width);
    spots.push({ key: place.key, x: left + (whole - CARD.width) / 2, y: row * (CARD.height + GAP.y) });
    return whole;
  };
  let left = 0;
  for (const place of places) {
    if (place.bossKey === null && !isLoose(places, place)) left += lay(place, left, 0) + GAP.x * 2;
  }
  const loose = places.filter((place) => isLoose(places, place));
  const looseY = loose.length ? deepest * (CARD.height + GAP.y) + (deepest ? 24 : 0) : null;
  loose.forEach((place, i) =>
    spots.push({
      key: place.key,
      x: (i % LOOSE_IN_A_ROW) * (CARD.width + GAP.x),
      y: (looseY ?? 0) + Math.floor(i / LOOSE_IN_A_ROW) * (CARD.height + GAP.x),
    }),
  );
  return { spots, looseY };
}

/** Of the cards that a dragged one touches, the one it covers most: that is where it is dropped. */
export function mostCovered(card: { x: number; y: number }, touched: { key: string; x: number; y: number }[]): string | null {
  const covered = (other: { x: number; y: number }) =>
    Math.max(CARD.width - Math.abs(card.x - other.x), 0) * Math.max(CARD.height - Math.abs(card.y - other.y), 0);
  return touched.reduce<{ key: string | null; area: number }>(
    (best, other) => (covered(other) > best.area ? { key: other.key, area: covered(other) } : best),
    { key: null, area: 0 },
  ).key;
}
