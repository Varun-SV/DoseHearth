/**
 * First-run setup and login.
 *
 * Which one is shown depends on `/api/v1/setup/status`: an unconfigured server
 * offers the wizard, a configured one offers the login form. The server refuses
 * a second setup, so a household cannot be claimed twice.
 *
 * Both sit in front of an optional 3D backdrop (WelcomeBackdrop). The scene is
 * decoration only: it loads lazily after the forms have painted, follows the
 * setup step the person is on, and is dropped in favour of the flat gradient if
 * WebGL is unavailable or anything about it fails.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type HTMLInputTypeAttribute,
} from "react";
import { ApiError, api, storeToken, type Session } from "./api";
import { WelcomeBackdrop, canUseWebGL } from "./WelcomeBackdrop";
import { pulseScene } from "./welcome3d/signals";
import {
  EMPTY_DRAFT,
  LAST_SETUP_STEP,
  MINIMUM_LOGIN_NAME_LENGTH,
  MINIMUM_PASSWORD_LENGTH,
  MINIMUM_SLUG_LENGTH,
  SETUP_STEPS,
  firstErrorField,
  firstInvalidStepIndex,
  passwordsMismatch,
  validateStep,
  type SceneStage,
  type SetupDraft,
  type SetupField,
} from "./welcomeSteps";
import "./welcome3d.css";

function guessTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function Welcome({
  configured,
  deploymentMode,
  onAuthenticated,
}: {
  configured: boolean;
  deploymentMode: "single_household" | "multi_household";
  onAuthenticated: (session: Session) => void;
}) {
  // Decided once, before the first paint, so the page never flips between the
  // light and dark looks. Without WebGL (or if the scene later fails) the page
  // keeps the flat gradient.
  const [sceneEnabled, setSceneEnabled] = useState(canUseWebGL);
  const [setupStage, setSetupStage] = useState<SceneStage>("household");
  const dropScene = useCallback(() => setSceneEnabled(false), []);

  const stage: SceneStage = configured ? "login" : setupStage;

  return (
    <div className={sceneEnabled ? "welcome welcome--3d" : "welcome"}>
      {sceneEnabled && <WelcomeBackdrop stage={stage} onFail={dropScene} />}
      <div className="welcome-panel" onInput={pulseScene}>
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
          <LoginForm
            multiHousehold={deploymentMode === "multi_household"}
            onAuthenticated={onAuthenticated}
          />
        ) : (
          <SetupForm
            multiHousehold={deploymentMode === "multi_household"}
            onAuthenticated={onAuthenticated}
            onStageChange={setSetupStage}
          />
        )}

        <p className="welcome-footnote">
          DoseHearth keeps records and reminders. It does not give medical advice, check
          interactions, or change a dosage.
        </p>
      </div>
    </div>
  );
}

function LoginForm({
  multiHousehold,
  onAuthenticated,
}: {
  multiHousehold: boolean;
  onAuthenticated: (session: Session) => void;
}) {
  const [householdSlug, setHouseholdSlug] = useState("");
  const [loginName, setLoginName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const session = await api.login(loginName, password, householdSlug);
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

      {multiHousehold && (
        <>
          <label htmlFor="household-identifier">Household identifier</label>
          <input
            id="household-identifier"
            value={householdSlug}
            onChange={(event) => setHouseholdSlug(event.target.value.toLowerCase())}
            autoComplete="organization"
            pattern="[a-z0-9][a-z0-9-]*[a-z0-9]"
            minLength={3}
            required
          />
        </>
      )}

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

      <div className="welcome-actions">
        <button className="welcome-btn welcome-btn--primary" type="submit" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </div>
    </form>
  );
}

/* -------------------------------------------------------------------------- */

const FIELD_IDS: Record<SetupField, string> = {
  householdName: "household",
  householdSlug: "setup-household-identifier",
  displayName: "display-name",
  loginName: "setup-login",
  password: "setup-password",
  confirmation: "setup-confirm",
};

const STEP_COPY = [
  {
    title: "Set up your household",
    lead: "This server has no household yet. The account you create here is the first manager.",
  },
  {
    title: "Tell us who you are",
    lead: "You will be this household's first manager. You can add other people once you are signed in.",
  },
  {
    title: "Choose how you sign in",
    lead: "Pick a login name and a strong password. Only you should know the password.",
  },
  {
    title: "Review and create",
    lead: "Check the details below. Use Change to fix anything before the household is created.",
  },
] as const;

function SetupForm({
  multiHousehold,
  onAuthenticated,
  onStageChange,
}: {
  multiHousehold: boolean;
  onAuthenticated: (session: Session) => void;
  onStageChange: (stage: SceneStage) => void;
}) {
  const [draft, setDraft] = useState<SetupDraft>(EMPTY_DRAFT);
  const [step, setStep] = useState(0);
  const [direction, setDirection] = useState<"forward" | "back">("forward");
  const [showErrors, setShowErrors] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const headingRef = useRef<HTMLHeadingElement>(null);
  const shownStep = useRef(step);
  const timezone = useMemo(guessTimezone, []);

  const current = SETUP_STEPS[step];
  const copy = STEP_COPY[step];
  const stepErrors = showErrors ? validateStep(current.id, draft, multiHousehold) : {};
  const mismatch = passwordsMismatch(draft.password, draft.confirmation);

  // The scene follows the step; the heading takes focus so assistive
  // technology announces where the person has landed.
  useEffect(() => {
    onStageChange(current.id);
    if (shownStep.current !== step) {
      shownStep.current = step;
      headingRef.current?.focus();
    }
  }, [step, current.id, onStageChange]);

  function setField(field: SetupField, lowercase = false) {
    return (event: ChangeEvent<HTMLInputElement>) => {
      const value = lowercase ? event.target.value.toLowerCase() : event.target.value;
      setDraft((previous) => ({ ...previous, [field]: value }));
    };
  }

  function go(index: number, next: "forward" | "back") {
    setDirection(next);
    setStep(index);
    setShowErrors(false);
    setError(null);
  }

  function advance() {
    const problems = validateStep(current.id, draft, multiHousehold);
    const field = firstErrorField(current.id, problems);
    if (field) {
      setShowErrors(true);
      document.getElementById(FIELD_IDS[field])?.focus();
      return;
    }
    go(step + 1, "forward");
  }

  async function create() {
    const invalid = firstInvalidStepIndex(draft, multiHousehold);
    if (invalid !== -1) {
      go(invalid, "back");
      setShowErrors(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const session = await api.runSetup({
        household_name: draft.householdName,
        household_slug: draft.householdSlug || null,
        default_timezone: guessTimezone(),
        manager_login_name: draft.loginName,
        manager_display_name: draft.displayName,
        manager_password: draft.password,
      });
      storeToken(session.access_token);
      onAuthenticated(session);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (step < LAST_SETUP_STEP) advance();
    else void create();
  }

  const field = (
    name: SetupField,
    label: string,
    props: {
      type?: HTMLInputTypeAttribute;
      autoComplete?: string;
      pattern?: string;
      minLength?: number;
      lowercase?: boolean;
      hint?: string;
      error?: string;
      alert?: boolean;
    } = {},
  ) => (
    <TextField
      id={FIELD_IDS[name]}
      label={label}
      value={draft[name]}
      onChange={setField(name, props.lowercase)}
      type={props.type}
      autoComplete={props.autoComplete}
      pattern={props.pattern}
      minLength={props.minLength}
      hint={props.hint}
      error={props.error ?? stepErrors[name]}
      alert={props.alert}
    />
  );

  return (
    <form onSubmit={submit} className="welcome-form welcome-form--setup" noValidate>
      <ol className="welcome-steps" aria-label="Setup progress">
        {SETUP_STEPS.map((item, index) => (
          <li
            key={item.id}
            className={
              index < step ? "is-done" : index === step ? "is-current" : undefined
            }
            aria-current={index === step ? "step" : undefined}
          >
            <span className="welcome-steps__dot" aria-hidden="true">
              {index < step ? "✓" : index + 1}
            </span>
            <span className="welcome-steps__label">
              {item.label}
              {index < step && <span className="welcome-sr-only"> (done)</span>}
            </span>
          </li>
        ))}
      </ol>

      <div className="welcome-step" key={step} data-direction={direction}>
        <h1 ref={headingRef} tabIndex={-1}>
          <span className="welcome-sr-only">
            Step {step + 1} of {SETUP_STEPS.length}:{" "}
          </span>
          {copy.title}
        </h1>
        <p className="welcome-lead">{copy.lead}</p>

        {current.id === "household" && (
          <>
            {field("householdName", "Household name")}
            {multiHousehold &&
              field("householdSlug", "Household identifier", {
                lowercase: true,
                pattern: "[a-z0-9][a-z0-9-]*[a-z0-9]",
                minLength: MINIMUM_SLUG_LENGTH,
                hint: "Used with the login name on a shared server.",
              })}
          </>
        )}

        {current.id === "you" && field("displayName", "Your name")}

        {current.id === "signin" && (
          <>
            {field("loginName", "Login name", {
              autoComplete: "username",
              minLength: MINIMUM_LOGIN_NAME_LENGTH,
            })}
            {field("password", "Password", {
              type: "password",
              autoComplete: "new-password",
              minLength: MINIMUM_PASSWORD_LENGTH,
              hint: `At least ${MINIMUM_PASSWORD_LENGTH} characters.`,
            })}
            {field("confirmation", "Confirm password", {
              type: "password",
              autoComplete: "new-password",
              error: stepErrors.confirmation ?? (mismatch ? "The two passwords do not match." : undefined),
              alert: mismatch,
            })}
          </>
        )}

        {current.id === "review" && (
          <dl className="welcome-review">
            <ReviewRow label="Household" value={draft.householdName} onChange={() => go(0, "back")} />
            {multiHousehold && (
              <ReviewRow label="Identifier" value={draft.householdSlug} onChange={() => go(0, "back")} />
            )}
            <ReviewRow label="Your name" value={draft.displayName} onChange={() => go(1, "back")} />
            <ReviewRow label="Login name" value={draft.loginName} onChange={() => go(2, "back")} />
            <ReviewRow
              label="Password"
              value="Set (hidden)"
              changeLabel="Change password"
              onChange={() => go(2, "back")}
            />
            <ReviewRow label="Time zone" value={timezone} />
          </dl>
        )}
      </div>

      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}

      <div className="welcome-actions">
        {step > 0 && (
          <button
            type="button"
            className="welcome-btn welcome-btn--ghost"
            onClick={() => go(step - 1, "back")}
            disabled={busy}
          >
            Back
          </button>
        )}
        {/* Distinct keys: the Next button must be replaced, not morphed into
            the submit button, or the same click would also submit the form. */}
        {step < LAST_SETUP_STEP ? (
          <button key="next" type="submit" className="welcome-btn welcome-btn--primary">
            Next
          </button>
        ) : (
          <button
            key="create"
            type="submit"
            className="welcome-btn welcome-btn--primary"
            disabled={busy}
          >
            {busy ? "Creating…" : "Create household"}
          </button>
        )}
      </div>
    </form>
  );
}

function TextField({
  id,
  label,
  value,
  onChange,
  type,
  autoComplete,
  pattern,
  minLength,
  hint,
  error,
  alert,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (event: ChangeEvent<HTMLInputElement>) => void;
  type?: HTMLInputTypeAttribute;
  autoComplete?: string;
  pattern?: string;
  minLength?: number;
  hint?: string;
  error?: string;
  alert?: boolean;
}) {
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;
  return (
    <>
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type={type}
        value={value}
        onChange={onChange}
        autoComplete={autoComplete}
        pattern={pattern}
        minLength={minLength}
        required
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
      />
      {hint && (
        <small id={hintId} className="field-hint">
          {hint}
        </small>
      )}
      {error && (
        <p id={errorId} className="form-error field-error" role={alert ? "alert" : undefined}>
          {error}
        </p>
      )}
    </>
  );
}

function ReviewRow({
  label,
  value,
  onChange,
  changeLabel,
}: {
  label: string;
  value: string;
  onChange?: () => void;
  changeLabel?: string;
}) {
  return (
    <div className="welcome-review__row">
      <dt>{label}</dt>
      <dd>
        <span>{value}</span>
        {onChange && (
          <button
            type="button"
            className="link-button"
            onClick={onChange}
            aria-label={changeLabel ?? `Change ${label.toLowerCase()}`}
          >
            Change
          </button>
        )}
      </dd>
    </div>
  );
}
