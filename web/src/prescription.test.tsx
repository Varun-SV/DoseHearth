import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { api, type AiSettings } from "./api";
import { AddRegimenDialog } from "./RegimenForm";
import { approvedRule, scanChoices, scheduleSummary } from "./prescription";

const settings: AiSettings = {
  provider: "openai_compatible", configured: true, base_url: "http://localhost:11434/v1",
  ocr_model: "read", vision_model: "see", text_model: "write", api_key_configured: false,
  request_timeout_seconds: 90, updated_at: "2026-09-15T10:00:00Z",
  fallback_policy: "local_ocr_then_queue_model_required",
  provider_allowed: true, local_ocr_media_types: ["text/plain"],
};

describe("scan choices", () => {
  it("offers image models without Tesseract and a separate phone-text route", () => {
    expect(scanChoices(settings, "image/jpeg", false).map(c => c.task)).toEqual(["vision", "ocr"]);
    expect(scanChoices(settings, "image/png", true).map(c => c.task)).toEqual(["vision", "ocr", "proposal"]);
    expect(scanChoices(settings, "application/pdf", false)).toEqual([]);
    expect(scanChoices(settings, "text/plain", false).map(c => c.task)).toEqual(["local", "text"]);
  });

  it("keeps the local-only choice when a deployment disallows providers", () => {
    expect(scanChoices({ ...settings, provider_allowed: false }, "text/plain", true)
      .map(c => c.task)).toEqual(["local"]);
  });

  it("uploads non-Latin filenames and unknown PNG MIME types through browser-safe headers", async () => {
    const send = vi.fn(async (_path: string, _init: RequestInit) => new Response("{}"));
    vi.stubGlobal("fetch", send);
    vi.stubGlobal("document", { cookie: "" });
    try {
      await api.uploadDocument("p", "prescription", null, new File(["bytes"], "処方.png"));
      const headers = new Headers(send.mock.calls[0][1].headers);
      expect(headers.get("Content-Type")).toBe("image/png");
      expect(headers.get("X-DoseHearth-Filename-UTF8")).toBe("%E5%87%A6%E6%96%B9.png");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("activation of approved prescriptions", () => {
  const fixed = { kind: "fixed" as const, local_times: ["09:15"], weekdays: [0, 2] };
  it("previews the exact approved weekdays, times and clock policy", () => {
    const rule = approvedRule({ ...fixed, ambiguous_time_policy: "later" }, "2026-10-01", "r", "v");
    expect(rule).toMatchObject({
      kind: "calendar", local_times: ["09:15"], ambiguous_time_policy: "later",
      recurrence: { kind: "weekly", weekdays: [0, 2], anchor_date: "2026-10-01" },
    });
    expect(scheduleSummary(fixed)).toContain("Mon, Wed");
  });

  it("preserves interval anchors and as-needed limits", () => {
    const anchor = "2026-10-01T15:00:00Z";
    expect(approvedRule({ kind: "interval", every_hours: "1.5", anchor_utc: anchor }, "2026-10-02", "r", "v"))
      .toMatchObject({ kind: "elapsed_interval", every_minutes: "90", anchor_utc: anchor });
    expect(approvedRule({ kind: "prn", max_doses: 2, rolling_window_hours: "12" }, "2026-10-02", "r", "v"))
      .toMatchObject({ kind: "prn", max_doses: 2, rolling_window_hours: "12", minimum_interval_hours: null });
  });

  it.each([
    ["4.1", "246"],
    ["4.100", "246"],
    [".125", "7.5"],
    ["41e-1", "246"],
    ["0.0201", "1.206"],
    ["1.0000000000000001", "60.000000000000006"],
  ])("converts %s approved hours to exactly %s minutes", (every_hours, every_minutes) => {
    const rule = approvedRule({ kind: "interval", every_hours, anchor_utc: "2026-10-01T00:00:00Z" },
      "2026-10-01", "r", "v");
    expect(rule).toMatchObject({ kind: "elapsed_interval", every_minutes });
  });

  it("renders the approved rule instead of unrelated default times and gates activation on a preview", () => {
    const html = renderToStaticMarkup(<AddRegimenDialog profiles={[]} medications={[]} anchors={[]}
      approvedSchedule={fixed} lockSourceSelection onClose={() => {}} onDone={() => {}} />);
    expect(html).toContain("09:15");
    expect(html).not.toContain("08:00, 20:00");
    expect(html).toMatch(/type="submit" disabled/);
  });
});
