import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { ScheduledDose } from "./api";
import { DoseActions } from "./DoseActions";

describe("prescription outcome choices", () => {
  it("offers a permitted correction from taken to refused", () => {
    const dose = { status: "taken", recorded_action: "taken", medication_wording: "Example",
      allowed_actions: ["taken", "refused"] } as ScheduledDose;
    const html = renderToStaticMarkup(<DoseActions dose={dose} onResolve={() => undefined} />);
    expect(html).toContain('value="refused"');
    expect(html).not.toContain('value="skipped"');
    expect(html).not.toContain('value="taken"');
  });
});
