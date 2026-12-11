import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { loadDemo } from "../test/workspace";
import { DeleteCompany } from "./DeleteCompany";

const NAME = "Northstar Distribution";
const lastToast = () => useStore.getState().toasts.at(-1)?.message;

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Delete company" }));
  return within(screen.getByRole("dialog", { name: `Delete ${NAME}?` }));
}

beforeEach(loadDemo);

describe("DeleteCompany", () => {
  it("is shown to owners only", () => {
    signInAs("admin");
    const { unmount } = render(<DeleteCompany />);
    expect(screen.queryByRole("button", { name: "Delete company" })).not.toBeInTheDocument();
    unmount();

    signInAs("owner");
    render(<DeleteCompany />);
    expect(screen.getByRole("heading", { name: "Delete this company" })).toBeVisible();
    expect(screen.getByText(/Removes Northstar Distribution and everything in it, for everyone/)).toBeVisible();
  });

  it("deletes only once the company's name is typed, and then the account says what is left", async () => {
    const user = userEvent.setup();
    signInAs("owner");
    const calls = mockApi({ "POST /company/delete": { status: 204 }, "GET /me": { body: { user: ASHA, memberships: [] } } });
    render(<DeleteCompany />);

    const dialog = await open(user);
    expect(dialog.getByText(/its agents, tasks, chats, files, notes, connections and audit log/)).toBeVisible();
    const confirm = dialog.getByRole("button", { name: "Delete company" });
    expect(confirm).toBeDisabled();
    await user.type(dialog.getByLabelText("Type the company's name to confirm"), "Northstar");
    expect(confirm).toBeDisabled();
    await user.type(dialog.getByLabelText("Type the company's name to confirm"), "  distribution ");
    expect(confirm).toBeEnabled();
    await user.click(confirm);

    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ name: "Northstar  distribution " });
    await expect.poll(() => useSession.getState().companyId).toBeNull();
    expect(lastToast()).toBe("Northstar Distribution was deleted");
  });

  it("keeps the dialog and says why when the company could not be deleted", async () => {
    const user = userEvent.setup();
    signInAs("owner");
    const refusal = "The company's files could not be deleted just now, so the company was not deleted. Try again in a minute.";
    const calls = mockApi({ "POST /company/delete": problem(503, "unavailable", refusal) });
    render(<DeleteCompany />);

    const dialog = await open(user);
    await user.type(dialog.getByLabelText("Type the company's name to confirm"), NAME);
    await user.click(dialog.getByRole("button", { name: "Delete company" }));

    expect(await dialog.findByRole("alert")).toHaveTextContent(refusal);
    expect(dialog.getByLabelText("Type the company's name to confirm")).toHaveValue(NAME);
    expect(dialog.getByRole("button", { name: "Delete company" })).toBeEnabled();
    expect(calls.some((c) => c.path === "/me")).toBe(false);
  });

  it("deletes nothing when the dialog is cancelled", async () => {
    const user = userEvent.setup();
    signInAs("owner");
    const calls = mockApi({});
    render(<DeleteCompany />);

    const dialog = await open(user);
    await user.click(dialog.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(calls).toHaveLength(0);
  });
});
