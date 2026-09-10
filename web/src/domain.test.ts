import { describe, expect, it } from "vitest";
import type { ProfileScope, ScheduledDose } from "./api";
import {
  countResolvedToday,
  canLoadDocumentCollections,
  canUseDoseAction,
  doseStatusLabel,
  formatDaysRemaining,
  hasGrantedAction,
  hasGrantedActionForProfile,
  hasGrantedCapability,
  hasGrantedCapabilityForProfile,
  initialsOf,
  inventoryState,
  isResolved,
  needsAttention,
  pluralize,
  toneFor,
} from "./domain";
import { zonedDateTimeToIso } from "./RegimenForm";

function dose(overrides: Partial<ScheduledDose>): ScheduledDose {
  return {
    occurrence_id: "occurrence",
    rule_id: "rule",
    dose_variant_id: "variant",
    dose_variant_label: "Standard dose",
    regimen_id: "regimen",
    profile_id: "profile",
    profile_name: "Amma",
    medication_id: "medication",
    medication_wording: "Metformin 500mg tablet",
    scheduled_at: new Date().toISOString(),
    nominal_local: null,
    nominal_slot: null,
    timezone: null,
    prescribed_quantity: "1",
    prescribed_unit: "tablet",
    inventory_quantity: "1",
    inventory_unit: "tablet",
    dose_quantity: "1",
    dose_unit: "tablet",
    status: "upcoming",
    recorded_action: null,
    recorded_at: null,
    resolution_revision: 0,
    inventory_status: "not_required",
    reminder_policy: {
      enabled: true,
      due_grace_minutes: 60,
      re_alert_interval_minutes: 15,
      max_re_alerts: 2,
      escalation_after_minutes: 90,
      channels: ["in_app"],
    },
    reminder_status: "pending",
    reminder_revision: 0,
    reminder_re_alert_count: 0,
    reminder_next_alert_at: null,
    ...overrides,
  };
}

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

describe("initialsOf", () => {
  it("takes the first and last word", () => {
    expect(initialsOf("Amma")).toBe("AM");
    expect(initialsOf("Varun Sivakumar")).toBe("VS");
    expect(initialsOf("  a  b  c ")).toBe("AC");
  });

  it("survives an empty name", () => {
    expect(initialsOf("   ")).toBe("?");
  });
});

describe("toneFor", () => {
  it("is stable for the same id", () => {
    expect(toneFor("abc")).toBe(toneFor("abc"));
  });
});

describe("doseStatusLabel", () => {
  it("names every outcome", () => {
    expect(doseStatusLabel("taken")).toBe("Taken");
    expect(doseStatusLabel("overdue")).toBe("Overdue");
    expect(doseStatusLabel("upcoming")).toBe("Upcoming");
  });

  it("names the outcomes added alongside taken/skipped/refused", () => {
    expect(doseStatusLabel("held")).toBe("Held");
    expect(doseStatusLabel("vomited")).toBe("Vomited");
    expect(doseStatusLabel("other")).toBe("Other outcome");
  });
});

describe("isResolved", () => {
  it("treats a recorded outcome as resolved", () => {
    expect(isResolved("taken")).toBe(true);
    expect(isResolved("skipped")).toBe(true);
    expect(isResolved("due")).toBe(false);
    expect(isResolved("overdue")).toBe(false);
  });

  it("treats the outcomes added alongside taken/skipped/refused as resolved too", () => {
    // Recording one of these must hide the logging controls and count
    // toward the resolved tally, exactly like "taken" or "skipped" --
    // otherwise the row still looks unresolved and a user can submit a
    // contradictory second resolution.
    expect(isResolved("held")).toBe(true);
    expect(isResolved("vomited")).toBe(true);
    expect(isResolved("other")).toBe(true);
  });
});

describe("needsAttention", () => {
  it("lists only unresolved doses, most urgent first", () => {
    const older = new Date(Date.now() - 7_200_000).toISOString();
    const newer = new Date(Date.now() - 60_000).toISOString();
    const result = needsAttention([
      dose({ occurrence_id: "b", status: "due", scheduled_at: newer }),
      dose({ occurrence_id: "a", status: "overdue", scheduled_at: older }),
      dose({ occurrence_id: "c", status: "taken", scheduled_at: older }),
      dose({ occurrence_id: "d", status: "upcoming" }),
    ]);
    expect(result.map((item) => item.occurrence_id)).toEqual(["a", "b"]);
  });
});

describe("countResolvedToday", () => {
  it("counts doses whose time has passed", () => {
    const past = new Date(Date.now() - 3_600_000).toISOString();
    const future = new Date(Date.now() + 3_600_000).toISOString();
    const result = countResolvedToday([
      dose({ status: "taken", scheduled_at: past }),
      dose({ status: "overdue", scheduled_at: past }),
      dose({ status: "upcoming", scheduled_at: future }),
    ]);
    expect(result).toEqual({ resolved: 1, total: 2 });
  });

  it("counts a dose taken ahead of its scheduled time", () => {
    const future = new Date(Date.now() + 3_600_000).toISOString();
    expect(countResolvedToday([dose({ status: "taken", scheduled_at: future })])).toEqual({
      resolved: 1,
      total: 1,
    });
  });

  it("counts a vomited or held dose recorded ahead of its scheduled time", () => {
    const future = new Date(Date.now() + 3_600_000).toISOString();
    expect(countResolvedToday([dose({ status: "vomited", scheduled_at: future })])).toEqual({
      resolved: 1,
      total: 1,
    });
    expect(countResolvedToday([dose({ status: "held", scheduled_at: future })])).toEqual({
      resolved: 1,
      total: 1,
    });
  });
});

describe("formatDaysRemaining", () => {
  it("does not round a real shortfall down to zero days", () => {
    expect(formatDaysRemaining(0.67)).toBe("Under a day");
    expect(formatDaysRemaining(1)).toBe("1 day");
    expect(formatDaysRemaining(14.5)).toBe("14 days");
    expect(formatDaysRemaining(null)).toBe("No active dosing");
  });
});

describe("zonedDateTimeToIso", () => {
  it("interprets regimen boundaries in the selected home timezone", () => {
    expect(zonedDateTimeToIso("2026-08-21T08:00", "Asia/Kolkata"))
      .toBe("2026-08-21T02:30:00.000Z");
  });

  it("rejects a nonexistent local time at a DST jump", () => {
    expect(() => zonedDateTimeToIso("2026-03-08T02:30", "America/New_York"))
      .toThrow(/does not exist/);
  });
});

describe("hasGrantedAction", () => {
  function scope(actions: string[]): ProfileScope {
    return {
      mode: "delegated",
      profile_ids: ["profile-1"],
      capabilities: [
        { profile_id: "profile-1", actions, record_categories: [], expires_at: null },
      ],
    };
  }

  it("is true once the action is granted on at least one profile", () => {
    expect(hasGrantedAction(scope(["view_documents", "view_schedule"]), "view_documents")).toBe(true);
  });

  it("is false when the account has no grant for that action", () => {
    expect(hasGrantedAction(scope(["view_schedule"]), "view_documents")).toBe(false);
  });

  it("is false for a manager with household-wide scope and no explicit grants", () => {
    expect(
      hasGrantedAction({ mode: "household", profile_ids: [], capabilities: [] }, "view_documents"),
    ).toBe(false);
  });

  it("is false before the profile scope has loaded", () => {
    expect(hasGrantedAction(null, "view_documents")).toBe(false);
  });
});

describe("hasGrantedActionForProfile", () => {
  const twoProfileScope: ProfileScope = {
    mode: "delegated",
    profile_ids: ["profile-1", "profile-2"],
    capabilities: [
      {
        profile_id: "profile-1",
        actions: ["view_schedule", "log_dose"],
        record_categories: [],
        expires_at: null,
      },
      {
        profile_id: "profile-2",
        actions: ["view_schedule"],
        record_categories: [],
        expires_at: null,
      },
    ],
  };

  it("is true when the action is granted on that specific profile", () => {
    expect(hasGrantedActionForProfile(twoProfileScope, "profile-1", "log_dose")).toBe(true);
  });

  it("is false when the action is granted on a different profile only", () => {
    expect(hasGrantedActionForProfile(twoProfileScope, "profile-2", "log_dose")).toBe(false);
  });

  it("is false before the profile scope has loaded", () => {
    expect(hasGrantedActionForProfile(null, "profile-1", "log_dose")).toBe(false);
  });
});

describe("record capabilities", () => {
  const scoped: ProfileScope = {
    mode: "delegated",
    profile_ids: ["profile-1", "profile-2"],
    capabilities: [
      {
        profile_id: "profile-1",
        actions: ["upload_documents"],
        record_categories: ["documents"],
        expires_at: null,
      },
      {
        profile_id: "profile-2",
        actions: ["upload_documents"],
        record_categories: ["records"],
        expires_at: null,
      },
    ],
  };

  it("requires the action and category on the same capability", () => {
    expect(hasGrantedCapability(scoped, "upload_documents", "documents")).toBe(true);
    expect(
      hasGrantedCapabilityForProfile(
        scoped,
        "profile-1",
        "upload_documents",
        "documents",
      ),
    ).toBe(true);
    expect(
      hasGrantedCapabilityForProfile(
        scoped,
        "profile-2",
        "upload_documents",
        "documents",
      ),
    ).toBe(false);
  });
});

describe("capability-gated record and dose controls", () => {
  const scoped: ProfileScope = {
    mode: "delegated",
    profile_ids: ["profile-1", "profile-2"],
    capabilities: [
      {
        profile_id: "profile-1",
        actions: ["log_dose", "acknowledge_attention"],
        record_categories: ["doses"],
        expires_at: null,
      },
    ],
  };

  it("requires either document-read or manager access before loading collections", () => {
    expect(canLoadDocumentCollections(false, false)).toBe(false);
    expect(canLoadDocumentCollections(true, false)).toBe(true);
    expect(canLoadDocumentCollections(false, true)).toBe(true);
  });

  it("keeps guest mutation controls closed even if malformed scope claims an action", () => {
    expect(canUseDoseAction("guest", scoped, "profile-1", "log_dose")).toBe(false);
  });

  it("honors caregiver actions only on the specifically granted profile", () => {
    expect(canUseDoseAction("caregiver", scoped, "profile-1", "log_dose")).toBe(true);
    expect(canUseDoseAction("caregiver", scoped, "profile-2", "log_dose")).toBe(false);
  });
});
