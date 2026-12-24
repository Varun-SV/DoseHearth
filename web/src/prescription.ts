import type { AiSettings, ScheduleRuleV2 } from "./api";

export type ScanTask = "local" | "ocr" | "vision" | "text" | "proposal";
export type ScanChoice = { task: ScanTask; label: string };
export function scanChoices(settings: AiSettings, media: string, hasText: boolean): ScanChoice[] {
  const choices: ScanChoice[] = [];
  const local = (settings.local_ocr_media_types ?? ["text/plain"]).includes(media);
  if (local) choices.push({ task: "local", label: media === "text/plain" ? "Read text only" : "Server OCR only" });
  if (!settings.provider_allowed || !settings.configured) return choices;
  if (media === "image/png" || media === "image/jpeg") {
    if (settings.vision_model) choices.push({ task: "vision", label: "Extract fields from image · " + settings.vision_model });
    if (settings.ocr_model) choices.push({ task: "ocr", label: "Transcribe image · " + settings.ocr_model });
  }
  if (settings.text_model && hasText) choices.push({ task: "proposal", label: "Use saved text · " + settings.text_model });
  if (settings.text_model && local) choices.push({ task: "text", label: "Extract fields from text · " + settings.text_model });
  return choices;
}

export const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
export type PrescriptionSchedule =
  | { kind: "fixed"; local_times: string[]; weekdays?: number[]; ambiguous_time_policy?: "earlier" | "later" }
  | { kind: "interval"; anchor_utc: string; every_hours: string }
  | { kind: "prn"; max_doses: number; rolling_window_hours: string; minimum_interval_hours?: string | null };

export function reviewedSchedule(value: unknown): PrescriptionSchedule | null {
  if (!value || typeof value !== "object" || !("kind" in value)) return null;
  const rule = value as PrescriptionSchedule;
  if (rule.kind === "fixed" && Array.isArray(rule.local_times) && rule.local_times.length &&
      rule.local_times.every(t => typeof t === "string") &&
      (!rule.weekdays || Array.isArray(rule.weekdays))) return rule;
  if (rule.kind === "interval" && rule.anchor_utc && Number(rule.every_hours) > 0) return rule;
  if (rule.kind === "prn" && rule.max_doses > 0 && Number(rule.rolling_window_hours) > 0) return rule;
  return null;
}

export function scheduleSummary(rule: PrescriptionSchedule): string {
  if (rule.kind === "interval") return "Every " + rule.every_hours + " hours from " + rule.anchor_utc;
  if (rule.kind === "prn") return "As needed · maximum " + rule.max_doses + " in " +
    rule.rolling_window_hours + " hours" + (rule.minimum_interval_hours ? " · minimum gap " + rule.minimum_interval_hours + " hours" : "");
  const days = rule.weekdays && rule.weekdays.length < 7 ? rule.weekdays.map(day => DAYS[day]).join(", ") : "Daily";
  return days + " at " + rule.local_times.join(", ") + (rule.ambiguous_time_policy === "later" ? " (later time if repeated)" : "");
}

export function approvedRule(rule: PrescriptionSchedule, startDate: string, ruleId: string, variantId: string): ScheduleRuleV2 {
  const ids = { rule_id: ruleId, dose_variant_id: variantId };
  if (rule.kind === "interval") return {
    ...ids, kind: "elapsed_interval", every_minutes: String(Number(rule.every_hours) * 60), anchor_utc: rule.anchor_utc,
  };
  if (rule.kind === "prn") return { ...ids, ...rule, minimum_interval_hours: rule.minimum_interval_hours ?? null };
  return {
    ...ids, kind: "calendar", local_times: rule.local_times, ambiguous_time_policy: rule.ambiguous_time_policy ?? "earlier",
    recurrence: rule.weekdays && rule.weekdays.length < 7
      ? { kind: "weekly", weekdays: rule.weekdays, anchor_date: startDate }
      : { kind: "daily", anchor_date: startDate },
  };
}
