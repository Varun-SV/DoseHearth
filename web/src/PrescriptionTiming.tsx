import { useState, type FormEvent } from "react";
import { DAYS, reviewedSchedule, scheduleSummary, type PrescriptionSchedule } from "./prescription";

export function PrescriptionTiming({ value, disabled, onReview }: {
  value: unknown;
  disabled: boolean;
  onReview: (rule: PrescriptionSchedule) => void;
}) {
  const saved = reviewedSchedule(value);
  const fixed = saved?.kind === "fixed" ? saved : null;
  const interval = saved?.kind === "interval" ? saved : null;
  const prn = saved?.kind === "prn" ? saved : null;
  const [pattern, setPattern] = useState<string>(
    fixed ? (fixed.weekdays && fixed.weekdays.length < 7 ? "weekly" : "daily") : saved?.kind ?? "",
  );
  const [error, setError] = useState("");
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const read = (key: string) => String(data.get(key) ?? "").trim();
    setError("");
    if (pattern === "daily" || pattern === "weekly") {
      const times = read("times").split(",").map(time => time.trim());
      const days = data.getAll("days").map(Number);
      if (times.some(time => !/^([01]\d|2[0-3]):[0-5]\d$/.test(time)) || new Set(times).size !== times.length) {
        setError("Use distinct 24-hour times in HH:MM format.");
        return;
      }
      if (pattern === "weekly" && !days.length) {
        setError("Select the prescribed days.");
        return;
      }
      onReview({
        kind: "fixed", local_times: times, ...(pattern === "weekly" ? { weekdays: days } : {}),
        ambiguous_time_policy: read("repeated") === "later" ? "later" : "earlier",
      });
    } else if (pattern === "prn") {
      onReview({ kind: "prn", max_doses: Number(read("max")), rolling_window_hours: read("window"),
        minimum_interval_hours: read("gap") || null });
    } else if (pattern === "interval") {
      onReview({ kind: "interval", anchor_utc: read("anchor") + ":00Z", every_hours: read("hours") });
    }
  }
  return <form className="dialog-form" onSubmit={submit}>
    <strong>{saved ? scheduleSummary(saved) : "Written timing · " + String(value ?? "")}</strong>
    <small>Check the source before choosing a pattern. Leave uncertain timing unconfirmed.</small>
    <label>Reviewed schedule
      <select required value={pattern} onChange={event => { setPattern(event.target.value); setError(""); }}>
        <option value="">Choose a pattern</option>
        <option value="daily">Daily</option>
        <option value="weekly">Specific weekdays</option>
        <option value="interval">Elapsed interval</option>
        <option value="prn">As needed</option>
      </select>
    </label>
    {(pattern === "daily" || pattern === "weekly") && <>
      <label>Local times (HH:MM, comma separated)
        <input name="times" defaultValue={fixed?.local_times.join(", ")} required />
      </label>
      {pattern === "weekly" && <fieldset className="dialog-fieldset">
        <legend>Days of the week</legend>
        <div className="weekday-grid">{DAYS.map((name, i) => (
          <label key={i} className="weekday-toggle">
            <input type="checkbox" name="days" value={i} defaultChecked={fixed?.weekdays?.includes(i)} />{name}
          </label>
        ))}</div>
      </fieldset>}
      <label>If the clock repeats
        <select name="repeated" defaultValue={fixed?.ambiguous_time_policy ?? "earlier"}>
          <option value="earlier">Use the earlier time</option><option value="later">Use the later time</option>
        </select>
      </label>
    </>}
    {pattern === "interval" && <>
      <label>First occurrence (UTC)<input name="anchor" type="datetime-local" required
        defaultValue={interval && Number.isFinite(Date.parse(interval.anchor_utc)) ?
          new Date(interval.anchor_utc).toISOString().slice(0, 16) : ""} /></label>
      <label>Interval in hours<input name="hours" type="number" step="any" min="0" max="720" required defaultValue={interval?.every_hours} /></label>
    </>}
    {pattern === "prn" && <>
      <label>Maximum doses<input name="max" type="number" min="1" max="100" required defaultValue={prn?.max_doses} /></label>
      <label>Rolling window (hours)<input name="window" type="number" step="any" min="0" max="720" required defaultValue={prn?.rolling_window_hours} /></label>
      <label>Minimum gap (hours, optional)<input name="gap" type="number" step="any" min="0" defaultValue={prn?.minimum_interval_hours ?? ""} /></label>
    </>}
    {error && <p className="form-error" role="alert">{error}</p>}
    <button type="submit" className="primary-button" disabled={disabled || !pattern}>Save reviewed schedule</button>
  </form>;
}
