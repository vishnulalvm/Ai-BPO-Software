import { afterEach, beforeEach, expect, it } from "vitest";
import { firstTime, rememberEntrances } from "./entrance";

let stop: () => void;
beforeEach(() => {
  stop = rememberEntrances();
});
afterEach(() => {
  stop();
  document.body.replaceChildren();
});

/** Puts something on the screen as a page does, with an icon inside it. */
function show(key: string) {
  const card = document.createElement("div");
  const entering = firstTime(key);
  if (entering) card.dataset.entering = entering;
  const icon = card.appendChild(document.createElement("i"));
  document.body.append(card);
  return { card, icon };
}

const end = (element: Element) => element.dispatchEvent(new Event("animationend", { bubbles: true }));

it("moves in the first time, and is simply there when its page is opened again", () => {
  const { card } = show("card:1");
  expect(card.dataset.entering).toBe("card:1");
  end(card);

  // Also when it is only hidden and shown again, without being drawn anew.
  expect(card.dataset.entering).toBeUndefined();
  expect(show("card:1").card.dataset.entering).toBeUndefined();
  // What arrives later still moves in.
  expect(show("card:2").card.dataset.entering).toBe("card:2");
});

it("is not taken for shown when it was left before it had moved in, or when an icon in it moved", () => {
  const { card, icon } = show("card:3");
  end(icon);
  expect(card.dataset.entering).toBe("card:3");
  card.remove();
  expect(show("card:3").card.dataset.entering).toBe("card:3");
});
