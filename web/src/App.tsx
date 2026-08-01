import { useEffect, useState, type ReactNode } from "react";
import { inventoryState } from "./domain";

type ServerState = "checking" | "online" | "offline";

type Profile = {
  initials: string;
  name: string;
  role: string;
  tone: "violet" | "orange" | "mint" | "blue";
};

type MedicationRow = {
  name: string;
  detail: string;
  profile: string;
  schedule: string;
  remaining: string;
  daysRemaining: number;
  next: string;
};

const profiles: Profile[] = [
  { initials: "VS", name: "Varun", role: "Manager", tone: "violet" },
  { initials: "AM", name: "Amma", role: "Adult", tone: "orange" },
  { initials: "AC", name: "Achan", role: "Adult", tone: "mint" },
  { initials: "MI", name: "Milo", role: "Pet", tone: "blue" },
];

const medicines: MedicationRow[] = [
  {
    name: "Example tablet",
    detail: "10 mg · tablet",
    profile: "Amma",
    schedule: "08:00 · 20:00",
    remaining: "12 tablets",
    daysRemaining: 6,
    next: "Today, 20:00",
  },
  {
    name: "Example liquid",
    detail: "100 mg / 5 mL · oral liquid",
    profile: "Achan",
    schedule: "After breakfast",
    remaining: "84 mL",
    daysRemaining: 14,
    next: "Tomorrow, meal-relative",
  },
  {
    name: "Example inhaler",
    detail: "Metered dose · inhalation",
    profile: "Varun",
    schedule: "As needed · configured limit",
    remaining: "42 puffs",
    daysRemaining: 28,
    next: "No scheduled dose",
  },
];

function Icon({ children }: { children: ReactNode }) {
  return (
    <span className="icon" aria-hidden="true">
      {children}
    </span>
  );
}

function NavItem({ icon, label, active = false, count }: { icon: string; label: string; active?: boolean; count?: number }) {
  return (
    <button className={`nav-item ${active ? "active" : ""}`} type="button">
      <Icon>{icon}</Icon>
      <span>{label}</span>
      {count !== undefined && <span className="nav-count">{count}</span>}
    </button>
  );
}

function ProfileAvatar({ profile, small = false }: { profile: Profile; small?: boolean }) {
  return (
    <span className={`avatar ${profile.tone} ${small ? "small" : ""}`} aria-label={profile.name}>
      {profile.initials}
    </span>
  );
}

function StatusPill({ days }: { days: number }) {
  const state = inventoryState(days);
  return <span className={`status-pill ${state}`}>{days} days</span>;
}

export function App() {
  const [selectedProfile, setSelectedProfile] = useState("Everyone");
  const [serverState, setServerState] = useState<ServerState>("checking");

  useEffect(() => {
    const controller = new AbortController();
    fetch("/healthz", { signal: controller.signal })
      .then((response) => setServerState(response.ok ? "online" : "offline"))
      .catch(() => setServerState("offline"));
    return () => controller.abort();
  }, []);

  const visibleMedicines = medicines.filter(
    (medicine) => selectedProfile === "Everyone" || medicine.profile === selectedProfile,
  );

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            <span />
            <span />
          </div>
          <div>
            <strong>DoseHearth</strong>
            <small>Household server</small>
          </div>
        </div>

        <nav aria-label="Primary navigation">
          <p className="nav-heading">Household</p>
          <NavItem icon="⌂" label="Overview" active />
          <NavItem icon="◎" label="Profiles" />
          <NavItem icon="✚" label="Medications" />
          <NavItem icon="▤" label="Prescriptions" count={2} />
          <NavItem icon="◫" label="Inventory" />
          <p className="nav-heading">Records</p>
          <NavItem icon="▧" label="Documents" count={3} />
          <NavItem icon="⌁" label="Reports & sharing" />
          <NavItem icon="◌" label="Activity" />
        </nav>

        <div className="sidebar-bottom">
          <button className="server-card" type="button">
            <span className={`server-dot ${serverState}`} />
            <span>
              <strong>{serverState === "online" ? "Server online" : serverState === "checking" ? "Checking server" : "Server unavailable"}</strong>
              <small>Local household connection</small>
            </span>
          </button>
          <NavItem icon="⚙" label="Settings" />
        </div>
      </aside>

      <main>
        <header className="topbar">
          <div>
            <p className="eyebrow">Saturday, 1 August</p>
            <h1>Household overview</h1>
          </div>
          <div className="topbar-actions">
            <button className="icon-button" aria-label="Notifications" type="button">♢</button>
            <ProfileAvatar profile={profiles[0]} small />
          </div>
        </header>

        <section className="content">
          <div className="prealpha-banner" role="status">
            <span>Private pre-alpha</span>
            Synthetic demo records only. Scanned instructions never activate without review.
          </div>

          <section className="profile-strip" aria-label="Filter by profile">
            <button
              className={`profile-filter everyone ${selectedProfile === "Everyone" ? "selected" : ""}`}
              onClick={() => setSelectedProfile("Everyone")}
              type="button"
            >
              <span className="stacked-avatars" aria-hidden="true">
                {profiles.slice(0, 3).map((profile) => <ProfileAvatar profile={profile} small key={profile.name} />)}
              </span>
              <span><strong>Everyone</strong><small>Household</small></span>
            </button>
            {profiles.map((profile) => (
              <button
                className={`profile-filter ${selectedProfile === profile.name ? "selected" : ""}`}
                key={profile.name}
                onClick={() => setSelectedProfile(profile.name)}
                type="button"
              >
                <ProfileAvatar profile={profile} />
                <span><strong>{profile.name}</strong><small>{profile.role}</small></span>
              </button>
            ))}
            <button className="add-profile" type="button" aria-label="Add profile">＋</button>
          </section>

          <section className="metric-grid" aria-label="Household status">
            <article className="metric-card">
              <div className="metric-icon violet">✓</div>
              <div><span>Today</span><strong>5 of 7</strong><small>doses recorded</small></div>
              <div className="metric-progress"><i className="progress-71" /></div>
            </article>
            <article className="metric-card">
              <div className="metric-icon orange">!</div>
              <div><span>Needs attention</span><strong>2</strong><small>unresolved items</small></div>
              <button type="button">Review</button>
            </article>
            <article className="metric-card">
              <div className="metric-icon mint">▣</div>
              <div><span>Inventory</span><strong>1 low</strong><small>next run-out in 6 days</small></div>
              <button type="button">View stock</button>
            </article>
            <article className="metric-card">
              <div className="metric-icon blue">▤</div>
              <div><span>Review queue</span><strong>3 fields</strong><small>across 2 documents</small></div>
              <button type="button">Open review</button>
            </article>
          </section>

          <div className="dashboard-grid">
            <section className="panel schedule-panel">
              <div className="panel-heading">
                <div><p className="eyebrow">Next 24 hours</p><h2>Upcoming schedule</h2></div>
                <button type="button">View all</button>
              </div>
              <div className="timeline">
                <div className="timeline-row done">
                  <time>08:00</time><span className="timeline-dot">✓</span>
                  <div><strong>Example tablet</strong><small>Amma · 1 tablet · recorded at 08:03</small></div>
                  <span className="row-state">Taken</span>
                </div>
                <div className="timeline-row active">
                  <time>20:00</time><span className="timeline-dot" />
                  <div><strong>Example tablet</strong><small>Amma · 1 tablet</small></div>
                  <span className="row-state">In 2h</span>
                </div>
                <div className="timeline-row">
                  <time>21:30</time><span className="timeline-dot" />
                  <div><strong>Example supplement</strong><small>Varun · 1 capsule</small></div>
                  <span className="row-state">In 3h 30m</span>
                </div>
                <div className="timeline-row">
                  <time>Meal</time><span className="timeline-dot" />
                  <div><strong>Example liquid</strong><small>Achan · 5 mL · after breakfast</small></div>
                  <span className="row-state">Tomorrow</span>
                </div>
              </div>
            </section>

            <section className="panel attention-panel">
              <div className="panel-heading">
                <div><p className="eyebrow">Action required</p><h2>Attention</h2></div>
                <span className="attention-count">2</span>
              </div>
              <article className="attention-card urgent">
                <div className="attention-symbol">!</div>
                <div><strong>Dose still unresolved</strong><p>Amma · Example tablet · due 45 minutes ago</p><small>The member was re-alerted. Manager escalation is pending.</small></div>
                <button type="button">Resolve</button>
              </article>
              <article className="attention-card">
                <div className="attention-symbol">▤</div>
                <div><strong>Prescription needs review</strong><p>3 uncertain fields in a scanned document</p><small>Nothing has been added to the active schedule.</small></div>
                <button type="button">Review fields</button>
              </article>
            </section>
          </div>

          <section className="panel medication-panel">
            <div className="panel-heading">
              <div><p className="eyebrow">Recorded stock</p><h2>Medication inventory</h2></div>
              <button className="primary-button" type="button">＋ Add stock</button>
            </div>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Medication</th><th>Profile</th><th>Schedule</th><th>Remaining</th><th>Forecast</th><th>Next</th></tr></thead>
                <tbody>
                  {visibleMedicines.map((medicine) => (
                    <tr key={medicine.name}>
                      <td><strong>{medicine.name}</strong><small>{medicine.detail}</small></td>
                      <td>{medicine.profile}</td>
                      <td>{medicine.schedule}</td>
                      <td>{medicine.remaining}</td>
                      <td><StatusPill days={medicine.daysRemaining} /></td>
                      <td>{medicine.next}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {visibleMedicines.length === 0 && <p className="empty-state">No demo medicines for this profile.</p>}
            </div>
          </section>
        </section>
      </main>
    </div>
  );
}
