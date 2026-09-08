import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  api,
  type Profile,
  type ProfileAccess,
  type ProfileGrant,
  type RoutineAnchor,
  type TravelContext,
  type TravelImpact,
} from "./api";
import { AddProfileDialog, Dialog } from "./forms";
import { zonedDateTimeToIso } from "./RegimenForm";

/// "Now" as a YYYY-MM-DDTHH:MM wall clock in `timezone`, which is what the
/// travel-context prompts ask for and what zonedDateTimeToIso reads back.
export function nowInTimezone(timezone: string, instant: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).formatToParts(instant);
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}T${part("hour")}:${part("minute")}`;
}

function profileTypeLabel(profile: Profile): string {
  return profile.profile_type.replace("_", " ");
}

export function ProfilesPanel({
  profiles,
  onChanged,
}: {
  profiles: Profile[];
  onChanged: () => void;
}) {
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function archive(profile: Profile) {
    if (!window.confirm(`Archive ${profile.display_name}? Their recorded history is retained.`)) return;
    try {
      await api.archiveProfile(profile.id);
      setError(null);
      onChanged();
    } catch (caught) {
      if (
        caught instanceof ApiError &&
        caught.status === 409 &&
        window.confirm(
          `${profile.display_name} has active regimens. Stop every active regimen and archive the profile?`,
        )
      ) {
        try {
          await api.archiveProfile(profile.id, true);
          setError(null);
          onChanged();
          return;
        } catch (retryError) {
          setError(
            retryError instanceof ApiError
              ? retryError.message
              : "Could not archive that profile.",
          );
          return;
        }
      }
      setError(caught instanceof ApiError ? caught.message : "Could not archive that profile.");
    }
  }

  return (
    <section className="panel padded admin-subsection">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">Medication subjects</p>
          <h2>People and pets</h2>
          <p className="section-copy">
            A profile is who DoseHearth manages medicines for. A profile does not need a login.
          </p>
        </div>
        <button className="primary-button" type="button" onClick={() => setAdding(true)}>
          ＋ Add person or pet
        </button>
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="table-wrap">
        <table>
          <thead><tr><th>Profile</th><th>Type</th><th>Timezone</th><th /></tr></thead>
          <tbody>
            {profiles.map((profile) => (
              <tr key={profile.id}>
                <td><strong>{profile.display_name}</strong></td>
                <td>{profileTypeLabel(profile)}</td>
                <td>{profile.timezone ?? "Household default"}</td>
                <td className="row-actions">
                  <button type="button" onClick={() => void archive(profile)}>Archive</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {profiles.length === 0 && (
          <p className="empty-state">No medication profiles yet. Add the first person or pet.</p>
        )}
      </div>
      {adding && (
        <AddProfileDialog
          onClose={() => setAdding(false)}
          onDone={() => {
            setAdding(false);
            onChanged();
          }}
        />
      )}
    </section>
  );
}

export function RoutineAndTravelPanel({
  profiles,
  onChanged,
}: {
  profiles: Profile[];
  onChanged: () => void;
}) {
  const [anchors, setAnchors] = useState<RoutineAnchor[]>([]);
  const [contexts, setContexts] = useState<TravelContext[]>([]);
  const [addingAnchor, setAddingAnchor] = useState(false);
  const [overriding, setOverriding] = useState<RoutineAnchor | null>(null);
  const [addingTravel, setAddingTravel] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [nextAnchors, nextContexts] = await Promise.all([
        api.routineAnchors(),
        api.travelContexts(),
      ]);
      setAnchors(nextAnchors);
      setContexts(nextContexts);
      setError(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not load schedule context.");
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  const profileName = (id: string) =>
    profiles.find((profile) => profile.id === id)?.display_name ?? "Unknown profile";

  async function endTravelContext(context: TravelContext) {
    // Both halves of this prompt belong to the travel context's own zone,
    // not the browser's. Offering the default in browser-local time asks
    // the manager to end a trip at a wall clock they are not living on, and
    // `new Date(input)` reads their bare answer back as browser-local too:
    // entering noon for a London context from Asia/Kolkata stored 06:30 UTC
    // instead of noon, moving the boundary and every occurrence around it.
    // Context creation already converts through zonedDateTimeToIso; do the
    // same here in both directions.
    const localDefault = nowInTimezone(context.timezone);
    const input = window.prompt(
      `End this travel context at what local date and time in ${context.timezone}? (YYYY-MM-DDTHH:MM)`,
      localDefault,
    );
    if (input === null) return;
    let effectiveUntil: string;
    try {
      effectiveUntil = zonedDateTimeToIso(input.trim(), context.timezone);
    } catch {
      setError("Enter a valid date and time to end this travel context.");
      return;
    }
    if (!window.confirm(`End the ${context.timezone} travel context now?`)) return;
    try {
      await api.endTravelContext(context.id, { effective_until: effectiveUntil });
      setError(null);
      await load();
      onChanged();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not end that travel context.");
    }
  }

  async function archiveAnchor(anchor: RoutineAnchor) {
    if (!window.confirm(`Archive the "${anchor.label}" routine? It will no longer be selectable for new regimens.`)) {
      return;
    }
    try {
      await api.archiveRoutineAnchor(anchor.id);
      setError(null);
      await load();
      onChanged();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not archive that routine.");
    }
  }

  return (
    <section className="panel padded admin-subsection">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">Schedule context</p>
          <h2>Routines and travel</h2>
          <p className="section-copy">
            Meal-relative schedules use planned routine times and dated overrides. Travel
            timezones are explicit, profile-scoped, and effective only for the recorded interval.
          </p>
        </div>
        <span className="panel-actions">
          <button type="button" onClick={() => setAddingAnchor(true)}>＋ Routine</button>
          <button type="button" onClick={() => setAddingTravel(true)}>＋ Travel context</button>
        </span>
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="context-grid">
        <div>
          <h3>Routine anchors</h3>
          {anchors.length === 0 ? <p className="empty-state">No planned routines yet.</p> : anchors.map((anchor) => (
            <article className="context-card" key={anchor.id}>
              <div><strong>{anchor.label}</strong><small>{profileName(anchor.profile_id)} · {anchor.default_local_time.slice(0, 5)}</small></div>
              <span className="row-actions">
                <button type="button" onClick={() => setOverriding(anchor)}>Date override</button>
                <button type="button" onClick={() => void archiveAnchor(anchor)}>Archive</button>
              </span>
            </article>
          ))}
        </div>
        <div>
          <h3>Travel history</h3>
          {contexts.length === 0 ? <p className="empty-state">No travel contexts recorded.</p> : contexts.map((context) => (
            <article className="context-card" key={context.id}>
              <div><strong>{context.timezone}</strong><small>{profileName(context.profile_id)} · {new Date(context.effective_from).toLocaleString()} → {context.effective_until ? new Date(context.effective_until).toLocaleString() : "until ended"}</small></div>
              {context.effective_until === null && (
                <button type="button" onClick={() => void endTravelContext(context)}>End trip</button>
              )}
            </article>
          ))}
        </div>
      </div>
      {addingAnchor && <RoutineAnchorDialog profiles={profiles} onClose={() => setAddingAnchor(false)} onDone={() => { setAddingAnchor(false); void load(); onChanged(); }} />}
      {overriding && <RoutineOverrideDialog anchor={overriding} onClose={() => setOverriding(null)} onDone={() => { setOverriding(null); void load(); onChanged(); }} />}
      {addingTravel && <TravelContextDialog profiles={profiles} onClose={() => setAddingTravel(false)} onDone={() => { setAddingTravel(false); void load(); onChanged(); }} />}
    </section>
  );
}

function RoutineAnchorDialog({
  profiles,
  onClose,
  onDone,
}: {
  profiles: Profile[];
  onClose: () => void;
  onDone: () => void;
}) {
  const [profileId, setProfileId] = useState(profiles[0]?.id ?? "");
  const [label, setLabel] = useState("Breakfast");
  const [localTime, setLocalTime] = useState("08:00");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await api.createRoutineAnchor({
        profile_id: profileId,
        label: label.trim(),
        default_local_time: localTime,
      });
      onDone();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not save routine.");
    } finally {
      setBusy(false);
    }
  }
  return <Dialog title="Add a routine anchor" onClose={onClose}><form className="dialog-form" onSubmit={(event) => void submit(event)}><label>Profile<select value={profileId} onChange={(event) => setProfileId(event.target.value)}>{profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.display_name}</option>)}</select></label><label>Label<input value={label} onChange={(event) => setLabel(event.target.value)} required /></label><label>Usual local time<input type="time" value={localTime} onChange={(event) => setLocalTime(event.target.value)} required /></label>{error && <p className="form-error">{error}</p>}<div className="dialog-actions"><button type="button" onClick={onClose}>Cancel</button><button className="primary-button" disabled={busy}>{busy ? "Saving…" : "Add routine"}</button></div></form></Dialog>;
}

function RoutineOverrideDialog({
  anchor,
  onClose,
  onDone,
}: {
  anchor: RoutineAnchor;
  onClose: () => void;
  onDone: () => void;
}) {
  const [localDate, setLocalDate] = useState("");
  const [localTime, setLocalTime] = useState(anchor.default_local_time.slice(0, 5));
  const [skip, setSkip] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await api.setRoutineAnchorOverride(anchor.id, {
        local_date: localDate,
        local_time: skip ? null : localTime,
        note: note.trim() || null,
      });
      onDone();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not save override.");
    } finally {
      setBusy(false);
    }
  }
  return <Dialog title={`Date override · ${anchor.label}`} onClose={onClose}><form className="dialog-form" onSubmit={(event) => void submit(event)}><label>Date<input type="date" value={localDate} onChange={(event) => setLocalDate(event.target.value)} required /></label><label className="checkbox-row"><input type="checkbox" checked={skip} onChange={(event) => setSkip(event.target.checked)} /><span>Skip this routine anchor on that date</span></label>{!skip && <label>Planned local time<input type="time" value={localTime} onChange={(event) => setLocalTime(event.target.value)} required /></label>}<label>Note<textarea value={note} onChange={(event) => setNote(event.target.value)} /></label>{error && <p className="form-error">{error}</p>}<div className="dialog-actions"><button type="button" onClick={onClose}>Cancel</button><button className="primary-button" disabled={busy}>{busy ? "Saving…" : "Save override"}</button></div></form></Dialog>;
}

function TravelContextDialog({
  profiles,
  onClose,
  onDone,
}: {
  profiles: Profile[];
  onClose: () => void;
  onDone: () => void;
}) {
  const [profileId, setProfileId] = useState(profiles[0]?.id ?? "");
  const [timezone, setTimezone] = useState(Intl.DateTimeFormat().resolvedOptions().timeZone);
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [effectiveUntil, setEffectiveUntil] = useState("");
  const [note, setNote] = useState("");
  const [impacts, setImpacts] = useState<TravelImpact[]>([]);
  const [reviewed, setReviewed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  function payload() {
    const zone = timezone.trim();
    return {
      profile_id: profileId,
      timezone: zone,
      // The datetime-local inputs are the destination timezone the manager
      // is entering, not the browser's own -- interpreting them in the
      // browser's local timezone would silently shift trip boundaries
      // whenever the two differ (e.g. setting up a London trip from a
      // browser running in Asia/Kolkata).
      effective_from: zonedDateTimeToIso(effectiveFrom, zone),
      effective_until: effectiveUntil ? zonedDateTimeToIso(effectiveUntil, zone) : null,
      note: note.trim() || null,
    };
  }
  async function preview() {
    setBusy(true);
    setError(null);
    // isStale stays "never stale" until a request is actually built below;
    // a synchronous failure to build it (e.g. an incomplete date/time, or a
    // local time that does not exist at a DST jump in the chosen timezone)
    // has nothing in flight to be stale against, so the error it raises
    // must always reach setError.
    let isStale = () => false;
    try {
      const request = payload();
      const requestSignature = JSON.stringify(request);
      isStale = () => JSON.stringify(payload()) !== requestSignature;
      const result = await api.previewTravelContext(request);
      // Inputs may have changed while the request was in flight; the field
      // handlers already set reviewed=false for that edit, so a stale
      // response must not overwrite that back to true for a payload it
      // never actually previewed.
      if (isStale()) return;
      setImpacts(result);
      setReviewed(true);
    } catch (caught) {
      if (isStale()) return;
      setError(caught instanceof Error ? caught.message : "Could not preview travel impact.");
      setReviewed(false);
    } finally {
      setBusy(false);
    }
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await api.createTravelContext(payload());
      onDone();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not save travel context.");
    } finally {
      setBusy(false);
    }
  }
  return <Dialog title="Record travel context" onClose={onClose}><form className="dialog-form" onSubmit={(event) => void submit(event)}><label>Profile<select value={profileId} onChange={(event) => { setProfileId(event.target.value); setReviewed(false); }}>{profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.display_name}</option>)}</select></label><label>IANA timezone<input value={timezone} onChange={(event) => { setTimezone(event.target.value); setReviewed(false); }} placeholder="Europe/London" required /></label><div className="field-row two-column"><label>Effective from<input type="datetime-local" value={effectiveFrom} onChange={(event) => { setEffectiveFrom(event.target.value); setReviewed(false); }} required /></label><label>Effective until<input type="datetime-local" value={effectiveUntil} onChange={(event) => { setEffectiveUntil(event.target.value); setReviewed(false); }} /></label></div><label>Note<textarea value={note} onChange={(event) => setNote(event.target.value)} placeholder="Trip or location confirmation" /></label><small className="field-hint">DoseHearth never infers travel from a device clock. Review the affected reminder instants before saving.</small><div className="schedule-preview"><button type="button" onClick={() => void preview()} disabled={busy || !effectiveFrom}>{busy ? "Building preview…" : "Review affected reminders"}</button>{reviewed && impacts.length === 0 && <p>No active travel-local reminders change in the next 30 days.</p>}{impacts.length > 0 && <ol>{impacts.slice(0, 12).map((impact) => <li key={impact.occurrence_id}><span>{impact.medication_wording}</span><small>{impact.before_scheduled_at ? new Date(impact.before_scheduled_at).toLocaleString() : "not scheduled"} → {impact.after_scheduled_at ? new Date(impact.after_scheduled_at).toLocaleString() : "not scheduled"}</small></li>)}</ol>}</div>{error && <p className="form-error">{error}</p>}<div className="dialog-actions"><button type="button" onClick={onClose}>Cancel</button><button className="primary-button" disabled={busy || !reviewed}>{busy ? "Saving…" : "Record context"}</button></div></form></Dialog>;
}

export function AccessAssignments({
  profiles,
  refreshKey,
}: {
  profiles: Profile[];
  refreshKey: number;
}) {
  const [rows, setRows] = useState<ProfileAccess[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [editing, setEditing] = useState<{
    row: ProfileAccess;
    profile: Profile;
    grant: ProfileGrant | null;
  } | null>(null);

  const load = useCallback(async () => {
    try {
      setRows(await api.profileAccess());
      setError(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not load profile access.");
    }
  }, []);

  useEffect(() => { void load(); }, [load, refreshKey]);

  async function setSelf(accountId: string, profileId: string) {
    setBusyKey(accountId);
    try {
      if (profileId) await api.setProfileLink(accountId, profileId);
      else await api.clearProfileLink(accountId);
      await load();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not update profile access.");
    } finally {
      setBusyKey(null);
    }
  }

  async function revokeGrant(row: ProfileAccess, profileId: string) {
    const key = `${row.account_id}:${profileId}`;
    setBusyKey(key);
    try {
      await api.revokeProfileGrant(row.account_id, profileId);
      await load();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not update delegated access.");
    } finally {
      setBusyKey(null);
    }
  }

  return (
    <section className="panel padded admin-subsection">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">Authorization</p>
          <h2>Who can see which profiles</h2>
          <p className="section-copy">
            Sign-in accounts and medication profiles are separate. Link a member to their own
            profile, or explicitly delegate profiles, actions, record categories, and an expiry
            to caregivers and guests.
          </p>
        </div>
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="access-assignment-list">
        {rows.map((row) => (
          <article className="access-assignment" key={row.account_id}>
            <div>
              <strong>{row.display_name}</strong>
              <small>{row.login_name} · {row.role}</small>
            </div>
            {row.role === "manager" || row.role === "member" ? (
              <label>
                {row.role === "manager" ? "Own profile (optional)" : "Their profile"}
                <select
                  value={row.self_profile_id ?? ""}
                  disabled={busyKey === row.account_id}
                  onChange={(event) => void setSelf(row.account_id, event.target.value)}
                >
                  <option value="">Not linked</option>
                  {profiles.map((profile) => (
                    <option key={profile.id} value={profile.id}>{profile.display_name}</option>
                  ))}
                </select>
                {row.role === "manager" && (
                  <small>Managers retain household-wide access whether or not this is linked.</small>
                )}
              </label>
            ) : (
              <div className="grant-grid" aria-label={`Delegated profiles for ${row.display_name}`}>
                {profiles.map((profile) => {
                  const granted = row.granted_profile_ids.includes(profile.id);
                  const grant = row.grants.find(
                    (item) => item.profile_id === profile.id && item.revoked_at === null,
                  ) ?? null;
                  const key = `${row.account_id}:${profile.id}`;
                  return (
                    <div className="grant-option" key={profile.id}>
                      <span>
                        <strong>{profile.display_name}</strong>
                        <small>
                          {granted && grant
                            ? `${grant.actions.length} actions · ${grant.record_categories.length} categories${grant.expires_at ? ` · until ${new Date(grant.expires_at).toLocaleString()}` : " · no expiry"}`
                            : "No current access"}
                        </small>
                      </span>
                      <span className="row-actions">
                        <button
                          type="button"
                          disabled={busyKey === key}
                          onClick={() => setEditing({ row, profile, grant })}
                        >
                          {granted ? "Edit" : "Grant"}
                        </button>
                        {granted && (
                          <button
                            type="button"
                            disabled={busyKey === key}
                            onClick={() => void revokeGrant(row, profile.id)}
                          >
                            Revoke
                          </button>
                        )}
                      </span>
                    </div>
                  );
                })}
                {profiles.length === 0 && <small>Add a profile before delegating access.</small>}
              </div>
            )}
          </article>
        ))}
      </div>
      {editing && (
        <GrantEditor
          account={editing.row}
          profile={editing.profile}
          grant={editing.grant}
          onClose={() => setEditing(null)}
          onDone={() => {
            setEditing(null);
            void load();
          }}
        />
      )}
    </section>
  );
}

const GRANT_ACTIONS = [
  ["view_schedule", "View medication schedule"],
  ["log_dose", "Record dose outcomes"],
  ["view_inventory", "View inventory"],
  ["manage_inventory", "Manage inventory"],
  ["view_documents", "View documents"],
  ["upload_documents", "Upload documents"],
  ["view_records", "View record exports"],
  ["view_attention", "View caregiver attention inbox"],
  ["acknowledge_attention", "Acknowledge caregiver attention alerts"],
] as const;

const GRANT_CATEGORIES = [
  ["medications", "Medications"],
  ["doses", "Dose history"],
  ["inventory", "Inventory"],
  ["documents", "Documents"],
  ["records", "Record exports"],
  ["emergency", "Emergency card"],
] as const;

function GrantEditor({
  account,
  profile,
  grant,
  onClose,
  onDone,
}: {
  account: ProfileAccess;
  profile: Profile;
  grant: ProfileGrant | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const defaultActions = account.role === "caregiver"
    ? [
        "view_schedule",
        "log_dose",
        "view_inventory",
        "view_documents",
        "view_attention",
        "acknowledge_attention",
      ]
    : ["view_schedule", "view_inventory", "view_documents"];
  const [actions, setActions] = useState<string[]>(grant?.actions ?? defaultActions);
  const [categories, setCategories] = useState<string[]>(
    grant?.record_categories ?? ["medications", "doses", "inventory", "documents"],
  );
  const [validFrom, setValidFrom] = useState(
    grant ? localDateTimeValue(grant.valid_from) : "",
  );
  const [expiresAt, setExpiresAt] = useState(
    grant?.expires_at ? localDateTimeValue(grant.expires_at) : "",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function toggle(value: string, values: string[], update: (next: string[]) => void) {
    update(values.includes(value) ? values.filter((item) => item !== value) : [...values, value]);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (actions.length === 0 || categories.length === 0) {
      setError("Choose at least one action and one record category.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.grantProfile(account.account_id, {
        profile_id: profile.id,
        actions,
        record_categories: categories,
        valid_from: validFrom ? new Date(validFrom).toISOString() : null,
        expires_at: expiresAt ? new Date(expiresAt).toISOString() : null,
      });
      onDone();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not save delegated access.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog title={`Access to ${profile.display_name}`} onClose={onClose}>
      <form className="dialog-form" onSubmit={(event) => void submit(event)}>
        <p className="section-copy">
          Grant only the actions and record categories {account.display_name} needs. The server
          enforces both parts for every request.
        </p>
        <fieldset>
          <legend>Permitted actions</legend>
          <div className="grant-grid">
            {GRANT_ACTIONS.map(([value, label]) => (
              <label className="grant-option" key={value}>
                <input
                  type="checkbox"
                  checked={actions.includes(value)}
                  onChange={() => toggle(value, actions, setActions)}
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset>
          <legend>Record categories</legend>
          <div className="grant-grid">
            {GRANT_CATEGORIES.map(([value, label]) => (
              <label className="grant-option" key={value}>
                <input
                  type="checkbox"
                  checked={categories.includes(value)}
                  onChange={() => toggle(value, categories, setCategories)}
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>
        <div className="field-row two-column">
          <label>
            Valid from
            <input
              type="datetime-local"
              value={validFrom}
              onChange={(event) => setValidFrom(event.target.value)}
            />
          </label>
          <label>
            Expires
            <input
              type="datetime-local"
              value={expiresAt}
              onChange={(event) => setExpiresAt(event.target.value)}
            />
          </label>
        </div>
        <small className="field-hint">Leave expiry blank only for intentionally ongoing access.</small>
        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary-button" disabled={busy}>
            {busy ? "Saving…" : "Save access"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function localDateTimeValue(value: string): string {
  const date = new Date(value);
  const offsetMilliseconds = date.getTimezoneOffset() * 60_000;
  return new Date(date.getTime() - offsetMilliseconds).toISOString().slice(0, 16);
}
