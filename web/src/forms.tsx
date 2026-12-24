/**
 * Dialogs for the records a household has to enter before a schedule exists:
 * people, medicines, stock, and regimens.
 */

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, api, type Medication, type Profile, type StockLot } from "./api";

function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function Dialog({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    document.addEventListener("keydown", onKey);
    ref.current?.querySelector<HTMLElement>("input, select, button")?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="dialog-backdrop" onMouseDown={onClose}>
      <div
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        ref={ref}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="dialog-heading">
          <h2>{title}</h2>
          <button className="icon-button" type="button" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

function useSubmit(onDone: () => void) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onDone();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return { error, busy, run };
}

export function AddProfileDialog({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [displayName, setDisplayName] = useState("");
  const [profileType, setProfileType] = useState("adult");
  const { error, busy, run } = useSubmit(onDone);

  function submit(event: FormEvent) {
    event.preventDefault();
    void run(() =>
      api.createProfile({
        display_name: displayName,
        profile_type: profileType,
        timezone: browserTimezone(),
      }),
    );
  }

  return (
    <Dialog title="Add a profile" onClose={onClose}>
      <form className="dialog-form" onSubmit={submit}>
        <label htmlFor="profile-name">Name</label>
        <input
          id="profile-name"
          value={displayName}
          onChange={(event) => setDisplayName(event.target.value)}
          required
        />

        <label htmlFor="profile-type">Type</label>
        <select
          id="profile-type"
          value={profileType}
          onChange={(event) => setProfileType(event.target.value)}
        >
          <option value="adult">Adult</option>
          <option value="child">Child</option>
          <option value="dependent_adult">Dependent adult</option>
          <option value="pet">Pet</option>
        </select>

        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary-button" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Add profile"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

export function AddMedicationDialog({
  onClose,
  onDone,
  approvedWording,
}: {
  onClose: () => void;
  onDone: () => void;
  approvedWording?: string;
}) {
  const [wording, setWording] = useState(approvedWording ?? "");
  const [unit, setUnit] = useState(approvedWording ? "" : "tablet");
  const [packUnit, setPackUnit] = useState("");
  const [packSize, setPackSize] = useState("");
  const { error, busy, run } = useSubmit(onDone);

  function submit(event: FormEvent) {
    event.preventDefault();
    const conversions =
      packUnit.trim() && packSize.trim()
        ? [{ from_unit: packUnit.trim(), to_unit: unit.trim(), multiplier: packSize.trim() }]
        : [];
    void run(() =>
      api.createMedication({
        exact_wording: wording,
        canonical_unit: unit.trim(),
        unit_conversions: conversions,
      }),
    );
  }

  return (
    <Dialog title="Add a medication" onClose={onClose}>
      <form className="dialog-form" onSubmit={submit}>
        <label htmlFor="med-wording">Exactly as written on the box or prescription</label>
        <input
          id="med-wording"
          readOnly={approvedWording != null}
          value={wording}
          onChange={(event) => setWording(event.target.value)}
          placeholder="Metformin 500mg tablet"
          required
        />
        <small className="field-hint">
          {approvedWording ? "This approved medication is missing from the catalogue. Enter its stock unit to continue to preview." :
            "DoseHearth stores this wording verbatim and never rewrites it."}
        </small>

        <label htmlFor="med-unit">Inventory unit</label>
        <input
          id="med-unit"
          value={unit}
          onChange={(event) => setUnit(event.target.value)}
          placeholder="tablet"
          required
        />

        <fieldset className="dialog-fieldset">
          <legend>Packaging (optional)</legend>
          <div className="field-row">
            <span>1</span>
            <input
              aria-label="Package unit"
              value={packUnit}
              onChange={(event) => setPackUnit(event.target.value)}
              placeholder="strip"
            />
            <span>=</span>
            <input
              aria-label="Units per package"
              value={packSize}
              onChange={(event) => setPackSize(event.target.value)}
              placeholder="10"
              inputMode="decimal"
            />
            <span>{unit || "unit"}</span>
          </div>
          <small className="field-hint">
            Lets you hold stock in packs while dosing in single units.
          </small>
        </fieldset>

        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary-button" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Add medication"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

export function AddStockDialog({
  medications,
  onClose,
  onDone,
}: {
  medications: Medication[];
  onClose: () => void;
  onDone: () => void;
}) {
  const [medicationId, setMedicationId] = useState(medications[0]?.id ?? "");
  const [quantity, setQuantity] = useState("");
  const [unit, setUnit] = useState(medications[0]?.canonical_unit ?? "");
  const [batchNumber, setBatchNumber] = useState("");
  const [expiresOn, setExpiresOn] = useState("");
  const [acquiredOn, setAcquiredOn] = useState("");
  const [location, setLocation] = useState("");
  const [note, setNote] = useState("");
  const { error, busy, run } = useSubmit(onDone);

  function submit(event: FormEvent) {
    event.preventDefault();
    void run(() =>
      api.createLot({
        medication_id: medicationId,
        quantity: quantity.trim(),
        canonical_unit: unit.trim(),
        batch_number: batchNumber.trim() || null,
        expires_on: expiresOn || null,
        acquired_on: acquiredOn || null,
        location: location.trim() || null,
        note: note.trim() || null,
      }),
    );
  }

  return (
    <Dialog title="Add stock" onClose={onClose}>
      <form className="dialog-form" onSubmit={submit}>
        <label htmlFor="stock-medication">Medication</label>
        <select
          id="stock-medication"
          value={medicationId}
          onChange={(event) => {
            setMedicationId(event.target.value);
            const found = medications.find((item) => item.id === event.target.value);
            if (found) setUnit(found.canonical_unit);
          }}
          required
        >
          {medications.map((medication) => (
            <option key={medication.id} value={medication.id}>
              {medication.exact_wording}
            </option>
          ))}
        </select>

        <label htmlFor="stock-quantity">Quantity</label>
        <div className="field-row">
          <input
            id="stock-quantity"
            value={quantity}
            onChange={(event) => setQuantity(event.target.value)}
            inputMode="decimal"
            required
          />
          <input
            aria-label="Unit"
            value={unit}
            onChange={(event) => setUnit(event.target.value)}
            required
          />
        </div>
        <small className="field-hint">
          Use the packaging unit if you entered one, for example 3 strips.
        </small>

        <div className="field-row two-column">
          <label>
            Batch / lot number
            <input value={batchNumber} onChange={(event) => setBatchNumber(event.target.value)} />
          </label>
          <label>
            Location
            <input
              value={location}
              onChange={(event) => setLocation(event.target.value)}
              placeholder="Kitchen cabinet"
            />
          </label>
        </div>
        <div className="field-row two-column">
          <label>
            Acquired on
            <input
              type="date"
              value={acquiredOn}
              onChange={(event) => setAcquiredOn(event.target.value)}
            />
          </label>
          <label>
            Expires on
            <input
              type="date"
              value={expiresOn}
              onChange={(event) => setExpiresOn(event.target.value)}
            />
          </label>
        </div>

        <label htmlFor="stock-note">Note (optional)</label>
        <textarea
          id="stock-note"
          value={note}
          onChange={(event) => setNote(event.target.value)}
          maxLength={500}
          placeholder="Where this stock came from or anything useful for reconciliation"
        />

        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary-button" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Add stock"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}


export function AdjustStockDialog({
  lot,
  medication,
  onClose,
  onDone,
}: {
  lot: StockLot;
  medication: Medication;
  onClose: () => void;
  onDone: () => void;
}) {
  const [kind, setKind] = useState<"purchase" | "discard" | "expire" | "correction" | "adjust">(
    "correction",
  );
  const [quantity, setQuantity] = useState("");
  const [note, setNote] = useState("");
  const { error, busy, run } = useSubmit(onDone);

  function submit(event: FormEvent) {
    event.preventDefault();
    const parsed = Number.parseFloat(quantity);
    if (!Number.isFinite(parsed) || parsed === 0) return;
    const delta = kind === "discard" || kind === "expire" ? -Math.abs(parsed) : kind === "purchase" ? Math.abs(parsed) : parsed;
    void run(() =>
      api.adjustLot(lot.id, {
        quantity_delta: String(delta),
        transaction_type: kind,
        note: note.trim() || null,
      }),
    );
  }

  return (
    <Dialog title={`Adjust stock · ${medication.exact_wording}`} onClose={onClose}>
      <form className="dialog-form" onSubmit={submit}>
        <p className="welcome-lead">
          Recorded now: <strong>{lot.quantity} {lot.canonical_unit}</strong>. Every change is kept
          in the inventory history; the previous count is never silently overwritten.
        </p>

        <label htmlFor="adjust-reason">Reason</label>
        <select id="adjust-reason" value={kind} onChange={(event) => setKind(event.target.value as typeof kind)}>
          <option value="purchase">Received more stock</option>
          <option value="discard">Discarded / damaged</option>
          <option value="expire">Expired</option>
          <option value="correction">Count correction</option>
          <option value="adjust">Other adjustment</option>
        </select>

        <label htmlFor="adjust-quantity">
          {kind === "correction" || kind === "adjust" ? "Change (+ to add, − to remove)" : "Quantity"}
        </label>
        <div className="field-row">
          <input
            id="adjust-quantity"
            value={quantity}
            onChange={(event) => setQuantity(event.target.value)}
            inputMode="decimal"
            required
          />
          <span>{lot.canonical_unit}</span>
        </div>
        <small className="field-hint">
          {kind === "discard" || kind === "expire"
            ? "Enter a positive amount; DoseHearth records it as stock removed."
            : kind === "purchase"
              ? "Enter the amount received; DoseHearth records it as stock added."
              : "Use a signed change, for example +2 or -1.5."}
        </small>

        <label htmlFor="adjust-note">Note (optional)</label>
        <textarea
          id="adjust-note"
          value={note}
          onChange={(event) => setNote(event.target.value)}
          maxLength={500}
          placeholder="Why the count changed"
        />

        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary-button" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Record adjustment"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

export function AddRegimenDialog({
  profiles,
  medications,
  onClose,
  onDone,
}: {
  profiles: Profile[];
  medications: Medication[];
  onClose: () => void;
  onDone: () => void;
}) {
  const [profileId, setProfileId] = useState(profiles[0]?.id ?? "");
  const [medicationId, setMedicationId] = useState(medications[0]?.id ?? "");
  const [kind, setKind] = useState<"fixed" | "interval" | "prn">("fixed");
  const [times, setTimes] = useState("08:00, 20:00");
  const [everyHours, setEveryHours] = useState("8");
  const [maxDoses, setMaxDoses] = useState("4");
  const [windowHours, setWindowHours] = useState("24");
  const [minimumGap, setMinimumGap] = useState("4");
  const [doseQuantity, setDoseQuantity] = useState("1");
  const [doseUnit, setDoseUnit] = useState(medications[0]?.canonical_unit ?? "tablet");
  const [acknowledgeConcurrent, setAcknowledgeConcurrent] = useState(false);
  const { error, busy, run } = useSubmit(onDone);

  // The server refuses a second active regimen for the same profile and
  // medication unless the caller says what it means; surface that as a choice
  // rather than a dead end.
  const conflict = error?.includes("already exists") ?? false;

  function buildRule() {
    if (kind === "fixed") {
      return {
        kind: "fixed" as const,
        local_times: times
          .split(",")
          .map((value) => value.trim())
          .filter(Boolean),
      };
    }
    if (kind === "interval") {
      return {
        kind: "interval" as const,
        anchor_utc: new Date().toISOString(),
        every_hours: everyHours.trim(),
      };
    }
    return {
      kind: "prn" as const,
      max_doses: Number.parseInt(maxDoses, 10),
      rolling_window_hours: windowHours.trim(),
      minimum_interval_hours: minimumGap.trim() || null,
    };
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void run(() =>
      api.createRegimen({
        profile_id: profileId,
        medication_id: medicationId,
        schedule_rule: buildRule(),
        dose_quantity: doseQuantity.trim(),
        dose_unit: doseUnit.trim(),
        home_timezone: browserTimezone(),
        timezone_behavior: kind === "interval" ? "elapsed" : "home",
        start_at: new Date().toISOString(),
        acknowledge_concurrent: acknowledgeConcurrent,
      }),
    );
  }

  return (
    <Dialog title="New regimen" onClose={onClose}>
      <form className="dialog-form" onSubmit={submit}>
        <label htmlFor="regimen-profile">Who is it for</label>
        <select
          id="regimen-profile"
          value={profileId}
          onChange={(event) => setProfileId(event.target.value)}
          required
        >
          {profiles.map((profile) => (
            <option key={profile.id} value={profile.id}>
              {profile.display_name}
            </option>
          ))}
        </select>

        <label htmlFor="regimen-medication">Medication</label>
        <select
          id="regimen-medication"
          value={medicationId}
          onChange={(event) => {
            setMedicationId(event.target.value);
            const found = medications.find((item) => item.id === event.target.value);
            if (found) setDoseUnit(found.canonical_unit);
          }}
          required
        >
          {medications.map((medication) => (
            <option key={medication.id} value={medication.id}>
              {medication.exact_wording}
            </option>
          ))}
        </select>

        <label htmlFor="regimen-dose">Dose each time</label>
        <div className="field-row">
          <input
            id="regimen-dose"
            value={doseQuantity}
            onChange={(event) => setDoseQuantity(event.target.value)}
            inputMode="decimal"
            required
          />
          <input
            aria-label="Dose unit"
            value={doseUnit}
            onChange={(event) => setDoseUnit(event.target.value)}
            required
          />
        </div>

        <label htmlFor="regimen-kind">Schedule</label>
        <select
          id="regimen-kind"
          value={kind}
          onChange={(event) => setKind(event.target.value as typeof kind)}
        >
          <option value="fixed">At fixed times</option>
          <option value="interval">Every N hours</option>
          <option value="prn">As needed, within limits</option>
        </select>

        {kind === "fixed" && (
          <>
            <label htmlFor="regimen-times">Times (24-hour, comma separated)</label>
            <input
              id="regimen-times"
              value={times}
              onChange={(event) => setTimes(event.target.value)}
              placeholder="08:00, 20:00"
              required
            />
          </>
        )}

        {kind === "interval" && (
          <>
            <label htmlFor="regimen-every">Every … hours</label>
            <input
              id="regimen-every"
              value={everyHours}
              onChange={(event) => setEveryHours(event.target.value)}
              inputMode="decimal"
              required
            />
          </>
        )}

        {kind === "prn" && (
          <fieldset className="dialog-fieldset">
            <legend>Limits as prescribed</legend>
            <label htmlFor="regimen-max">Maximum doses</label>
            <input
              id="regimen-max"
              value={maxDoses}
              onChange={(event) => setMaxDoses(event.target.value)}
              inputMode="numeric"
              required
            />
            <label htmlFor="regimen-window">Within … hours</label>
            <input
              id="regimen-window"
              value={windowHours}
              onChange={(event) => setWindowHours(event.target.value)}
              inputMode="decimal"
              required
            />
            <label htmlFor="regimen-gap">Minimum gap between doses (hours)</label>
            <input
              id="regimen-gap"
              value={minimumGap}
              onChange={(event) => setMinimumGap(event.target.value)}
              inputMode="decimal"
            />
            <small className="field-hint">
              These are the limits someone wrote down. DoseHearth enforces them as a record; it
              does not judge whether they are right.
            </small>
          </fieldset>
        )}

        {error && <p className="form-error" role="alert">{error}</p>}

        {conflict && (
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={acknowledgeConcurrent}
              onChange={(event) => setAcknowledgeConcurrent(event.target.checked)}
            />
            <span>
              Run this alongside the existing regimen. To replace it instead, stop the old one
              first.
            </span>
          </label>
        )}

        <div className="dialog-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary-button" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Create regimen"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}
