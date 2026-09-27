/**
 * Household administration: who has an account, this account's password and
 * devices, and the audit trail.
 *
 * Everything here existed only as API endpoints until now, which meant a
 * household could not actually add a second person through the interface.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  api,
  type AuditEvent,
  type AuthSessionSummary,
  type Member,
  type Role,
} from "./api";
import { Dialog } from "./forms";
import type { Profile } from "./api";
import {
  AccessAssignments,
  ProfilesPanel,
  RoutineAndTravelPanel,
} from "./ProfileAccessAdmin";

const MINIMUM_PASSWORD_LENGTH = 12;

const ROLE_DESCRIPTIONS: Record<Role, string> = {
  manager: "Can change medicines, schedules, and who belongs to the household.",
  member: "Can record doses and manage stock.",
  caregiver: "Can record doses. Cannot change medicines or schedules.",
  // Guest reads go through the same endpoints as every other role — the
  // schedule, medications, and stock are all visible, only nothing can be
  // changed. Describing less than that would understate what this grants.
  guest: "Can see the schedule, medications, and stock levels. Cannot record doses or change anything.",
};

type Tab = "members" | "security" | "activity";

function formatWhen(iso: string | null): string {
  if (!iso) return "Never";
  return new Date(iso).toLocaleString();
}

export function Household({
  role,
  accountId,
  profiles,
  onProfilesChanged,
  onSignedOut,
}: {
  role: string;
  accountId: string;
  profiles: Profile[];
  onProfilesChanged: () => void;
  onSignedOut: () => void;
}) {
  const [tab, setTab] = useState<Tab>(role === "manager" ? "members" : "security");
  const [accessRevision, setAccessRevision] = useState(0);
  const isManager = role === "manager";

  return (
    <section className="content household-admin">
      <nav className="tab-row" aria-label="Household administration">
        {isManager && (
          <button
            type="button"
            className={tab === "members" ? "active" : ""}
            onClick={() => setTab("members")}
          >
            Profiles & access
          </button>
        )}
        <button
          type="button"
          className={tab === "security" ? "active" : ""}
          onClick={() => setTab("security")}
        >
          Your account
        </button>
        {isManager && (
          <button
            type="button"
            className={tab === "activity" ? "active" : ""}
            onClick={() => setTab("activity")}
          >
            Activity
          </button>
        )}
      </nav>

      {tab === "members" && isManager && (
        <>
          <ProfilesPanel profiles={profiles} onChanged={onProfilesChanged} />
          <RoutineAndTravelPanel profiles={profiles} onChanged={onProfilesChanged} />
          <Members
            currentAccountId={accountId}
            onAccountsChanged={() => setAccessRevision((value) => value + 1)}
          />
          <AccessAssignments profiles={profiles} refreshKey={accessRevision} />
        </>
      )}
      {tab === "security" && <YourAccount onSignedOut={onSignedOut} />}
      {tab === "activity" && isManager && <Activity />}
    </section>
  );
}

function Members({
  currentAccountId,
  onAccountsChanged,
}: {
  currentAccountId: string;
  onAccountsChanged: () => void;
}) {
  const [members, setMembers] = useState<Member[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [inviting, setInviting] = useState(false);
  const [resetting, setResetting] = useState<Member | null>(null);

  const load = useCallback(async () => {
    try {
      setMembers(await api.members());
      setError(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function toggle(member: Member) {
    try {
      await api.setMemberEnabled(member.account_id, member.disabled_at !== null);
      setNotice(null);
      await load();
    } catch (caught) {
      // The server refuses to disable the last manager; show its reason.
      setNotice(caught instanceof ApiError ? caught.message : "Could not update that person.");
    }
  }

  return (
    <>
      <div className="panel-heading standalone">
        <div>
          <p className="eyebrow">Authentication</p>
          <h2>Sign-in accounts</h2>
          <p className="section-copy">Accounts control who can sign in; they are not medication profiles.</p>
        </div>
        <button className="primary-button" type="button" onClick={() => setInviting(true)}>
          ＋ Create sign-in account
        </button>
      </div>

      {error && <p className="form-error" role="alert">{error}</p>}
      {notice && (
        <div className="notice" role="status">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} aria-label="Dismiss">✕</button>
        </div>
      )}

      <div className="panel">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Person</th>
                <th>Role</th>
                <th>Access</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {members.map((member) => (
                <tr key={member.account_id}>
                  <td>
                    <strong>{member.display_name}</strong>
                    <small>
                      {member.login_name}
                      {member.account_id === currentAccountId ? " (you)" : ""}
                    </small>
                  </td>
                  <td>{member.role}</td>
                  <td>
                    {member.expires_at
                      ? `Until ${new Date(member.expires_at).toLocaleDateString()}`
                      : "No end date"}
                  </td>
                  <td>
                    {member.disabled_at ? (
                      <span className="status-pill critical">Disabled</span>
                    ) : member.expires_at && new Date(member.expires_at) <= new Date() ? (
                      <span className="status-pill critical">Access expired</span>
                    ) : member.password_reset_required ? (
                      <span className="status-pill low">Must set password</span>
                    ) : (
                      <span className="status-pill healthy">Active</span>
                    )}
                  </td>
                  <td>
                    <span className="row-actions">
                      {member.account_id !== currentAccountId && (
                        <>
                          <button type="button" onClick={() => setResetting(member)}>
                            Reset password
                          </button>
                          <button type="button" onClick={() => void toggle(member)}>
                            {member.disabled_at ? "Enable" : "Disable"}
                          </button>
                        </>
                      )}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {members.length === 0 && <p className="empty-state">Nobody has been added yet.</p>}
        </div>
      </div>

      {inviting && (
        <InviteDialog
          onClose={() => setInviting(false)}
          onDone={(password) => {
            setInviting(false);
            setNotice(
              `Account created. Give them this starting password in person: ${password}. ` +
                "They will be asked to choose their own before they can do anything else.",
            );
            void load();
            onAccountsChanged();
          }}
        />
      )}

      {resetting && (
        <ResetDialog
          member={resetting}
          onClose={() => setResetting(null)}
          onDone={(password) => {
            setResetting(null);
            setNotice(
              `Password reset. Give them this temporary password in person: ${password}. ` +
                "They will be asked to choose their own before they can do anything else.",
            );
            void load();
          }}
        />
      )}
    </>
  );
}

/** The end of the chosen day in the browser's own timezone.
 *
 * `new Date("2026-08-20")` parses a date-only string as midnight *UTC*, not
 * local midnight, so a manager west of UTC who picks a date sees access end
 * (and the table display) roll back to the previous day. Building the Date
 * from its components instead uses local time, which is what "access ends on
 * this date" means to whoever is setting it.
 */
function endOfLocalDay(dateOnly: string): string {
  const [year, month, day] = dateOnly.split("-").map(Number);
  return new Date(year, month - 1, day, 23, 59, 59, 999).toISOString();
}

/** A readable starting secret the manager reads out, not a memorable one. */
function suggestPassword(): string {
  const bytes = new Uint8Array(9);
  crypto.getRandomValues(bytes);
  const raw = btoa(String.fromCharCode(...bytes)).replace(/[+/=]/g, "");
  return `dose-${raw.slice(0, 6)}-${raw.slice(6, 12)}`;
}

function InviteDialog({
  onClose,
  onDone,
}: {
  onClose: () => void;
  onDone: (password: string) => void;
}) {
  const [displayName, setDisplayName] = useState("");
  const [loginName, setLoginName] = useState("");
  const [role, setRole] = useState<Role>("member");
  const [password, setPassword] = useState(suggestPassword);
  const [expires, setExpires] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.createMember({
        login_name: loginName.trim(),
        display_name: displayName.trim(),
        role,
        initial_password: password,
        expires_at: expires ? endOfLocalDay(expires) : null,
      });
      onDone(password);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog title="Create a sign-in account" onClose={onClose}>
      <form className="dialog-form" onSubmit={submit}>
        <label htmlFor="member-name">Their name</label>
        <input
          id="member-name"
          value={displayName}
          onChange={(event) => setDisplayName(event.target.value)}
          required
        />

        <label htmlFor="member-login">Login name</label>
        <input
          id="member-login"
          value={loginName}
          onChange={(event) => setLoginName(event.target.value)}
          pattern="[A-Za-z0-9._\-]+"
          minLength={3}
          required
        />

        <label htmlFor="member-role">Role</label>
        <select
          id="member-role"
          value={role}
          onChange={(event) => setRole(event.target.value as Role)}
        >
          <option value="manager">Manager</option>
          <option value="member">Member</option>
          <option value="caregiver">Caregiver</option>
          <option value="guest">Guest</option>
        </select>
        <small className="field-hint">{ROLE_DESCRIPTIONS[role]}</small>

        <label htmlFor="member-expires">Access ends (optional)</label>
        <input
          id="member-expires"
          type="date"
          value={expires}
          onChange={(event) => setExpires(event.target.value)}
        />
        <small className="field-hint">
          Useful for a visiting carer. Access stops on its own, with nothing to remember.
        </small>

        <label htmlFor="member-password">Starting password</label>
        <input
          id="member-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          minLength={MINIMUM_PASSWORD_LENGTH}
          required
        />
        <small className="field-hint">
          Hand this over in person. It lets them sign in and nothing else until they choose their
          own password.
        </small>

        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary-button" type="submit" disabled={busy}>
            {busy ? "Creating…" : "Create account"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function ResetDialog({
  member,
  onClose,
  onDone,
}: {
  member: Member;
  onClose: () => void;
  onDone: (password: string) => void;
}) {
  const [password, setPassword] = useState(suggestPassword);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.resetMemberPassword(member.account_id, password);
      onDone(password);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog title={`Reset the password for ${member.display_name}`} onClose={onClose}>
      <form className="dialog-form" onSubmit={submit}>
        <p className="welcome-lead">
          This signs {member.display_name} out everywhere. The new password lets them sign in and
          nothing else until they choose their own.
        </p>

        <label htmlFor="reset-password">Temporary password</label>
        <input
          id="reset-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          minLength={MINIMUM_PASSWORD_LENGTH}
          required
        />

        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary-button" type="submit" disabled={busy}>
            {busy ? "Resetting…" : "Reset password"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function YourAccount({ onSignedOut }: { onSignedOut: () => void }) {
  const [sessions, setSessions] = useState<AuthSessionSummary[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setSessions(await api.sessions());
      setError(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function revoke(id: string) {
    await api.revokeSession(id);
    await load();
  }

  async function revokeOthers() {
    const result = await api.revokeOtherSessions();
    setNotice(
      result.revoked === 0
        ? "There were no other signed-in devices."
        : `Signed out ${result.revoked} other device${result.revoked === 1 ? "" : "s"}.`,
    );
    await load();
  }

  return (
    <>
      <div className="panel-heading standalone">
        <div>
          <p className="eyebrow">Your account</p>
          <h2>Password and devices</h2>
        </div>
      </div>

      {error && <p className="form-error" role="alert">{error}</p>}
      {notice && (
        <div className="notice" role="status">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} aria-label="Dismiss">✕</button>
        </div>
      )}

      <section className="panel padded">
        <h3>Change your password</h3>
        <ChangePasswordForm
          onChanged={() => {
            setNotice("Password changed. Every other device has been signed out.");
            void load();
          }}
        />
      </section>

      <section className="panel">
        <div className="panel-heading">
          <div>
            <p className="eyebrow">Signed in</p>
            <h3>Devices</h3>
          </div>
          {sessions.length > 1 && (
            <button type="button" onClick={() => void revokeOthers()}>
              Sign out everywhere else
            </button>
          )}
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Device</th>
                <th>Signed in</th>
                <th>Last used</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {sessions.map((item) => (
                <tr key={item.id}>
                  <td>
                    <strong>{item.client_label ?? "Unknown device"}</strong>
                    {item.current && <small>This device</small>}
                  </td>
                  <td>{formatWhen(item.created_at)}</td>
                  <td>{formatWhen(item.last_used_at)}</td>
                  <td>
                    {!item.current && (
                      <button type="button" onClick={() => void revoke(item.id)}>
                        Sign out
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="disclaimer">
          If you no longer have a device, sign it out here. Changing your password signs out
          everything except the device you change it on.
        </p>
      </section>

      <section className="panel padded">
        <button type="button" onClick={onSignedOut}>Sign out of this device</button>
      </section>
    </>
  );
}

export function ChangePasswordForm({
  onChanged,
  requireReplacement = false,
}: {
  onChanged: () => void;
  requireReplacement?: boolean;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const mismatch = confirmation.length > 0 && confirmation !== next;
  const tooShort = next.length > 0 && next.length < MINIMUM_PASSWORD_LENGTH;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (mismatch || tooShort) return;
    setBusy(true);
    setError(null);
    try {
      await api.changePassword(current, next);
      setCurrent("");
      setNext("");
      setConfirmation("");
      onChanged();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="dialog-form" onSubmit={submit}>
      <label htmlFor="current-password">
        {requireReplacement ? "The password you were given" : "Current password"}
      </label>
      <input
        id="current-password"
        type="password"
        value={current}
        onChange={(event) => setCurrent(event.target.value)}
        autoComplete="current-password"
        required
      />

      <label htmlFor="new-password">New password</label>
      <input
        id="new-password"
        type="password"
        value={next}
        onChange={(event) => setNext(event.target.value)}
        autoComplete="new-password"
        minLength={MINIMUM_PASSWORD_LENGTH}
        required
      />
      <small className="field-hint">At least {MINIMUM_PASSWORD_LENGTH} characters.</small>

      <label htmlFor="confirm-password">Confirm new password</label>
      <input
        id="confirm-password"
        type="password"
        value={confirmation}
        onChange={(event) => setConfirmation(event.target.value)}
        autoComplete="new-password"
        required
      />

      {mismatch && <p className="form-error" role="alert">The two passwords do not match.</p>}
      {error && <p className="form-error" role="alert">{error}</p>}

      <div className="dialog-actions">
        <button className="primary-button" type="submit" disabled={busy || mismatch || tooShort}>
          {busy ? "Saving…" : "Change password"}
        </button>
      </div>
    </form>
  );
}

function Activity() {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [securityOnly, setSecurityOnly] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const loaded = await api.audit(securityOnly);
        if (!cancelled) {
          setEvents(loaded);
          setError(null);
        }
      } catch (caught) {
        if (!cancelled) {
          setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [securityOnly]);

  return (
    <>
      <div className="panel-heading standalone">
        <div>
          <p className="eyebrow">Household</p>
          <h2>Activity</h2>
        </div>
        <label className="checkbox-row inline">
          <input
            type="checkbox"
            checked={securityOnly}
            onChange={(event) => setSecurityOnly(event.target.checked)}
          />
          <span>Security events only</span>
        </label>
      </div>

      {error && <p className="form-error" role="alert">{error}</p>}

      <div className="panel">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>When</th>
                <th>What happened</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {events.map((event) => (
                <tr key={event.id}>
                  <td>{formatWhen(event.occurred_at)}</td>
                  <td>
                    <strong>{event.event_type}</strong>
                    {event.target_type && <small>{event.target_type}</small>}
                  </td>
                  <td>
                    {Object.keys(event.details).length > 0
                      ? Object.entries(event.details)
                          .map(([key, value]) => `${key}: ${String(value)}`)
                          .join(", ")
                      : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {events.length === 0 && <p className="empty-state">Nothing recorded yet.</p>}
        </div>
        <p className="disclaimer">
          The activity log records who changed what. It is kept on your own server and is never
          sent anywhere.
        </p>
      </div>
    </>
  );
}
