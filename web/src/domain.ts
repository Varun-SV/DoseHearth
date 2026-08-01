export type InventoryState = "healthy" | "low" | "critical" | "unknown";

export function inventoryState(daysRemaining: number | null): InventoryState {
  if (daysRemaining === null || !Number.isFinite(daysRemaining)) return "unknown";
  if (daysRemaining <= 3) return "critical";
  if (daysRemaining <= 10) return "low";
  return "healthy";
}

export function pluralize(value: number, singular: string, plural = `${singular}s`): string {
  return `${value} ${value === 1 ? singular : plural}`;
}
