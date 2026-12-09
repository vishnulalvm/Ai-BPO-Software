import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { toWorkspace } from "../api/adapt";
import type { Schemas } from "../lib/api";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, CHAT, TASK, answered, file, replies, said } from "../test/replies";
import { ChatPage } from "./Chat";

const state = () => useStore.getState();
const answer = () => state().chats[0]!.messages.find((m) => m.id === "m2")!;

/** Opens the chat with one message and the agent's answer to it. Gives the requests that were made. */
async function open(reply: Partial<Schemas["ChatMessageOut"]>, routes: Parameters<typeof mockApi>[0] = {}) {
  const messages = [
    said("m1", "Is the rent paid?", { files: [file("f1", "rent-receipt.pdf")] }),
    answered("m2", "", { replyTo: "m1", ...reply }),
  ];
  const calls = mockApi({ "GET /chats/chat-1": { body: { ...CHAT, messages } }, ...routes });
  renderWithQueries(<ChatPage chatId="chat-1" />);
  await screen.findByText("Is the rent paid?");
  return calls;
}

beforeEach(() => {
  const own = signInAs("owner");
  state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
  // jsdom has no layout: the page asks whether the window is wide, and scrolls to the newest message.
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

describe("an agent's answer", () => {
  it("shows that the agent is replying, then the text as it arrives, with its formatting", async () => {
    await open({ state: "writing" });

    expect(screen.getByRole("status", { name: `${AGENT.name} is replying` })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: `Stop ${AGENT.name}'s answer` })).toBeInTheDocument();
    // The file is kept with the message, and opens from there.
    expect(screen.getByRole("button", { name: /rent-receipt\.pdf.*2\spages, 184 KB/ })).toBeInTheDocument();

    const first = "The rent is **paid**:\n\n- ₹45,000 on 2 December\n- nothing";
    act(() => void state().receiveChatDelta("chat-1", "m2", 0, first));
    act(() => void state().receiveChatDelta("chat-1", "m2", first.length, " else is open"));

    expect(screen.queryByRole("status", { name: `${AGENT.name} is replying` })).not.toBeInTheDocument();
    expect(screen.getByText("paid").tagName).toBe("STRONG");
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual(
      expect.arrayContaining(["₹45,000 on 2 December", "nothing else is open"]),
    );
    // It is still being written, so it can still be stopped, and there is nothing to ask again for.
    expect(screen.getByRole("button", { name: `Stop ${AGENT.name}'s answer` })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: `Ask ${AGENT.name} again` })).not.toBeInTheDocument();
  });

  it("shows formatting, and nothing a text could use to do harm", async () => {
    const text = [
      "# Summary",
      "See [the guide](https://example.com/guide) and [this](javascript:alert(1)).",
      '<img src="x" onerror="alert(1)"> <script>alert(1)</script>',
      "![a picture](https://example.com/track.png)",
      "Run `tally sync` first.",
    ].join("\n\n");
    await open({ text });

    const guide = screen.getByRole("link", { name: "the guide" });
    expect(guide).toHaveAttribute("href", "https://example.com/guide");
    expect(guide).toHaveAttribute("target", "_blank");
    expect(guide).toHaveAttribute("rel", "noreferrer noopener");
    // An address that would run code is not an address any more.
    expect(screen.getByText("this")).not.toHaveAttribute("href", expect.stringContaining("javascript"));
    expect(document.querySelector("img, script")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Summary" })).not.toBeInTheDocument();
    expect(screen.getByText("Summary")).toBeInTheDocument();
    expect(screen.getByText("tally sync").tagName).toBe("CODE");
  });

  it("stops when the person asks, and can then be asked for again", async () => {
    const user = userEvent.setup();
    const calls = await open(
      { state: "writing", text: "The rent" },
      {
        "POST /chats/chat-1/messages/m2/stop": { body: answered("m2", "The rent", { state: "stopped", replyTo: "m1" }) },
        "POST /chats/chat-1/messages/m2/retry": { body: answered("m2", "", { state: "writing", replyTo: "m1" }) },
      },
    );

    await user.click(await screen.findByRole("button", { name: `Stop ${AGENT.name}'s answer` }));

    expect(await screen.findByText("You stopped this answer.")).toBeInTheDocument();
    expect(screen.getByText("The rent")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: `Stop ${AGENT.name}'s answer` })).not.toBeInTheDocument();
    await waitFor(() => expect(calls.some((call) => call.path === "/chats/chat-1/messages/m2/stop")).toBe(true));

    await user.click(screen.getByRole("button", { name: `Ask ${AGENT.name} again` }));

    expect(await screen.findByRole("status", { name: `${AGENT.name} is replying` })).toBeInTheDocument();
    expect(screen.queryByText("You stopped this answer.")).not.toBeInTheDocument();
    expect(answer()).toMatchObject({ state: "writing", text: "" });
  });

  it("says why no answer came, and asks again on request", async () => {
    const user = userEvent.setup();
    const reason = "Claude is busy or cannot be reached right now. Try again in a few minutes.";
    let refuse = true;
    await open(
      { state: "failed", text: reason },
      {
        "POST /chats/chat-1/messages/m2/retry": () =>
          refuse
            ? problem(422, "invalid", "This agent no longer exists or is switched off. Send your message to another agent.")
            : { body: answered("m2", "", { state: "writing", replyTo: "m1" }) },
      },
    );

    expect(await screen.findByText(reason)).toBeInTheDocument();
    const again = screen.getByRole("button", { name: `Ask ${AGENT.name} again` });

    await user.click(again);
    // The reason is a toast (the app's frame shows those), and the answer stays as it was.
    await waitFor(() =>
      expect(state().toasts.at(-1)).toMatchObject({
        tone: "failure",
        message: "This agent no longer exists or is switched off. Send your message to another agent.",
      }),
    );
    expect(screen.getByText(reason)).toBeInTheDocument();

    refuse = false;
    await user.click(again);
    expect(await screen.findByRole("status", { name: `${AGENT.name} is replying` })).toBeInTheDocument();
    expect(screen.queryByText(reason)).not.toBeInTheDocument();
  });

  it("is not offered again when it has already created a task", async () => {
    await open({ state: "stopped", text: "I created the task and", taskId: TASK.id });

    expect(await screen.findByText("You stopped this answer.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: new RegExp(TASK.title) })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: `Ask ${AGENT.name} again` })).not.toBeInTheDocument();
  });
});

describe("the list of chats", () => {
  it("renames a chat in place", async () => {
    const user = userEvent.setup();
    const calls = await open({ text: "Yes." }, { "PATCH /chats/chat-1": { body: { ...CHAT, title: "Rent, December" } } });
    const list = within(screen.getByRole("complementary", { name: "Chats" }));

    await user.click(list.getByRole("button", { name: `Rename chat ${CHAT.title}` }));
    const box = list.getByLabelText(`New title for ${CHAT.title}`);
    expect(box).toHaveValue(CHAT.title);
    await user.clear(box);
    await user.type(box, "Rent, December{Enter}");

    expect(await list.findByRole("link", { name: "Rent, December" })).toBeInTheDocument();
    expect(calls.find((call) => call.method === "PATCH")?.body).toEqual({ title: "Rent, December" });

    // Escape leaves the title as it is.
    await user.click(list.getByRole("button", { name: "Rename chat Rent, December" }));
    await user.type(list.getByLabelText("New title for Rent, December"), " and more{Escape}");
    expect(list.getByRole("link", { name: "Rent, December" })).toBeInTheDocument();
    expect(calls.filter((call) => call.method === "PATCH")).toHaveLength(1);
  });
});
