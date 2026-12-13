import { describe, expect, it } from "vitest";
import { brief } from "./format";

describe("brief", () => {
  it("shortens a count of a thousand or more", () => {
    expect(brief(950)).toBe("950");
    expect(brief(1000)).toBe("1k");
    expect(brief(8257)).toBe("8.3k");
    expect(brief(23_550)).toBe("24k");
    expect(brief(999_999)).toBe("1M");
    expect(brief(1_250_000)).toBe("1.3M");
  });
});
