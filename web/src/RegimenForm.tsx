import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { approvedRule, hoursToMinutes, scheduleSummary, type PrescriptionSchedule } from "./prescription";
import { uuid } from "./uuid";
import {
  api,
  type Medication,
  type OccurrencePreview,
  type Profile,
  type RegimenCreatePayload,
  type ReminderChannel,
  type RoutineAnchor,
  type SchedulePlanV2,
  type DoseAction,
  type ScheduleRuleV2,
} from "./api";

type ScheduleKind =
  | "daily"
  | "weekdays"
  | "calendar_interval"
  | "specific_dates"
  | "elapsed_interval"
  | "prn"
  | "cycle"
  | "alternating"
  | "taper"
  | "relative";

type Phase = {
  id: string;
  ruleId: string;
  label: string;
  days: string;
  prescribedQuantity: string;
  prescribedUnit: string;
  inventoryQuantity: string;
  inventoryUnit: string;
};

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const ALL_DOSE_ACTIONS: DoseAction[] = ["taken", "skipped", "refused", "held", "vomited", "missed", "other"];

function browserTimezone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

function localInputValue(moment = new Date()): string {
  const offset = moment.getTimezoneOffset() * 60_000;
  return new Date(moment.getTime() - offset).toISOString().slice(0, 16);
}

export function zonedDateTimeToIso(value: string, timezone: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value);
  if (!match) throw new Error("Enter a complete local date and time.");
  const expected = match.slice(1).map(Number);
  const target = Date.UTC(
    expected[0],
    expected[1] - 1,
    expected[2],
    expected[3],
    expected[4],
  );
  const formatter = new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  const partsAt = (instant: number): number[] => {
    const parts = Object.fromEntries(
      formatter.formatToParts(new Date(instant)).map((part) => [part.type, part.value]),
    );
    return [parts.year, parts.month, parts.day, parts.hour, parts.minute].map(Number);
  };

  let candidate = target;
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const rendered = partsAt(candidate);
    const renderedAsUtc = Date.UTC(
      rendered[0],
      rendered[1] - 1,
      rendered[2],
      rendered[3],
      rendered[4],
    );
    const next = target - (renderedAsUtc - candidate);
    if (next === candidate) break;
    candidate = next;
  }
  if (partsAt(candidate).some((part, index) => part !== expected[index])) {
    throw new Error(`That local time does not exist in ${timezone} (a DST clock change).`);
  }
  return new Date(candidate).toISOString();
}

function parseCsv(value: string): string[] {
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

function addDays(value: string, days: number): string {
  const result = new Date(`${value}T12:00:00Z`);
  result.setUTCDate(result.getUTCDate() + days);
  return result.toISOString().slice(0, 10);
}

function newPhase(index: number, medication?: Medication): Phase {
  const unit = medication?.canonical_unit ?? "tablet";
  return {
    id: uuid(),
    ruleId: uuid(),
    label: `Phase ${index + 1}`,
    days: index === 0 ? "3" : "4",
    prescribedQuantity: index === 0 ? "2" : "1",
    prescribedUnit: unit,
    inventoryQuantity: index === 0 ? "2" : "1",
    inventoryUnit: unit,
  };
}

export function AddRegimenDialog({
  profiles,
  medications,
  anchors,
  initialProfileId,
  initialMedicationId,
  initialPrescribedQuantity,
  initialPrescribedUnit,
  initialInstructions,
  approvedSchedule,
  lockSourceSelection = false,
  title = "New regimen",
  submitLabel = "Create regimen",
  submitRegimen,
  onClose,
  onDone,
}: {
  profiles: Profile[];
  medications: Medication[];
  anchors: RoutineAnchor[];
  initialProfileId?: string;
  initialMedicationId?: string;
  initialPrescribedQuantity?: string;
  initialPrescribedUnit?: string;
  initialInstructions?: string | null;
  approvedSchedule?: PrescriptionSchedule;
  lockSourceSelection?: boolean;
  title?: string;
  submitLabel?: string;
  submitRegimen?: (payload: RegimenCreatePayload) => Promise<unknown>;
  onClose: () => void;
  onDone: () => void;
}) {
  const initialMedication = medications.find((item) => item.id === initialMedicationId) ?? medications[0];
  const [profileId, setProfileId] = useState(initialProfileId ?? profiles[0]?.id ?? "");
  const [medicationId, setMedicationId] = useState(initialMedicationId ?? initialMedication?.id ?? "");
  const [kind, setKind] = useState<ScheduleKind>(
    approvedSchedule?.kind === "interval" ? "elapsed_interval" :
      approvedSchedule?.kind === "prn" ? "prn" : "daily",
  );
  const [times, setTimes] = useState("08:00, 20:00");
  const [weekdays, setWeekdays] = useState<number[]>([0, 2, 4]);
  const [calendarInterval, setCalendarInterval] = useState("2");
  const [specificDates, setSpecificDates] = useState("");
  const [excludedDates, setExcludedDates] = useState("");
  const [everyHours, setEveryHours] = useState("8");
  const [maxDoses, setMaxDoses] = useState("4");
  const [windowHours, setWindowHours] = useState("24");
  const [minimumGap, setMinimumGap] = useState("4");
  const [cycleOnDays, setCycleOnDays] = useState("21");
  const [cycleOffDays, setCycleOffDays] = useState("7");
  const [routineAnchorId, setRoutineAnchorId] = useState("");
  const [relativeOffset, setRelativeOffset] = useState("-30");
  const [variantId] = useState(uuid);
  const [ruleId] = useState(uuid);
  const [variantLabel, setVariantLabel] = useState("Standard dose");
  const [prescribedQuantity, setPrescribedQuantity] = useState(initialPrescribedQuantity ?? "1");
  const [prescribedUnit, setPrescribedUnit] = useState(
    initialPrescribedUnit ?? initialMedication?.canonical_unit ?? "tablet",
  );
  const [inventoryQuantity, setInventoryQuantity] = useState(
    initialPrescribedUnit === initialMedication?.canonical_unit ? initialPrescribedQuantity ?? "1" :
      initialPrescribedUnit ? "" : "1",
  );
  const [inventoryUnit, setInventoryUnit] = useState(
    initialMedication?.canonical_unit ?? "tablet",
  );
  const [alternateVariantId] = useState(uuid);
  const [alternateRuleId] = useState(uuid);
  const [alternateQuantity, setAlternateQuantity] = useState("2");
  const [alternateInventoryQuantity, setAlternateInventoryQuantity] = useState("2");
  const [phases, setPhases] = useState<Phase[]>([
    newPhase(0, initialMedication),
    newPhase(1, initialMedication),
  ]);
  const [timezone, setTimezone] = useState(browserTimezone());
  const [timezoneBehavior, setTimezoneBehavior] = useState<"home" | "travel_local">("home");
  const [startAt, setStartAt] = useState(localInputValue());
  const [endAt, setEndAt] = useState("");
  const [instructions, setInstructions] = useState(initialInstructions ?? "");
  const [remindersEnabled, setRemindersEnabled] = useState(true);
  const [dueGraceMinutes, setDueGraceMinutes] = useState("60");
  const [reAlertIntervalMinutes, setReAlertIntervalMinutes] = useState("15");
  const [maxReAlerts, setMaxReAlerts] = useState("2");
  const [escalationAfterMinutes, setEscalationAfterMinutes] = useState("90");
  const [reminderChannels, setReminderChannels] = useState<ReminderChannel[]>(["in_app"]);


  const [consumingActions, setConsumingActions] = useState<DoseAction[]>(["taken"]);
  const [allowedActions, setAllowedActions] = useState<DoseAction[]>(ALL_DOSE_ACTIONS);
  const [acknowledgeConcurrent, setAcknowledgeConcurrent] = useState(false);
  const [preview, setPreview] = useState<OccurrencePreview[]>([]);
  const [previewVariantLabels, setPreviewVariantLabels] = useState<Record<string, string>>({});
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [previewReady, setPreviewReady] = useState(false);
  const previewGeneration = useRef(0);
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", closeOnEscape);
    dialogRef.current?.querySelector<HTMLElement>("input, select, button")?.focus();
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [onClose]);

  // The preview only reflects the schedule as of when "Preview" was last
  // clicked. Without this, editing any field that feeds buildSchedule() or
  // the preview request after generating it leaves the stale occurrences on
  // screen while submission saves the newly edited schedule -- a manager
  // could activate a regimen whose current values were never actually shown
  // in the safety preview.
  useEffect(() => {
    previewGeneration.current += 1;
    setPreviewReady(false);
    setPreview([]);
    setPreviewVariantLabels({});
    setPreviewError(null);
  }, [
    consumingActions,
    profileId,
    medicationId,
    kind,
    times,
    weekdays,
    calendarInterval,
    specificDates,
    excludedDates,
    everyHours,
    maxDoses,
    windowHours,
    minimumGap,
    cycleOnDays,
    cycleOffDays,
    routineAnchorId,
    relativeOffset,
    variantLabel,
    prescribedQuantity,
    prescribedUnit,
    inventoryQuantity,
    inventoryUnit,
    alternateQuantity,
    alternateInventoryQuantity,
    phases,
    timezone,
    timezoneBehavior,
    startAt,
    endAt,
  ]);

  const profileAnchors = useMemo(
    () => anchors.filter((anchor) => anchor.profile_id === profileId),
    [anchors, profileId],
  );
  const conflict = error?.includes("already exists") ?? false;
  const startDate = startAt.slice(0, 10);

  function selectedMedication(): Medication | undefined {
    return medications.find((item) => item.id === medicationId);
  }

  function baseVariant() {
    return {
      variant_id: variantId,
      label: variantLabel.trim(),
      prescribed_quantity: prescribedQuantity.trim(),
      prescribed_unit: prescribedUnit.trim(),
      inventory_quantity: inventoryQuantity.trim(),
      inventory_unit: inventoryUnit.trim(),
    };
  }

  function calendarRule(recurrence: ScheduleRuleV2 & { kind: "calendar" }): ScheduleRuleV2 {
    return recurrence;
  }

  function buildSchedule(): SchedulePlanV2 {
    if (approvedSchedule) {
      return {
        version: 2, inventory_consuming_actions: consumingActions, dose_variants: [baseVariant()],
        rules: [approvedRule(approvedSchedule, startDate, ruleId, variantId)],
      };
    }
    const localTimes = parseCsv(times);
    const excluded = parseCsv(excludedDates);
    const common = {
      kind: "calendar" as const,
      rule_id: ruleId,
      dose_variant_id: variantId,
      local_times: localTimes,
      excluded_dates: excluded,
    };

    if (kind === "alternating") {
      return {
        version: 2, inventory_consuming_actions: consumingActions,
        dose_variants: [
          baseVariant(),
          {
            variant_id: alternateVariantId,
            label: "Alternate dose",
            prescribed_quantity: alternateQuantity.trim(),
            prescribed_unit: prescribedUnit.trim(),
            inventory_quantity: alternateInventoryQuantity.trim(),
            inventory_unit: inventoryUnit.trim(),
          },
        ],
        rules: [
          calendarRule({
            ...common,
            recurrence: { kind: "daily", anchor_date: startDate, interval: 2 },
          }),
          calendarRule({
            ...common,
            rule_id: alternateRuleId,
            dose_variant_id: alternateVariantId,
            recurrence: {
              kind: "daily",
              anchor_date: addDays(startDate, 1),
              interval: 2,
            },
          }),
        ],
      };
    }

    if (kind === "taper") {
      let cursor = startDate;
      return {
        version: 2, inventory_consuming_actions: consumingActions,
        dose_variants: phases.map((phase) => ({
          variant_id: phase.id,
          label: phase.label.trim(),
          prescribed_quantity: phase.prescribedQuantity.trim(),
          prescribed_unit: phase.prescribedUnit.trim(),
          inventory_quantity: phase.inventoryQuantity.trim(),
          inventory_unit: phase.inventoryUnit.trim(),
        })),
        rules: phases.map((phase) => {
          const duration = Number(phase.days);
          if (!Number.isInteger(duration) || duration <= 0) {
            throw new Error("Each taper phase must last a positive whole number of days.");
          }
          const activeFrom = cursor;
          const activeUntil = addDays(cursor, duration - 1);
          cursor = addDays(cursor, duration);
          return {
            kind: "calendar" as const,
            rule_id: phase.ruleId,
            dose_variant_id: phase.id,
            local_times: localTimes,
            recurrence: { kind: "daily" as const, anchor_date: activeFrom },
            active_from: activeFrom,
            active_until: activeUntil,
            excluded_dates: excluded,
          };
        }),
      };
    }

    let rule: ScheduleRuleV2;
    if (kind === "elapsed_interval") {
      rule = {
        kind: "elapsed_interval",
        rule_id: ruleId,
        dose_variant_id: variantId,
        anchor_utc: new Date(startAt).toISOString(),
        every_minutes: hoursToMinutes(everyHours),
      };
    } else if (kind === "prn") {
      rule = {
        kind: "prn",
        rule_id: ruleId,
        dose_variant_id: variantId,
        max_doses: Number.parseInt(maxDoses, 10),
        rolling_window_hours: windowHours.trim(),
        minimum_interval_hours: minimumGap.trim() || null,
      };
    } else if (kind === "relative") {
      rule = {
        kind: "relative",
        rule_id: ruleId,
        dose_variant_id: variantId,
        routine_anchor_id: routineAnchorId,
        offset_minutes: Number.parseInt(relativeOffset, 10),
        recurrence: { kind: "daily", anchor_date: startDate },
        excluded_dates: excluded,
      };
    } else {
      const recurrence =
        kind === "weekdays"
          ? { kind: "weekly" as const, anchor_date: startDate, weekdays }
          : kind === "calendar_interval"
            ? {
                kind: "daily" as const,
                anchor_date: startDate,
                interval: Number.parseInt(calendarInterval, 10),
              }
            : kind === "specific_dates"
              ? { kind: "specific_dates" as const, specific_dates: parseCsv(specificDates) }
              : kind === "cycle"
                ? {
                    kind: "cycle" as const,
                    anchor_date: startDate,
                    on_days: Number.parseInt(cycleOnDays, 10),
                    off_days: Number.parseInt(cycleOffDays, 10),
                  }
                : { kind: "daily" as const, anchor_date: startDate };
      rule = calendarRule({ ...common, recurrence });
    }
    return { version: 2, inventory_consuming_actions: consumingActions, dose_variants: [baseVariant()], rules: [rule] };
  }

  function behavior(): "home" | "travel_local" | "elapsed" {
    return kind === "elapsed_interval" ? "elapsed" : timezoneBehavior;
  }

  function startIso(): string {
    return kind === "elapsed_interval"
      ? new Date(startAt).toISOString()
      : zonedDateTimeToIso(startAt, timezone.trim());
  }

  function endIso(): string | null {
    if (!endAt) return null;
    return kind === "elapsed_interval"
      ? new Date(endAt).toISOString()
      : zonedDateTimeToIso(endAt, timezone.trim());
  }

  function previewRequest() {
    const schedule = buildSchedule();
    const windowStart = new Date(startIso());
    const windowEnd = new Date(windowStart);
    windowEnd.setUTCDate(windowEnd.getUTCDate() + 30);
    // A regimen that ends before the fixed 30-day preview horizon must not
    // simulate doses past its own end: submission already clamps to
    // end_at, and the preview a manager reviews before activating should
    // show the same schedule that will actually run.
    const end = endIso();
    const clampedWindowEnd = end !== null && new Date(end) < windowEnd ? new Date(end) : windowEnd;
    return {
      schedule,
      profile_id: profileId,
      home_timezone: timezone.trim(),
      timezone_behavior: behavior(),
      window_start: windowStart.toISOString(),
      window_end: clampedWindowEnd.toISOString(),
    };
  }

  async function showPreview() {
    setPreviewing(true);
    setPreviewError(null);
    setPreviewReady(false);
    setPreview([]);
    const generation = ++previewGeneration.current;
    try {
      const request = previewRequest();
      setPreviewVariantLabels(Object.fromEntries(
        request.schedule.dose_variants.map((variant) => [variant.variant_id, variant.label]),
      ));
      const result = await api.previewSchedule(request);
      // Inputs may have changed while the request was in flight; the
      // invalidation effect above already cleared the preview for that
      // edit, so a stale response must not silently repopulate it with
      // occurrences for a schedule that is no longer the one on screen.
      if (generation !== previewGeneration.current) return;
      setPreview(result);
      setPreviewReady(true);
    } catch (caught) {
      if (generation !== previewGeneration.current) return;
      setPreviewError(caught instanceof Error ? caught.message : "Could not build preview.");
    } finally {
      setPreviewing(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!previewReady || previewing || busy) return;
    setBusy(true);
    setError(null);
    try {
      const payload: RegimenCreatePayload = {
        profile_id: profileId,
        medication_id: medicationId,
        schedule: buildSchedule(),
        home_timezone: timezone.trim(),
        timezone_behavior: behavior(),
        instructions_as_written: instructions.trim() || null,
        reminder_policy: {
          enabled: remindersEnabled,
          due_grace_minutes: Number.parseInt(dueGraceMinutes, 10),
          re_alert_interval_minutes: Number.parseInt(reAlertIntervalMinutes, 10),
          max_re_alerts: Number.parseInt(maxReAlerts, 10),
          escalation_after_minutes: Number.parseInt(escalationAfterMinutes, 10),
          channels: reminderChannels,
        },
        allowed_actions: allowedActions.length === ALL_DOSE_ACTIONS.length
          ? null
          : allowedActions,
        start_at: startIso(),
        end_at: endIso(),
        acknowledge_concurrent: acknowledgeConcurrent,
      };
      await (submitRegimen ? submitRegimen(payload) : api.createRegimen(payload));
      onDone();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not create regimen.");
    } finally {
      setBusy(false);
    }
  }

  function updatePhase(index: number, update: Partial<Phase>) {
    setPhases((current) =>
      current.map((phase, phaseIndex) => phaseIndex === index ? { ...phase, ...update } : phase),
    );
  }

  return (
    <div className="dialog-backdrop" onMouseDown={onClose}>
      <div
        className="dialog schedule-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        ref={dialogRef}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="dialog-heading">
          <div><p className="eyebrow">Schedule Model V2</p><h2>{title}</h2></div>
          <button className="icon-button" type="button" onClick={onClose} aria-label="Close">✕</button>
        </div>
        <form className="dialog-form" onSubmit={(event) => void submit(event)}>
          <div className="field-row two-column">
            <label>Who is it for
              <select value={profileId} disabled={lockSourceSelection} onChange={(event) => { setProfileId(event.target.value); setRoutineAnchorId(""); }} required>
                {profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.display_name}</option>)}
              </select>
            </label>
            <label>Medication
              <select
                value={medicationId}
                disabled={lockSourceSelection}
                onChange={(event) => {
                  setMedicationId(event.target.value);
                  const medication = medications.find((item) => item.id === event.target.value);
                  if (medication) {
                    setInventoryUnit(medication.canonical_unit);
                    setPrescribedUnit(medication.canonical_unit);
                    setPhases((current) => current.map((phase) => ({ ...phase, prescribedUnit: medication.canonical_unit, inventoryUnit: medication.canonical_unit })));
                  }
                }}
                required
              >
                {medications.map((medication) => <option key={medication.id} value={medication.id}>{medication.exact_wording}</option>)}
              </select>
            </label>
          </div>

          <fieldset className="dialog-fieldset">
            <legend>Dose variant</legend>
            <label>Label<input value={variantLabel} onChange={(event) => setVariantLabel(event.target.value)} required /></label>
            <div className="field-row two-column">
              <label>Prescribed amount
                <span className="field-row"><input readOnly={!!approvedSchedule} value={prescribedQuantity} onChange={(event) => setPrescribedQuantity(event.target.value)} inputMode="decimal" required /><input readOnly={!!approvedSchedule} aria-label="Prescribed unit" value={prescribedUnit} onChange={(event) => setPrescribedUnit(event.target.value)} required /></span>
              </label>
              <label>Consumes from inventory
                <span className="field-row"><input value={inventoryQuantity} onChange={(event) => setInventoryQuantity(event.target.value)} inputMode="decimal" required /><input aria-label="Inventory unit" value={inventoryUnit} onChange={(event) => setInventoryUnit(event.target.value)} required /></span>
              </label>
            </div>
            <small className="field-hint">Example: prescribed 10 mg may consume 2 tablets. Inventory units must have a medication conversion.</small>
          </fieldset>

          {approvedSchedule ? (
            <div className="review-source">
              <strong>Approved schedule</strong>
              <span>{scheduleSummary(approvedSchedule)}</span>
              <small>To change these details, review and approve a new prescription version.</small>
            </div>
          ) : <>
          <label htmlFor="schedule-kind">Schedule pattern</label>
          <select id="schedule-kind" value={kind} onChange={(event) => setKind(event.target.value as ScheduleKind)}>
            <option value="daily">Daily</option>
            <option value="weekdays">Specific weekdays</option>
            <option value="calendar_interval">Every N calendar days</option>
            <option value="specific_dates">Specific dates</option>
            <option value="elapsed_interval">Every N elapsed hours</option>
            <option value="prn">As needed, within limits</option>
            <option value="cycle">On/off cycle</option>
            <option value="alternating">Alternating doses</option>
            <option value="taper">Phased / taper</option>
            <option value="relative">Relative to a routine</option>
          </select>

          {!(["elapsed_interval", "prn", "relative"] as ScheduleKind[]).includes(kind) && (
            <label>Local times (comma separated)<input value={times} onChange={(event) => setTimes(event.target.value)} placeholder="08:00, 20:00" required /></label>
          )}
          {kind === "relative" && (
            <fieldset className="dialog-fieldset">
              <legend>Routine-relative time</legend>
              <label>Planned routine
                <select value={routineAnchorId} onChange={(event) => setRoutineAnchorId(event.target.value)} required>
                  <option value="">Select an anchor</option>
                  {profileAnchors.map((anchor) => <option key={anchor.id} value={anchor.id}>{anchor.label} · {anchor.default_local_time.slice(0, 5)}</option>)}
                </select>
              </label>
              {profileAnchors.length === 0 && <small className="field-hint">Create a meal or routine anchor from profile administration first.</small>}
              <label>Offset in minutes (negative = before)<input value={relativeOffset} onChange={(event) => setRelativeOffset(event.target.value)} inputMode="numeric" required /></label>
            </fieldset>
          )}
          {kind === "weekdays" && (
            <fieldset className="dialog-fieldset"><legend>Days</legend><div className="weekday-grid">
              {WEEKDAYS.map((label, day) => <label key={label} className="weekday-toggle"><input type="checkbox" checked={weekdays.includes(day)} onChange={() => setWeekdays((current) => current.includes(day) ? current.filter((item) => item !== day) : [...current, day].sort())} /><span>{label}</span></label>)}
            </div></fieldset>
          )}
          {kind === "calendar_interval" && <label>Every … calendar days<input value={calendarInterval} onChange={(event) => setCalendarInterval(event.target.value)} inputMode="numeric" required /></label>}
          {kind === "specific_dates" && <label>Dates (YYYY-MM-DD, comma separated)<textarea value={specificDates} onChange={(event) => setSpecificDates(event.target.value)} placeholder="2026-08-24, 2026-08-27" required /></label>}
          {kind === "elapsed_interval" && <label>Every … elapsed hours<input value={everyHours} onChange={(event) => setEveryHours(event.target.value)} inputMode="decimal" required /><small className="field-hint">Elapsed intervals are intentionally different from every N calendar days and may shift local clock time at DST.</small></label>}
          {kind === "prn" && <fieldset className="dialog-fieldset"><legend>Limits exactly as prescribed</legend><div className="field-row two-column"><label>Maximum doses<input value={maxDoses} onChange={(event) => setMaxDoses(event.target.value)} inputMode="numeric" required /></label><label>Rolling window (hours)<input value={windowHours} onChange={(event) => setWindowHours(event.target.value)} inputMode="decimal" required /></label></div><label>Minimum gap (hours)<input value={minimumGap} onChange={(event) => setMinimumGap(event.target.value)} inputMode="decimal" /></label></fieldset>}
          {kind === "cycle" && <fieldset className="dialog-fieldset"><legend>Cycle</legend><div className="field-row two-column"><label>Days on<input value={cycleOnDays} onChange={(event) => setCycleOnDays(event.target.value)} inputMode="numeric" required /></label><label>Days off<input value={cycleOffDays} onChange={(event) => setCycleOffDays(event.target.value)} inputMode="numeric" required /></label></div></fieldset>}
          {kind === "alternating" && <fieldset className="dialog-fieldset"><legend>Alternate-day dose</legend><div className="field-row two-column"><label>Prescribed amount<input value={alternateQuantity} onChange={(event) => setAlternateQuantity(event.target.value)} inputMode="decimal" required /></label><label>Inventory amount<input value={alternateInventoryQuantity} onChange={(event) => setAlternateInventoryQuantity(event.target.value)} inputMode="decimal" required /></label></div><small className="field-hint">Uses the prescribed and inventory units from the standard dose above.</small></fieldset>}
          {kind === "taper" && <fieldset className="dialog-fieldset"><legend>Phases</legend>{phases.map((phase, index) => <div className="phase-card" key={phase.id}><div className="field-row two-column"><label>Phase label<input value={phase.label} onChange={(event) => updatePhase(index, { label: event.target.value })} /></label><label>Days<input type="number" min="1" step="1" required value={phase.days} onChange={(event) => updatePhase(index, { days: event.target.value })} inputMode="numeric" /></label></div><div className="field-row two-column"><label>Prescribed amount<span className="field-row"><input value={phase.prescribedQuantity} onChange={(event) => updatePhase(index, { prescribedQuantity: event.target.value })} /><input aria-label={`Phase ${index + 1} prescribed unit`} value={phase.prescribedUnit} onChange={(event) => updatePhase(index, { prescribedUnit: event.target.value })} /></span></label><label>Inventory amount<span className="field-row"><input value={phase.inventoryQuantity} onChange={(event) => updatePhase(index, { inventoryQuantity: event.target.value })} /><input aria-label={`Phase ${index + 1} inventory unit`} value={phase.inventoryUnit} onChange={(event) => updatePhase(index, { inventoryUnit: event.target.value })} /></span></label></div>{phases.length > 1 && <button type="button" onClick={() => setPhases((current) => current.filter((_, phaseIndex) => phaseIndex !== index))}>Remove phase</button>}</div>)}<button type="button" onClick={() => setPhases((current) => [...current, newPhase(current.length, selectedMedication())])}>＋ Add phase</button></fieldset>}

          {!(["elapsed_interval", "prn"] as ScheduleKind[]).includes(kind) && <label>Skip dates (optional, comma separated)<input value={excludedDates} onChange={(event) => setExcludedDates(event.target.value)} placeholder="2026-12-25" /></label>}
          </>}
          <div className="field-row two-column"><label>Effective from<input type="datetime-local" value={startAt} onChange={(event) => setStartAt(event.target.value)} required /></label><label>Effective until (optional)<input type="datetime-local" value={endAt} onChange={(event) => setEndAt(event.target.value)} /></label></div>
          {kind !== "elapsed_interval" && <div className="field-row two-column"><label>Home timezone<input value={timezone} onChange={(event) => setTimezone(event.target.value)} required /></label><label>Timezone policy<select value={timezoneBehavior} onChange={(event) => setTimezoneBehavior(event.target.value as "home" | "travel_local")}><option value="home">Keep home clock</option><option value="travel_local">Follow verified travel context</option></select></label></div>}
          <fieldset className="dialog-fieldset">
            <legend>Outcomes allowed by this prescription</legend>
            <p>Taken is always allowed. Leave every outcome selected when the prescription does not restrict how a dose may be recorded.</p>
            {ALL_DOSE_ACTIONS.map((action) =>
              <label key={action}><input type="checkbox" checked={allowedActions.includes(action)} disabled={action === "taken"}
                onChange={(event) => setAllowedActions((current) => event.target.checked ? [...current, action] : current.filter((item) => item !== action))} />{action}</label>,
            )}
          </fieldset>
          <fieldset className="dialog-fieldset">
            <legend>Outcomes that consume the recorded inventory amount</legend>
            <p>Enter the stock handling specified for this prescription. Corrections reverse stock only when the new outcome no longer consumes it.</p>
            {ALL_DOSE_ACTIONS.map((action) =>
              <label key={action}><input type="checkbox" checked={consumingActions.includes(action)} disabled={action === "taken"}
                onChange={(event) => setConsumingActions((current) => event.target.checked ? [...current, action] : current.filter((item) => item !== action))} />{action}</label>,
            )}
          </fieldset>
          <label>Instructions exactly as written<textarea readOnly={!!approvedSchedule && initialInstructions != null} value={instructions} onChange={(event) => setInstructions(event.target.value)} maxLength={1000} /></label>

          <fieldset className="dialog-fieldset">
            <legend>Reminder and caregiver escalation</legend>
            <label className="checkbox-row"><input type="checkbox" checked={remindersEnabled} onChange={(event) => setRemindersEnabled(event.target.checked)} /><span>Enable reminders for this regimen</span></label>
            <div className="field-row two-column">
              <label>Due grace (minutes)<input type="number" value={dueGraceMinutes} onChange={(event) => setDueGraceMinutes(event.target.value)} inputMode="numeric" min="1" max="1440" required /></label>
              <label>Re-alert every (minutes)<input type="number" value={reAlertIntervalMinutes} onChange={(event) => setReAlertIntervalMinutes(event.target.value)} inputMode="numeric" min="1" max="1440" required /></label>
              <label>Maximum re-alerts<input type="number" value={maxReAlerts} onChange={(event) => setMaxReAlerts(event.target.value)} inputMode="numeric" min="0" max="20" required /></label>
              <label>Escalate after (minutes)<input type="number" value={escalationAfterMinutes} onChange={(event) => setEscalationAfterMinutes(event.target.value)} inputMode="numeric" min="1" max="10080" required /></label>
            </div>
            <span className="field-hint">Escalation is administrative. It never changes the prescribed schedule or dose.</span>
            <div className="weekday-grid" aria-label="Escalation channels">
              <label className="weekday-toggle"><input type="checkbox" checked disabled /><span>In-app</span></label>
              {([
                ["push", "Push"],
                ["smtp", "Email"],
                ["webhook", "Webhook"],
              ] as [ReminderChannel, string][]).map(([channel, label]) => (
                <label key={channel} className="weekday-toggle"><input type="checkbox" checked={reminderChannels.includes(channel)} onChange={() => setReminderChannels((current) => current.includes(channel) ? current.filter((item) => item !== channel) : [...current, channel])} /><span>{label}</span></label>
              ))}
            </div>
          </fieldset>

          <div className="schedule-preview"><div className="panel-heading"><div><strong>30-day simulator</strong><small>Check the dates, local times, variants, DST and travel policy before activation.</small></div><button type="button" onClick={() => void showPreview()} disabled={previewing}>{previewing ? "Building…" : "Preview"}</button></div>{previewError && <p className="form-error" role="alert">{previewError}</p>}{preview.length > 0 && <ol>{preview.slice(0, 16).map((item) => <li key={item.occurrence_id}><time>{item.nominal_local?.replace("T", " ") ?? new Date(item.scheduled_at).toISOString()}</time><span>{item.dose_variant_id ? previewVariantLabels[item.dose_variant_id] : "Dose"} · {item.timezone ?? "elapsed UTC"}</span></li>)}</ol>}{preview.length > 16 && <small>And {preview.length - 16} more occurrences in this window.</small>}</div>

          {error && <p className="form-error" role="alert">{error}</p>}
          {conflict && <label className="checkbox-row"><input type="checkbox" checked={acknowledgeConcurrent} onChange={(event) => setAcknowledgeConcurrent(event.target.checked)} /><span>Run this alongside the existing regimen. To replace it, stop the existing regimen explicitly.</span></label>}
          <p className="field-hint" role="status">
            {!previewReady ? "Preview the current schedule before saving." :
              preview.length ? "Review the preview above before saving." :
                kind === "prn" ? "As-needed regimens have no timed doses. Check the limits above." :
                  "There are no scheduled doses in this preview window. Check the dates before saving."}
          </p>
          <div className="dialog-actions"><button type="button" onClick={onClose}>Cancel</button><button className="primary-button" type="submit" disabled={busy || previewing || !previewReady}>{busy ? "Saving…" : submitLabel}</button></div>
        </form>
      </div>
    </div>
  );
}
