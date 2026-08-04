/**
 * First-run setup and login.
 *
 * Which one is shown depends on `/api/v1/setup/status`: an unconfigured server
 * offers the wizard, a configured one offers the login form. The server refuses
 * a second setup, so a household cannot be claimed twice.
 */

import { useState, type FormEvent } from "react";
import { ApiError, api, storeToken, type Session } from "./api";

const MINIMUM_PASSWORD_LENGTH = 12;

function guessTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function Welcome({
  configured,
  onAuthenticated,
}: {
  configured: boolean;
  onAuthenticated: (session: Session) => void;
}) {
  return (
    <div className="welcome">
      <div className="welcome-panel">
        <div className="brand welcome-brand">
          <div className="brand-mark" aria-hidden="true">
            <span />
            <span />
          </div>
          <div>
            <strong>DoseHearth</strong>
            <small>Household server</small>
          </div>
        </div>

        {configured ? (
          <LoginForm onAuthenticated={onAuthenticated} />
        ) : (
          <SetupForm onAuthenticated={onAuthenticated} />
        )}

        <p className="welcome-footnote">
          DoseHearth keeps records and reminders. It does not give medical advice, check
          interactions, or change a dosage.
        </p>
      </div>
    </div>
  );
}

function LoginForm({ onAuthenticated }: { onAuthenticated: (session: Session) => void }) {
  const [loginName, setLoginName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const session = await api.login(loginName, password);
      storeToken(session.access_token);
      onAuthenticated(session);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="welcome-form">
      <h1>Sign in</h1>
      <p className="welcome-lead">Use the account your household manager created.</p>

      <label htmlFor="login-name">Login name</label>
      <input
        id="login-name"
        value={loginName}
        onChange={(event) => setLoginName(event.target.value)}
        autoComplete="username"
        required
      />

      <label htmlFor="password">Password</label>
      <input
        id="password"
        type="password"
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        autoComplete="current-password"
        required
      />

      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}

      <button className="primary-button" type="submit" disabled={busy}>
        {busy ? "Signing in…" : "Sign in"}
      </button>
    </form>
  );
}

function SetupForm({ onAuthenticated }: { onAuthenticated: (session: Session) => void }) {
  const [householdName, setHouseholdName] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [loginName, setLoginName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const mismatch = confirmation.length > 0 && confirmation !== password;
  const tooShort = password.length > 0 && password.length < MINIMUM_PASSWORD_LENGTH;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (mismatch || tooShort) return;
    setBusy(true);
    setError(null);
    try {
      const session = await api.runSetup({
        household_name: householdName,
        default_timezone: guessTimezone(),
        manager_login_name: loginName,
        manager_display_name: displayName,
        manager_password: password,
      });
      storeToken(session.access_token);
      onAuthenticated(session);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="welcome-form">
      <h1>Set up your household</h1>
      <p className="welcome-lead">
        This server has no household yet. The account you create here is the first manager.
      </p>

      <label htmlFor="household">Household name</label>
      <input
        id="household"
        value={householdName}
        onChange={(event) => setHouseholdName(event.target.value)}
        required
      />

      <label htmlFor="display-name">Your name</label>
      <input
        id="display-name"
        value={displayName}
        onChange={(event) => setDisplayName(event.target.value)}
        required
      />

      <label htmlFor="setup-login">Login name</label>
      <input
        id="setup-login"
        value={loginName}
        onChange={(event) => setLoginName(event.target.value)}
        autoComplete="username"
        minLength={3}
        required
      />

      <label htmlFor="setup-password">Password</label>
      <input
        id="setup-password"
        type="password"
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        autoComplete="new-password"
        minLength={MINIMUM_PASSWORD_LENGTH}
        required
      />
      <small className="field-hint">At least {MINIMUM_PASSWORD_LENGTH} characters.</small>

      <label htmlFor="setup-confirm">Confirm password</label>
      <input
        id="setup-confirm"
        type="password"
        value={confirmation}
        onChange={(event) => setConfirmation(event.target.value)}
        autoComplete="new-password"
        required
      />

      {mismatch && (
        <p className="form-error" role="alert">
          The two passwords do not match.
        </p>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}

      <button className="primary-button" type="submit" disabled={busy || mismatch || tooShort}>
        {busy ? "Creating…" : "Create household"}
      </button>
    </form>
  );
}
