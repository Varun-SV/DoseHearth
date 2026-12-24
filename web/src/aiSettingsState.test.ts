import { describe, expect, it } from "vitest";

import type { AiSettings } from "./api";
import { hasUnsavedAiSettings, type AiSettingsDraft } from "./aiSettingsState";

const SETTINGS: AiSettings = {
  provider_allowed: true,
  local_ocr_media_types: ["text/plain"],
  provider: "openai_compatible",
  configured: true,
  base_url: "http://127.0.0.1:11434/v1",
  api_key_configured: true,
  ocr_model: "ocr",
  vision_model: "vision",
  text_model: "text",
  request_timeout_seconds: 10,
  fallback_policy: "local_ocr_then_queue_model_required",
  updated_at: "2026-08-12T00:00:00Z",
};

const DRAFT: AiSettingsDraft = {
  baseUrl: SETTINGS.base_url ?? "",
  apiKey: "",
  clearApiKey: false,
  ocrModel: SETTINGS.ocr_model ?? "",
  visionModel: SETTINGS.vision_model ?? "",
  textModel: SETTINGS.text_model ?? "",
  timeoutSeconds: SETTINGS.request_timeout_seconds,
};

describe("hasUnsavedAiSettings", () => {
  it("allows probes only when the form still matches the saved configuration", () => {
    expect(hasUnsavedAiSettings(SETTINGS, DRAFT)).toBe(false);
  });

  it("treats endpoint, key, model, timeout, and key-removal edits as unsaved", () => {
    expect(
      hasUnsavedAiSettings(SETTINGS, { ...DRAFT, baseUrl: "http://new-host:8000/v1" }),
    ).toBe(true);
    expect(hasUnsavedAiSettings(SETTINGS, { ...DRAFT, apiKey: "replacement" })).toBe(true);
    expect(hasUnsavedAiSettings(SETTINGS, { ...DRAFT, clearApiKey: true })).toBe(true);
    expect(hasUnsavedAiSettings(SETTINGS, { ...DRAFT, visionModel: "new-vision" })).toBe(true);
    expect(hasUnsavedAiSettings(SETTINGS, { ...DRAFT, timeoutSeconds: 30 })).toBe(true);
  });

  it("ignores surrounding whitespace that the server trims on save", () => {
    expect(
      hasUnsavedAiSettings(SETTINGS, {
        ...DRAFT,
        baseUrl: `  ${DRAFT.baseUrl}  `,
        visionModel: `  ${DRAFT.visionModel}  `,
      }),
    ).toBe(false);
  });
});
