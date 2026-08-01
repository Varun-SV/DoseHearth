import { describe, expect, it } from "vitest";
import { inventoryState, pluralize } from "./domain";

describe("inventoryState", () => {
  it("uses deterministic warning boundaries", () => {
    expect(inventoryState(11)).toBe("healthy");
    expect(inventoryState(10)).toBe("low");
    expect(inventoryState(3)).toBe("critical");
    expect(inventoryState(null)).toBe("unknown");
  });
});

describe("pluralize", () => {
  it("uses the singular only for one", () => {
    expect(pluralize(1, "dose")).toBe("1 dose");
    expect(pluralize(2, "dose")).toBe("2 doses");
  });
});
