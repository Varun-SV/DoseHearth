import { describe, expect, it } from "vitest";

import { nowInTimezone } from "./ProfileAccessAdmin";
import { zonedDateTimeToIso } from "./RegimenForm";

describe("ending a travel context", () => {
  // 2026-08-14T18:00Z is 2026-08-14 19:00 in London and 2026-08-14 23:30 in
  // Kolkata: a manager sitting in Kolkata must still be offered, and be read
  // back at, the London wall clock when ending a London trip.
  const instant = new Date("2026-08-14T18:00:00Z");

  it("offers the default in the context timezone, not the browser's", () => {
    expect(nowInTimezone("Europe/London", instant)).toBe("2026-08-14T19:00");
    expect(nowInTimezone("Asia/Kolkata", instant)).toBe("2026-08-14T23:30");
  });

  it("reads the entered wall clock back in the context timezone", () => {
    // Noon in London is 11:00Z in August (BST), not 06:30Z as a bare
    // new Date() parse would give a browser running on Asia/Kolkata.
    expect(zonedDateTimeToIso("2026-08-14T12:00", "Europe/London")).toBe(
      "2026-08-14T11:00:00.000Z",
    );
  });

  it("round-trips the offered default back to the same instant", () => {
    const offered = nowInTimezone("Europe/London", instant);
    expect(new Date(zonedDateTimeToIso(offered, "Europe/London")).getTime()).toBe(
      instant.getTime(),
    );
  });
});
