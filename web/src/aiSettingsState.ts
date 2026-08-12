import type { AiSettings } from "./api";

export interface AiSettingsDraft {
  baseUrl: string;
  apiKey: string;
  clearApiKey: boolean;
  ocrModel: string;
  visionModel: string;
  textModel: string;
  timeoutSeconds: number;
}

function clean(value: string | null | undefined): string {
  return (value ?? "").trim();
}

export function hasUnsavedAiSettings(
  settings: AiSettings,
  draft: AiSettingsDraft,
): boolean {
  return (
    clean(draft.baseUrl) !== clean(settings.base_url) ||
    clean(draft.apiKey) !== "" ||
    draft.clearApiKey ||
    clean(draft.ocrModel) !== clean(settings.ocr_model) ||
    clean(draft.visionModel) !== clean(settings.vision_model) ||
    clean(draft.textModel) !== clean(settings.text_model) ||
    draft.timeoutSeconds !== settings.request_timeout_seconds
  );
}
