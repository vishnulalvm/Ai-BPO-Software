import { fireEvent, screen } from "@testing-library/react";

/**
 * Opens one tab of the task that is open: "Overview" (where it starts), "Steps", "Files", "Activity" or "Chat".
 * What the other tabs hold is on the page but hidden, so a query by role does not find it until its tab is shown.
 */
export function showTab(name: "Overview" | "Steps" | "Files" | "Activity" | "Chat") {
  fireEvent.click(screen.getByRole("tab", { name: new RegExp(`^${name}`) }));
}
