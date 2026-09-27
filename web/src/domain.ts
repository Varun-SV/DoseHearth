import type { DoseStatus, ProfileScope, ScheduledDose } from "./api";

export type InventoryState = "healthy" | "low" | "critical" | "unknown";

/**
 * Whether the account's profile scope grants `action` on at least one
 * profile. A caregiver or guest can be granted per-profile capabilities
 * (view_documents, upload_documents, view_records, ...) that the server
 * already authorizes independently of household role; the web client must
 * check for those grants rather than relying on role alone, or a correctly
 * granted user is left unable to reach the feature through the UI.
 */
export function hasGrantedAction(profileScope: ProfileScope | null, action: string): boolean {
  return profileScope?.capabilities.some((capability) => capability.actions.includes(action)) ?? false;
}

/** Match the server's two-dimensional action + record-category check. */
export function hasGrantedCapability(
  profileScope: ProfileScope | null,
  action: string,
  category: string,
): boolean {
  return (
    profileScope?.capabilities.some(
      (capability) =>
        capability.actions.includes(action) && capability.record_categories.includes(category),
    ) ?? false
  );
}

/**
 * Whether `action` is granted on the specific `profileId`, unlike
 * hasGrantedAction's "on at least one profile" check. Dose-mutation controls
 * are rendered per occurrence, each tied to one profile, and the server
 * authorizes log_dose per profile -- a grant on a different profile the
 * caller can see must not unlock controls for this one.
 */
export function hasGrantedActionForProfile(
  profileScope: ProfileScope | null,
  profileId: string,
  action: string,
): boolean {
  return (
    profileScope?.capabilities.some(
      (capability) => capability.profile_id === profileId && capability.actions.includes(action),
    ) ?? false
  );
}

export function hasGrantedCapabilityForProfile(
  profileScope: ProfileScope | null,
  profileId: string,
  action: string,
  category: string,
): boolean {
  return (
    profileScope?.capabilities.some(
      (capability) =>
        capability.profile_id === profileId &&
        capability.actions.includes(action) &&
        capability.record_categories.includes(category),
    ) ?? false
  );
}

export function canUseDoseAction(
  role: string | null,
  profileScope: ProfileScope | null,
  profileId: string,
  action: string,
): boolean {
  if (role === "manager" || role === "member") return true;
  return role === "caregiver" && hasGrantedActionForProfile(profileScope, profileId, action);
}

export function canLoadDocumentCollections(canView: boolean, canManage: boolean): boolean {
  return canView || canManage;
}

export function inventoryState(daysRemaining: number | null): InventoryState {
  if (daysRemaining === null || !Number.isFinite(daysRemaining)) return "unknown";
  if (daysRemaining <= 3) return "critical";
  if (daysRemaining <= 10) return "low";
  return "healthy";
}

export function pluralize(value: number, singular: string, plural = `${singular}s`): string {
  return `${value} ${value === 1 ? singular : plural}`;
}

/** Initials for an avatar, from one or two words of a display name. */
export function initialsOf(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "?";
  if (words.length === 1) return words[0]!.slice(0, 2).toUpperCase();
  return (words[0]![0]! + words[words.length - 1]![0]!).toUpperCase();
}

const TONES = ["violet", "orange", "mint", "blue"] as const;
export type Tone = (typeof TONES)[number];

/** Stable colour for a profile, derived from its id so it survives reordering. */
export function toneFor(id: string): Tone {
  let hash = 0;
  for (let index = 0; index < id.length; index += 1) {
    hash = (hash * 31 + id.charCodeAt(index)) >>> 0;
  }
  return TONES[hash % TONES.length]!;
}

export function doseStatusLabel(status: DoseStatus): string {
  switch (status) {
    case "taken":
      return "Taken";
    case "skipped":
      return "Skipped";
    case "refused":
      return "Refused";
    case "held":
      return "Held";
    case "vomited":
      return "Vomited";
    case "other":
      return "Other outcome";
    case "missed":
      return "Missed";
    case "due":
      return "Due now";
    case "overdue":
      return "Overdue";
    default:
      return "Upcoming";
  }
}

/** True once a dose has an outcome, so the log buttons can be hidden. */
export function isResolved(status: DoseStatus): boolean {
  return (
    status === "taken" ||
    status === "skipped" ||
    status === "refused" ||
    status === "held" ||
    status === "vomited" ||
    status === "other" ||
    status === "missed"
  );
}

/** Days remaining, without rounding a real shortfall down to a bare "0 days". */
export function formatDaysRemaining(days: number | null): string {
  if (days === null || !Number.isFinite(days)) return "No active dosing";
  if (days < 1) return "Under a day";
  return pluralize(Math.floor(days), "day");
}

export function formatTime(iso: string, timezone?: string | null): string {
  return new Date(iso).toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: timezone ?? undefined,
  });
}

export function formatDay(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
  });
}

/** Doses still needing a decision, most urgent first. */
export function needsAttention(doses: ScheduledDose[]): ScheduledDose[] {
  return doses
    .filter((dose) => dose.status === "overdue" || dose.status === "due")
    .sort((left, right) => left.scheduled_at.localeCompare(right.scheduled_at));
}

/**
 * Progress counts doses whose time has passed, plus any already recorded.
 *
 * Someone can take a dose early, so a recorded outcome has to count even when
 * its scheduled instant is still ahead; otherwise logging a dose would leave
 * the tally unchanged.
 */
export function countResolvedToday(doses: ScheduledDose[]): { resolved: number; total: number } {
  const now = Date.now();
  const counted = doses.filter(
    (dose) => new Date(dose.scheduled_at).getTime() <= now || isResolved(dose.status),
  );
  return {
    resolved: counted.filter((dose) => isResolved(dose.status)).length,
    total: counted.length,
  };
}
