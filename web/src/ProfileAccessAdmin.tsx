import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type Profile, type ProfileAccess } from "./api";
import { AddProfileDialog } from "./forms";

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

  async function toggleGrant(row: ProfileAccess, profileId: string) {
    const key = `${row.account_id}:${profileId}`;
    setBusyKey(key);
    try {
      if (row.granted_profile_ids.includes(profileId)) {
        await api.revokeProfileGrant(row.account_id, profileId);
      } else {
        await api.grantProfile(row.account_id, profileId);
      }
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
            profile, or explicitly delegate profiles to caregivers and guests.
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
                  const key = `${row.account_id}:${profile.id}`;
                  return (
                    <label className="grant-option" key={profile.id}>
                      <input
                        type="checkbox"
                        checked={granted}
                        disabled={busyKey === key}
                        onChange={() => void toggleGrant(row, profile.id)}
                      />
                      {profile.display_name}
                    </label>
                  );
                })}
                {profiles.length === 0 && <small>Add a profile before delegating access.</small>}
              </div>
            )}
          </article>
        ))}
      </div>
    </section>
  );
}
