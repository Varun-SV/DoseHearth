import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ApiError,
  api,
  clearToken,
  storedToken,
  type Forecast,
  type CaregiverAlert,
  type DoseAction,
  type DoseInventoryAttention,
  type Medication,
  type ProfileScope,
  type Profile,
  type RoutineAnchor,
  type ScheduledDose,
  type Session,
  type StockLot,
} from "./api";
import {
  countResolvedToday,
  canUseDoseAction,
  doseStatusLabel,
  formatDay,
  formatDaysRemaining,
  formatTime,
  hasGrantedAction,
  hasGrantedCapability,
  hasGrantedCapabilityForProfile,
  initialsOf,
  inventoryState,
  isResolved,
  needsAttention,
  pluralize,
  toneFor,
} from "./domain";
import { AddMedicationDialog, AddProfileDialog } from "./forms";
import { AddRegimenDialog } from "./RegimenForm";
import { ChangePasswordForm, Household } from "./Household";
import { Inventory } from "./Inventory";
import { Records } from "./Records";
import { Settings } from "./Settings";
import { Welcome } from "./Welcome";
import { DoseActions } from "./DoseActions";
import { connectToServer } from "./startup";

type Boot =
  | "checking"
  | "unconfigured"
  | "signed-out"
  | "must-change-password"
  | "ready"
  | "unreachable";
type View = "overview" | "inventory" | "records" | "household" | "settings";
type DialogName = "profile" | "medication" | "regimen" | null;

type HouseholdData = {
  profiles: Profile[];
  medications: Medication[];
  schedule: ScheduledDose[];
  lots: StockLot[];
  forecasts: Record<string, Forecast>;
  anchors: RoutineAnchor[];
  inventoryAttention: DoseInventoryAttention[];
  caregiverAlerts: CaregiverAlert[];
};

const EMPTY: HouseholdData = {
  profiles: [],
  medications: [],
  schedule: [],
  lots: [],
  forecasts: {},
  anchors: [],
  inventoryAttention: [],
  caregiverAlerts: [],
};

function Icon({ children }: { children: ReactNode }) {
  return (
    <span className="icon" aria-hidden="true">
      {children}
    </span>
  );
}

function NavItem({
  icon,
  label,
  active = false,
  count,
  onClick,
}: {
  icon: string;
  label: string;
  active?: boolean;
  count?: number;
  onClick?: () => void;
}) {
  return (
    <button className={`nav-item ${active ? "active" : ""}`} type="button"
      aria-current={active ? "page" : undefined} onClick={onClick}>
      <Icon>{icon}</Icon>
      <span>{label}</span>
      {count !== undefined && count > 0 && <span className="nav-count">{count}</span>}
    </button>
  );
}

function Avatar({ name, id, small = false }: { name: string; id: string; small?: boolean }) {
  return (
    <span className={`avatar ${toneFor(id)} ${small ? "small" : ""}`} aria-label={name}>
      {initialsOf(name)}
    </span>
  );
}

function StatusPill({ days }: { days: number | null }) {
  return <span className={`status-pill ${inventoryState(days)}`}>{formatDaysRemaining(days)}</span>;
}

export function App() {
  const [boot, setBoot] = useState<Boot>("checking");
  const [session, setSession] = useState<Session | null>(null);
  const [role, setRole] = useState<string>("guest");
  const [profileScope, setProfileScope] = useState<ProfileScope | null>(null);
  const [data, setData] = useState<HouseholdData>(EMPTY);
  const [selectedProfile, setSelectedProfile] = useState<string>("everyone");
  const [dialog, setDialog] = useState<DialogName>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [view, setView] = useState<View>("overview");
  const [menuOpen, setMenuOpen] = useState(false);
  const menuButton = useRef<HTMLButtonElement>(null);
  const pageTitle = useRef<HTMLHeadingElement>(null);

  function navigate(next: View) {
    setView(next);
    if (menuOpen) {
      setMenuOpen(false);
      requestAnimationFrame(() => pageTitle.current?.focus());
    }
  }
  const [accountId, setAccountId] = useState<string>("");
  const [deploymentMode, setDeploymentMode] = useState<
    "single_household" | "multi_household"
  >("single_household");

  const load = useCallback(async (viewerRole: string) => {
    try {
      const inventoryAttention =
        viewerRole === "manager"
          ? api.doseInventoryAttention()
          : Promise.resolve<DoseInventoryAttention[]>([]);
      const [profiles, medications, schedule, lots, anchors, attentionItems, caregiverAlerts] =
        await Promise.all([
          api.profiles(),
          api.medications(),
          api.today(),
          api.lots(),
          api.routineAnchors(),
          inventoryAttention,
          api.caregiverInbox().catch(() => []),
        ]);
      // Forecasts are per medication; a failure on one must not blank the page.
      const entries = await Promise.all(
        medications.map(async (medication) => {
          try {
            return [medication.id, await api.forecast(medication.id)] as const;
          } catch {
            return null;
          }
        }),
      );
      const forecasts: Record<string, Forecast> = {};
      for (const entry of entries) if (entry) forecasts[entry[0]] = entry[1];

      setData({
        profiles,
        medications,
        schedule,
        lots,
        forecasts,
        anchors,
        inventoryAttention: attentionItems,
        caregiverAlerts,
      });
      setLoadError(null);
      return true;
    } catch (caught) {
      // 401: the token itself is invalid. 403 here specifically means the
      // household membership backing it lapsed mid-session (get_principal's
      // only source of a 403 on these read endpoints) — same outcome from
      // this account's point of view: there's no session left to use.
      if (caught instanceof ApiError && (caught.status === 401 || caught.status === 403)) {
        clearToken();
        setSession(null);
        setBoot("signed-out");
        return false;
      }
      setLoadError(caught instanceof ApiError ? caught.message : "Could not reach the server.");
      return true;
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    void (async () => {
      try {
        const status = await connectToServer(api.setupStatus, controller.signal);
        if (cancelled) return;
        setDeploymentMode(status.deployment_mode);
        if (!status.configured) {
          setBoot("unconfigured");
          return;
        }
        if (!storedToken()) {
          setBoot("signed-out");
          return;
        }
        const me = await api.me();
        if (cancelled) return;
        setRole(me.role);
        setAccountId(me.account_id);
        setProfileScope(me.profile_scope);
        if (me.password_reset_required) {
          setBoot("must-change-password");
          return;
        }
        const loaded = await load(me.role);
        if (!cancelled && loaded) setBoot("ready");
      } catch (caught) {
        if (cancelled) return;
        // See load()'s catch: a 403 from /auth/me here means the membership
        // backing this token has lapsed, not that the caller lacks a role —
        // there's no session left to recover into, same as a 401.
        if (caught instanceof ApiError && (caught.status === 401 || caught.status === 403)) {
          clearToken();
          setBoot("signed-out");
          return;
        }
        setBoot("unreachable");
      }
    })();
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [load]);

  async function onAuthenticated(next: Session) {
    setSession(next);
    setRole(next.role);
    setAccountId(next.account_id);
    setProfileScope(next.profile_scope);
    // A fresh sign-in always starts at the dashboard. Without this, a nav
    // selection left over from a previous account on this device (the app
    // never fully unmounts across sign-out/sign-in) could drop the newly
    // authenticated person straight into the administration screen.
    setView("overview");
    if (next.password_reset_required) {
      // A password someone else chose reaches nothing until it is replaced,
      // so there is no dashboard to show yet.
      setBoot("must-change-password");
      return;
    }
    if (await load(next.role)) setBoot("ready");
  }

  async function afterPasswordChange() {
    const me = await api.me();
    setRole(me.role);
    setAccountId(me.account_id);
    setProfileScope(me.profile_scope);
    setView("overview");
    if (await load(me.role)) setBoot("ready");
  }

  async function signOut() {
    try {
      await api.logout();
    } catch {
      // A failed logout still clears the local session.
    }
    clearToken();
    setSession(null);
    setData(EMPTY);
    setView("overview");
    setBoot("signed-out");
  }

  async function logDose(
    dose: ScheduledDose,
    action: DoseAction,
  ) {
    try {
      const result = await api.logDose(dose, action);
      setNotice(["needs_stock_reconciliation", "conversion_error", "compensation_error"]
        .includes(result.inventory_status)
        ? `Dose recorded. Inventory needs attention (${result.inventory_status.replaceAll("_", " ")}).`
        : null);
      await load(role);
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        // The row is no longer authoritative after a revision conflict. Reload
        // before leaving it actionable so the next choice uses fresh state.
        try {
          await load(role);
        } catch {
          // Keep the original conflict notice if the refresh itself fails.
        }
      }
      setNotice(caught instanceof ApiError ? caught.message : "Could not record the dose.");
    }
  }

  async function acknowledgeCaregiverAlert(alertId: string) {
    try {
      await api.acknowledgeCaregiverAlert(alertId);
      await load(role);
    } catch (caught) {
      setNotice(caught instanceof ApiError ? caught.message : "Could not acknowledge the alert.");
    }
  }

  async function markInventoryReconciled(item: DoseInventoryAttention) {
    const note = window.prompt(
      "Describe the stock correction or count you reviewed before closing this reconciliation.",
    );
    if (note === null) return;
    const trimmedNote = note.trim();
    if (!trimmedNote) {
      setNotice("Add a reconciliation note before marking this inventory item complete.");
      return;
    }
    if (
      !window.confirm(
        "Mark this inventory item reconciled? Continue only after the stock ledger has been reviewed or corrected.",
      )
    ) {
      return;
    }
    try {
      await api.markDoseInventoryReconciled(item.occurrence_id, trimmedNote);
      setNotice("Inventory reconciliation marked complete.");
      await load(role);
    } catch (caught) {
      setNotice(
        caught instanceof ApiError
          ? caught.message
          : "Could not mark the inventory reconciliation complete.",
      );
    }
  }

  useEffect(() => {
    // Archiving the profile currently selected in the filter removes it
    // from data.profiles on the next load, but leaves selectedProfile
    // pointing at the now-missing id: every dose would stay filtered out
    // and no profile button would show as selected until the user
    // manually picked another one.
    if (selectedProfile === "everyone") return;
    if (!data.profiles.some((profile) => profile.id === selectedProfile)) {
      setSelectedProfile("everyone");
    }
  }, [data.profiles, selectedProfile]);

  const visibleSchedule = useMemo(
    () =>
      selectedProfile === "everyone"
        ? data.schedule
        : data.schedule.filter((dose) => dose.profile_id === selectedProfile),
    [data.schedule, selectedProfile],
  );

  const attention = useMemo(() => needsAttention(visibleSchedule), [visibleSchedule]);
  const progress = useMemo(() => countResolvedToday(visibleSchedule), [visibleSchedule]);

  const lowCount = useMemo(
    () =>
      Object.values(data.forecasts).filter((forecast) => {
        const days = forecast.days_remaining ? Number.parseFloat(forecast.days_remaining) : null;
        const state = inventoryState(days);
        return state === "low" || state === "critical";
      }).length,
    [data.forecasts],
  );

  if (boot === "checking") {
    return <div className="boot">Connecting to the household server…</div>;
  }

  if (boot === "unreachable") {
    return (
      <div className="boot">
        <p>The household server is not responding.</p>
        <button className="primary-button" type="button" onClick={() => window.location.reload()}>
          Try again
        </button>
      </div>
    );
  }

  if (boot === "unconfigured" || boot === "signed-out") {
    return (
      <Welcome
        configured={boot === "signed-out"}
        deploymentMode={deploymentMode}
        onAuthenticated={onAuthenticated}
      />
    );
  }

  if (boot === "must-change-password") {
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
          <h1>Choose your password</h1>
          <p className="welcome-lead">
            The password you were given was set by someone else. Choose your own before you
            continue, so nobody else knows how to sign in as you.
          </p>
          <ChangePasswordForm requireReplacement onChanged={() => void afterPasswordChange()} />
          <p className="welcome-footnote">
            <button className="link-button" type="button" onClick={() => void signOut()}>
              Sign out instead
            </button>
          </p>
        </div>
      </div>
    );
  }

  const canManage = role === "manager";
  // A caregiver or guest can be granted these actions on specific profiles
  // (see ProfileAccessAdmin); the server already authorizes each request by
  // capability, so the Records workspace must not stay behind the coarser
  // manager-only gate below it once granted.
  const canViewDocuments =
    canManage || hasGrantedCapability(profileScope, "view_documents", "documents");
  const documentUploadProfileIds = canManage
    ? data.profiles.map((profile) => profile.id)
    : data.profiles
        .filter((profile) =>
          hasGrantedCapabilityForProfile(
            profileScope,
            profile.id,
            "upload_documents",
            "documents",
          ),
        )
        .map((profile) => profile.id);
  const canUploadDocuments = documentUploadProfileIds.length > 0;
  const canViewRecordExports =
    canManage || hasGrantedCapability(profileScope, "view_records", "records");
  const canAccessRecords = canViewDocuments || canUploadDocuments || canViewRecordExports;
  // A caregiver or guest can be granted view_schedule without log_dose, and
  // the server rejects a dose mutation for a profile that grant doesn't
  // cover. Managers administer every profile; members log doses for their
  // own linked profile (the only one view_schedule ever returns them). Both
  // still need the per-profile check for a caregiver/guest's own grant.
  const canLogDoseFor = (profileId: string) =>
    canUseDoseAction(role, profileScope, profileId, "log_dose");
  const displayName = session?.display_name ?? "You";

  return (
    <div className="app-shell">
      <aside className="sidebar" data-open={menuOpen} onKeyDown={event => {
        if (menuOpen && event.key === "Escape") {
          setMenuOpen(false);
          menuButton.current?.focus();
        }
      }}>
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            <span />
            <span />
          </div>
          <div>
            <strong>DoseHearth</strong>
            <small>Household server</small>
          </div>
          <button className="menu-toggle" type="button" ref={menuButton}
            aria-expanded={menuOpen} aria-controls="primary-nav session-actions"
            onClick={() => setMenuOpen(open => !open)}>Menu</button>
        </div>

        <nav id="primary-nav" aria-label="Primary navigation">
          <p className="nav-heading">Household</p>
          <NavItem
            icon="⌂"
            label="Overview"
            active={view === "overview"}
            onClick={() => navigate("overview")}
          />
          {canManage && <>
            <NavItem
              icon="◎"
              label="Profiles"
              count={data.profiles.length}
              onClick={() => { setMenuOpen(false); setDialog("profile"); }}
            />
            <NavItem
              icon="✚"
              label="Medications"
              count={data.medications.length}
              onClick={() => { setMenuOpen(false); setDialog("medication"); }}
            />
          </>}
          <NavItem
            icon="◫"
            label="Inventory"
            count={data.lots.length}
            active={view === "inventory"}
            onClick={() => navigate("inventory")}
          />
          {canAccessRecords && (
            <NavItem
              icon="▤"
              label="Records & sharing"
              active={view === "records"}
              onClick={() => navigate("records")}
            />
          )}
          <p className="nav-heading">Administration</p>
          <NavItem
            icon="⚙"
            label="People and security"
            active={view === "household"}
            onClick={() => navigate("household")}
          />
          {canManage && (
            <NavItem
              icon="✦"
              label="Settings"
              active={view === "settings"}
              onClick={() => navigate("settings")}
            />
          )}
        </nav>

        <div className="sidebar-bottom" id="session-actions">
          <div className="server-card">
            <span className="server-dot online" />
            <span>
              <strong>Server online</strong>
              <small>Local household connection</small>
            </span>
          </div>
          <NavItem icon="⏻" label="Sign out" onClick={() => { setMenuOpen(false); void signOut(); }} />
        </div>
      </aside>

      <main>
        <header className="topbar">
          <div>
            <p className="eyebrow">
              {view === "overview" ? formatDay(new Date().toISOString()) : "Administration"}
            </p>
            <h1 ref={pageTitle} tabIndex={-1}>
              {view === "household"
                ? "People and security"
                : view === "inventory"
                  ? "Inventory"
                  : view === "records"
                    ? "Records & sharing"
                  : view === "settings"
                    ? "Settings"
                    : "Household overview"}
            </h1>
          </div>
          <div className="topbar-actions">
            <span className="role-chip">{role}</span>
            <Avatar name={displayName} id={session?.household_id ?? displayName} small />
          </div>
        </header>

        {view === "household" ? (
          <Household
            role={role}
            accountId={accountId}
            profiles={data.profiles}
            onProfilesChanged={() => void load(role)}
            onSignedOut={() => void signOut()}
          />
        ) : view === "inventory" ? (
          <Inventory
            medications={data.medications}
            lots={data.lots}
            canManage={
              role === "manager" ||
              role === "member" ||
              hasGrantedAction(profileScope, "manage_inventory")
            }
            onChanged={async () => { await load(role); }}
          />
        ) : view === "records" && canAccessRecords ? (
          <Records
            profiles={data.profiles}
            medications={data.medications}
            anchors={data.anchors}
            canManage={canManage}
            canViewDocuments={canViewDocuments}
            documentUploadProfileIds={documentUploadProfileIds}
            canViewRecordExports={canViewRecordExports}
            onChanged={async () => { await load(role); }}
          />
        ) : view === "settings" && canManage ? (
          <Settings onOpenPeople={() => setView("household")} />
        ) : (
        <section className="content">
          <div className="prealpha-banner" role="status">
            <span>Pre-alpha</span>
            DoseHearth keeps records and reminders. It does not give medical advice or check
            interactions.
          </div>

          {loadError && (
            <p className="form-error" role="alert">
              {loadError}
            </p>
          )}

          {notice && (
            <div className="notice" role="status">
              <span>{notice}</span>
              <button type="button" onClick={() => setNotice(null)} aria-label="Dismiss">
                ✕
              </button>
            </div>
          )}

          <section className="profile-strip" aria-label="Filter by profile">
            <button
              className={`profile-filter everyone ${
                selectedProfile === "everyone" ? "selected" : ""
              }`}
              onClick={() => setSelectedProfile("everyone")}
              type="button"
            >
              <span className="stacked-avatars" aria-hidden="true">
                {data.profiles.slice(0, 3).map((profile) => (
                  <Avatar key={profile.id} name={profile.display_name} id={profile.id} small />
                ))}
              </span>
              <span>
                <strong>Everyone</strong>
                <small>Household</small>
              </span>
            </button>
            {data.profiles.map((profile) => (
              <button
                className={`profile-filter ${selectedProfile === profile.id ? "selected" : ""}`}
                key={profile.id}
                onClick={() => setSelectedProfile(profile.id)}
                type="button"
              >
                <Avatar name={profile.display_name} id={profile.id} />
                <span>
                  <strong>{profile.display_name}</strong>
                  <small>{profile.profile_type.replace("_", " ")}</small>
                </span>
              </button>
            ))}
            {canManage && (
              <button
                className="add-profile"
                type="button"
                aria-label="Add profile"
                onClick={() => setDialog("profile")}
              >
                ＋
              </button>
            )}
          </section>

          <section className="metric-grid" aria-label="Household status">
            <article className="metric-card">
              <div className="metric-icon violet">✓</div>
              <div>
                <span>Today so far</span>
                <strong>
                  {progress.resolved} of {progress.total}
                </strong>
                <small>doses recorded</small>
              </div>
            </article>
            <article className="metric-card">
              <div className="metric-icon orange">!</div>
              <div>
                <span>Needs attention</span>
                <strong>{attention.length + data.inventoryAttention.length + data.caregiverAlerts.length}</strong>
                <small>
                  {pluralize(
                    attention.length + data.inventoryAttention.length + data.caregiverAlerts.length,
                    "item requiring review",
                  )}
                </small>
              </div>
            </article>
            <article className="metric-card">
              <div className="metric-icon mint">▣</div>
              <div>
                <span>Inventory</span>
                <strong>{lowCount === 0 ? "OK" : `${lowCount} low`}</strong>
                <small>{pluralize(data.medications.length, "medication")} tracked</small>
              </div>
              <button type="button" onClick={() => setView("inventory")}>
                Add stock
              </button>
            </article>
            <article className="metric-card">
              <div className="metric-icon blue">▤</div>
              <div>
                <span>Scheduled</span>
                <strong>{data.schedule.length}</strong>
                <small>doses in the next day</small>
              </div>
              {canManage && (
                <button type="button" onClick={() => setDialog("regimen")}>
                  New regimen
                </button>
              )}
            </article>
          </section>

          <div className="dashboard-grid">
            <section className="panel schedule-panel">
              <div className="panel-heading">
                <div>
                  <p className="eyebrow">Next 24 hours</p>
                  <h2>Schedule</h2>
                </div>
                {canManage && data.medications.length > 0 && data.profiles.length > 0 && (
                  <button type="button" onClick={() => setDialog("regimen")}>
                    New regimen
                  </button>
                )}
              </div>

              {visibleSchedule.length === 0 ? (
                <EmptySchedule
                  canManage={canManage}
                  hasMedications={data.medications.length > 0}
                  onAddMedication={() => setDialog("medication")}
                  onAddRegimen={() => setDialog("regimen")}
                />
              ) : (
                <div className="timeline">
                  {visibleSchedule.map((dose) => (
                    <div
                      key={dose.occurrence_id}
                      className={`timeline-row ${dose.status === "taken" ? "done" : ""} ${
                        dose.status === "due" || dose.status === "overdue" ? "active" : ""
                      }`}
                    >
                      <time dateTime={dose.scheduled_at}>
                        {formatTime(dose.scheduled_at, dose.timezone)}
                      </time>
                      <span className="timeline-dot">{dose.status === "taken" ? "✓" : ""}</span>
                      <div>
                        <strong>{dose.medication_wording}</strong>
                        <small>
                          {dose.profile_name} · {dose.dose_quantity} {dose.dose_unit}
                          {dose.recorded_at
                            ? ` · recorded ${formatTime(dose.recorded_at, dose.timezone)}`
                            : ""}
                        </small>
                      </div>
                      {canLogDoseFor(dose.profile_id) ?
                        <DoseActions dose={dose} onResolve={(action) => void logDose(dose, action)} /> :
                        <span className="row-state">{doseStatusLabel(dose.status)}</span>}

                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="panel attention-panel">
              <div className="panel-heading">
                <div>
                  <p className="eyebrow">Action required</p>
                  <h2>Attention</h2>
                </div>
                {attention.length + data.inventoryAttention.length + data.caregiverAlerts.length > 0 && (
                  <span className="attention-count">
                    {attention.length + data.inventoryAttention.length + data.caregiverAlerts.length}
                  </span>
                )}
              </div>

              {attention.length === 0 && data.inventoryAttention.length === 0 && data.caregiverAlerts.length === 0 ? (
                <p className="empty-state">Nothing is waiting on a decision.</p>
              ) : (
                <>
                {attention.map((dose) => (
                  <article
                    key={dose.occurrence_id}
                    className={`attention-card ${dose.status === "overdue" ? "urgent" : ""}`}
                  >
                    <div className="attention-symbol">!</div>
                    <div>
                      <strong>{dose.status === "overdue" ? "Dose overdue" : "Dose due now"}</strong>
                      <p>
                        {dose.profile_name} · {dose.medication_wording}
                      </p>
                      <small>Scheduled for {formatTime(dose.scheduled_at, dose.timezone)}.</small>
                    </div>
                    {canLogDoseFor(dose.profile_id) &&
                      <button type="button" onClick={() => void logDose(dose, "taken")}>Taken</button>}
                  </article>
                ))}
                {data.inventoryAttention.map((item) => (
                  <article key={item.occurrence_id} className="attention-card urgent">
                    <div className="attention-symbol">▣</div>
                    <div>
                      <strong>Inventory reconciliation needed</strong>
                      <p>{item.profile_name} · {item.medication_wording}</p>
                      <small>
                        {item.prescribed_quantity && item.prescribed_unit
                          ? `Prescribed dose: ${item.prescribed_quantity} ${item.prescribed_unit}. `
                          : ""}
                        {item.inventory_quantity && item.inventory_unit
                          ? `Stock per dose: ${item.inventory_quantity} ${item.inventory_unit}. `
                          : "Review the recorded dose and stock ledger. "}
                        Status: {item.inventory_status.replaceAll("_", " ")}. Close revision {item.revision}
                        with a reconciliation note.
                      </small>
                    </div>
                    <span className="row-actions">
                      <button type="button" onClick={() => setView("inventory")}>
                        Review stock
                      </button>
                      <button
                        className="primary-button small"
                        type="button"
                        onClick={() => void markInventoryReconciled(item)}
                      >
                        Mark reconciled
                      </button>
                    </span>
                  </article>
                ))}
                {data.caregiverAlerts.map((alert) => (
                  <article key={alert.id} className="attention-card urgent">
                    <div className="attention-symbol">↗</div>
                    <div>
                      <strong>Caregiver escalation</strong>
                      <p>{alert.profile_name} · {alert.medication_wording}</p>
                      <small>{alert.reason.replaceAll("_", " ")} · scheduled {formatTime(alert.scheduled_at)}</small>
                    </div>
                    {alert.status !== "open" ? (
                      <span className="row-state">Acknowledged</span>
                    ) : canUseDoseAction(role, profileScope, alert.profile_id, "acknowledge_attention") ? (
                      <button type="button" onClick={() => void acknowledgeCaregiverAlert(alert.id)}>Acknowledge</button>
                    ) : <span className="row-state">Open</span>}
                  </article>
                ))}
                </>
              )}
            </section>
          </div>

          <section className="panel medication-panel">
            <div className="panel-heading">
              <div>
                <p className="eyebrow">Recorded stock</p>
                <h2>Medication inventory</h2>
              </div>
              <div className="panel-actions">
                {canManage && (
                  <button type="button" onClick={() => setDialog("medication")}>
                    ＋ Medication
                  </button>
                )}
                {data.medications.length > 0 && (
                  <button
                    className="primary-button"
                    type="button"
                    onClick={() => setView("inventory")}
                  >
                    ＋ Add stock
                  </button>
                )}
              </div>
            </div>

            <div className="table-wrap">
              {data.medications.length === 0 ? (
                <p className="empty-state">
                  No medications recorded yet.
                  {canManage && " Add one to start tracking stock and schedules."}
                </p>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>Medication</th>
                      <th>In stock</th>
                      <th>Daily use</th>
                      <th>Forecast</th>
                      <th>Run-out</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.medications.map((medication) => {
                      const forecast = data.forecasts[medication.id];
                      const days = forecast?.days_remaining
                        ? Number.parseFloat(forecast.days_remaining)
                        : null;
                      return (
                        <tr key={medication.id}>
                          <td>
                            <strong>{medication.exact_wording}</strong>
                            {medication.dose_form && <small>{medication.dose_form}</small>}
                          </td>
                          <td>
                            {forecast
                              ? `${forecast.usable_quantity} ${forecast.unit}`
                              : "None recorded"}
                          </td>
                          <td>
                            {forecast?.forecastability === "prn_not_deterministically_forecastable"
                              ? "PRN · not deterministic"
                              : forecast
                                ? `${forecast.projected_daily_use} ${forecast.unit}${
                                    forecast.forecastability === "scheduled_only_prn_excluded"
                                      ? " · excludes as-needed doses"
                                      : ""
                                  }`
                                : "—"}
                          </td>
                          <td>
                            <StatusPill days={days} />
                          </td>
                          <td>
                            {forecast?.projected_runout_at
                              ? `${new Date(forecast.projected_runout_at).toLocaleDateString()}${
                                  forecast.forecastability === "scheduled_only_prn_excluded"
                                    ? " · could be sooner"
                                    : ""
                                }`
                              : "—"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
            <p className="disclaimer">
              Forecasts come from recorded stock and the schedules entered here. They are not
              medical advice.
            </p>
          </section>
        </section>
        )}
      </main>

      {dialog === "profile" && (
        <AddProfileDialog
          onClose={() => setDialog(null)}
          onDone={() => {
            setDialog(null);
            void load(role);
          }}
        />
      )}
      {dialog === "medication" && (
        <AddMedicationDialog
          onClose={() => setDialog(null)}
          onDone={() => {
            setDialog(null);
            void load(role);
          }}
        />
      )}
      {dialog === "regimen" && (
        <AddRegimenDialog
          profiles={data.profiles}
          medications={data.medications}
          anchors={data.anchors}
          onClose={() => setDialog(null)}
          onDone={() => {
            setDialog(null);
            void load(role);
          }}
        />
      )}
    </div>
  );
}

function EmptySchedule({
  canManage,
  hasMedications,
  onAddMedication,
  onAddRegimen,
}: {
  canManage: boolean;
  hasMedications: boolean;
  onAddMedication: () => void;
  onAddRegimen: () => void;
}) {
  if (!canManage) {
    return <p className="empty-state">Nothing scheduled in the next 24 hours.</p>;
  }
  return (
    <div className="empty-state">
      <p>Nothing scheduled in the next 24 hours.</p>
      {hasMedications ? (
        <button className="primary-button" type="button" onClick={onAddRegimen}>
          Create a regimen
        </button>
      ) : (
        <button className="primary-button" type="button" onClick={onAddMedication}>
          Add your first medication
        </button>
      )}
    </div>
  );
}
