import type { DoseAction, ScheduledDose } from "./api";
import { doseStatusLabel, isResolved } from "./domain";

export const DOSE_ACTIONS: DoseAction[] = ["taken", "skipped", "refused", "held", "vomited", "missed", "other"];

export function permittedDoseActions(dose: ScheduledDose): DoseAction[] {
  return DOSE_ACTIONS.filter((action) => dose.allowed_actions == null || dose.allowed_actions.includes(action));
}

export function DoseActions({ dose, onResolve }: {
  dose: ScheduledDose;
  onResolve: (action: DoseAction) => void;
}) {
  const resolved = isResolved(dose.status);
  const alternatives = permittedDoseActions(dose).filter((action) =>
    resolved ? action !== dose.recorded_action && action !== dose.status : action !== "taken",
  );
  return <span className="row-actions">
    {resolved ? <span className="row-state">{doseStatusLabel(dose.status)}</span> :
      permittedDoseActions(dose).includes("taken") &&
      <button className="primary-button small" type="button" onClick={() => onResolve("taken")}>Taken</button>}
    {alternatives.length > 0 && <select
      aria-label={`${resolved ? "Correct outcome" : "Other outcome"} for ${dose.medication_wording}`}
      defaultValue=""
      onChange={(event) => {
        const action = event.target.value as DoseAction;
        if (alternatives.includes(action)) onResolve(action);
        event.target.value = "";
      }}
    >
      <option value="">{resolved ? "Correct outcome…" : "Other outcome…"}</option>
      {alternatives.map((action) => <option key={action} value={action}>{doseStatusLabel(action)}</option>)}
    </select>}
  </span>;
}
