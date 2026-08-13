/**
 * The read-only and informational settings sections.
 *
 * Everything rendered here comes from GET /api/v1/system/server-status, which
 * reports live server state. Where a value is genuinely configurable but not
 * from a browser — host networking above all — the section says who owns it
 * and shows the actual command, rather than offering a control that would not
 * work or, worse, one that would quietly widen a host security boundary.
 */

import type { ServerStatus } from "./api";
import {
  Fact,
  FactGrid,
  HostInstruction,
  NotImplementedNote,
  SectionHeader,
  SettingsCard,
} from "./SettingsPrimitives";
import {
  describeListenPolicy,
  describeTls,
  formatHours,
  formatMinutes,
  isNetworkExposed,
  reachableEndpoint,
} from "./settingsFormat";

function formatDate(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? "—"
    : date.toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
}

function yesNo(value: boolean): string {
  return value ? "Yes" : "No";
}

export function GeneralSection({ status }: { status: ServerStatus }) {
  const { household, runtime } = status;
  return (
    <div className="set-section">
      <SectionHeader
        kicker="Overview"
        title="General"
        description="What this DoseHearth server is, and the defaults new profiles inherit."
      />

      <SettingsCard
        title="Household identity"
        capability="read-only"
        description="Set when the household was first configured."
      >
        <FactGrid>
          <Fact label="Household name" value={household.name} />
          <Fact
            label="Default timezone"
            value={household.default_timezone}
            hint="Applied to new profiles that do not set their own."
          />
          <Fact label="Default locale" value={household.default_locale} />
          <Fact label="Configured on" value={formatDate(household.created_at)} />
        </FactGrid>
        <NotImplementedNote>
          Renaming a household, or changing its default timezone or locale after setup, is not
          implemented. A profile's own timezone can be set when the profile is created.
        </NotImplementedNote>
      </SettingsCard>

      <SettingsCard
        title="Deployment"
        capability="read-only"
        description="How this server is packaged and run."
      >
        <FactGrid>
          <Fact label="DoseHearth version" value={runtime.version} />
          <Fact label="Deployment mode" value={runtime.deployment_mode.replace(/_/g, " ")} />
          <Fact
            label="Runtime"
            value={runtime.packaged_runtime ? "Native packaged server" : "Python environment"}
          />
          <Fact
            label="Serves the web UI"
            value={yesNo(runtime.serves_web_ui)}
            hint={
              runtime.serves_web_ui
                ? "This process serves the administration UI directly."
                : "The UI is served separately, for example by nginx."
            }
          />
        </FactGrid>
      </SettingsCard>

      <SettingsCard title="Scope of this product" tone="muted">
        <p className="set-prose">
          DoseHearth keeps administrative medication records, schedules, and inventory for one
          household. It does not give medical advice, check interactions, or change a dosage.
          Reviewed source material and deterministic medication rules remain authoritative.
        </p>
      </SettingsCard>
    </div>
  );
}

export function ServerNetworkSection({ status }: { status: ServerStatus }) {
  const { network, runtime } = status;
  const tls = describeTls(network);
  const endpoint = reachableEndpoint(network);
  const exposed = isNetworkExposed(network);

  return (
    <div className="set-section">
      <SectionHeader
        kicker="Host"
        title="Server & Network"
        capability="read-only"
        description="Where this server listens and how family devices reach it. This policy is owned by the host administrator, not by a browser session."
      />

      {!network.available && (
        <SettingsCard title="Host networking is not managed here" tone="muted">
          <p className="set-prose">{network.unavailable_reason}</p>
        </SettingsCard>
      )}

      {network.available && (
        <>
          {exposed && (
            <div className="set-consequence standalone" role="status">
              <strong>This server accepts connections from the network.</strong>
              <p>
                {describeListenPolicy(network)}. Reachability is not authentication — every
                request still needs a valid sign-in, and profile authorization still applies.
                {!network.tls_enabled &&
                  " Traffic is not encrypted, so use HTTPS (native TLS or a trusted reverse proxy) for any access beyond a trusted local network."}
              </p>
            </div>
          )}

          <SettingsCard
            title="Listening policy"
            capability="read-only"
            description="The socket this server opens on the host."
          >
            <FactGrid>
              <Fact label="Policy" value={describeListenPolicy(network)} />
              <Fact label="Effective bind address" value={network.effective_host ?? "—"} />
              <Fact label="Port" value={network.port ?? "—"} />
              <Fact
                label="Transport encryption (TLS)"
                value={tls.label}
                warn={tls.warn}
                hint={
                  network.tls_certificate_configured || network.tls_private_key_configured
                    ? "A certificate and private key are configured on the host. Their file paths are deliberately not exposed to the browser."
                    : undefined
                }
              />
            </FactGrid>
          </SettingsCard>

          <SettingsCard
            title="Reachable endpoint"
            capability="read-only"
            description="What family devices should be pointed at."
          >
            <FactGrid>
              <Fact
                label="Family-device endpoint"
                value={endpoint ? <code>{endpoint}</code> : "Not advertised"}
                hint={
                  endpoint
                    ? "An advertised URL, when configured, takes precedence because DNS or a reverse proxy may intentionally differ from the socket."
                    : network.listen_mode === "local"
                      ? "This server is loopback-only, so another family device cannot reach it. Change the host network policy first, or use an advertised URL backed by a reachable reverse proxy."
                      : "There is no single remote URL to invent for this bind. Use an appropriate detected host address below, or configure an advertised URL on the host."
                }
              />
              <Fact
                label="Advertised URL"
                value={network.advertised_url ? <code>{network.advertised_url}</code> : "Not set"}
                hint={
                  network.advertised_url
                    ? undefined
                    : "Without one, the endpoint is derived from the bind address and port."
                }
              />
            </FactGrid>
            {network.detected_addresses.length > 0 && (
              <>
                <p className="set-subhead">Addresses detected on this host</p>
                <ul className="set-address-list">
                  {network.detected_addresses.map((address) => (
                    <li key={address}>
                      <code>{address}</code>
                    </li>
                  ))}
                </ul>
                <p className="set-fact-hint">
                  Best-effort discovery, including VPN adapters. An address appearing here does
                  not mean the server is currently reachable on it — routing and firewall rules
                  remain explicit host configuration that DoseHearth never changes on its own.
                </p>
              </>
            )}
          </SettingsCard>
        </>
      )}

      <SettingsCard title="Changing the network policy" tone="warn">
        <p className="set-prose">
          Moving the listening socket off loopback, or pointing TLS at new key material, is a
          host security decision. It requires administrator access to the machine, so DoseHearth
          deliberately provides no way to change it from a signed-in browser session — a manager
          account is not the same trust level as a host administrator.
        </p>
        {network.managed_by === "host_administrator" ? (
          <>
            <HostInstruction title="On Linux and macOS native installs, as an administrator:">
              <p className="set-prose">
                <code>network set</code> patches the stored policy: values you omit are preserved,
                so changing only the listen mode cannot silently reset an existing port,
                advertised URL, or TLS certificate/key pair. Destructive removal requires
                <code> --clear-advertised-url</code> or <code> --clear-tls</code> explicitly.
              </p>
              <pre className="set-code">
                <code>
                  {"sudo dosehearth network show\n"}
                  {"dosehearth network url\n"}
                  {"sudo dosehearth network set --listen-mode local\n"}
                  {"sudo dosehearth network set --listen-mode all --advertised-url https://home.example\n"}
                  {"sudo dosehearth network set --listen-mode address --listen-address 192.168.1.50"}
                </code>
              </pre>
            </HostInstruction>
            <HostInstruction title="On Windows native installs:">
              <p className="set-prose">
                Use the DoseHearth controller in the notification area (<em>Show hidden icons</em>).
                It shows service status, lists active adapters, and saves host settings through a
                UAC-elevated helper before restarting the Windows service.
              </p>
            </HostInstruction>
          </>
        ) : (
          <HostInstruction title="This deployment owns networking outside the native server:">
            <p className="set-prose">
              Do not run <code>dosehearth network</code> commands for this deployment. Change the
              listening/public URL and TLS policy in the surrounding deployment instead. For the
              shipped Docker Compose route, that means the Compose/Caddy configuration (including
              the gateway host in <code>.env</code>) and then recreating the affected services. For
              another reverse proxy or service manager, change that layer's configuration.
            </p>
          </HostInstruction>
        )}
        <p className="set-fact-hint">
          The server must be restarted for a changed listening policy to take effect. DoseHearth
          does not open host firewall rules.
        </p>
      </SettingsCard>

      <SettingsCard
        title="Browser origins"
        capability="read-only"
        description="Origins permitted to call this API from a browser (CORS)."
      >
        <ul className="set-address-list">
          {runtime.allowed_origins.map((origin) => (
            <li key={origin}>
              <code>{origin}</code>
            </li>
          ))}
        </ul>
        <p className="set-fact-hint">
          Set with <code>DOSEHEARTH_ALLOWED_ORIGINS</code> on the host process.
        </p>
      </SettingsCard>
    </div>
  );
}

export function HouseholdSection({
  status,
  onOpenPeople,
}: {
  status: ServerStatus;
  onOpenPeople: () => void;
}) {
  const { household } = status;
  return (
    <div className="set-section">
      <SectionHeader
        kicker="Records"
        title="Household"
        description="People, pets, and the medication records this server holds."
      />

      <SettingsCard
        title="What this household contains"
        capability="read-only"
        description="Live counts from the household records."
      >
        <FactGrid>
          <Fact
            label="People and pets"
            value={`${household.active_profile_count} active`}
            hint={
              household.profile_count !== household.active_profile_count
                ? `${household.profile_count - household.active_profile_count} archived, with history retained.`
                : "Profiles are medication records and do not require a sign-in account."
            }
          />
          <Fact label="Medications" value={household.medication_count} />
          <Fact label="Active regimens" value={household.active_regimen_count} />
        </FactGrid>
      </SettingsCard>

      <SettingsCard
        title="Managing people and access"
        capability="configurable"
        description="Profiles, sign-in accounts, and per-profile authorization."
      >
        <p className="set-prose">
          Adding a person or pet, creating sign-in accounts, linking an account to its own
          profile, and granting caregivers access to specific profiles are all managed together
          in People and security.
        </p>
        <div className="set-actions">
          <button className="set-button primary" type="button" onClick={onOpenPeople}>
            Open People and security
          </button>
        </div>
      </SettingsCard>
    </div>
  );
}

export function SecuritySection({
  status,
  onOpenPeople,
}: {
  status: ServerStatus;
  onOpenPeople: () => void;
}) {
  const { security, network } = status;
  const unencryptedOnNetwork = isNetworkExposed(network) && !security.transport_encrypted;

  return (
    <div className="set-section">
      <SectionHeader
        kicker="Protection"
        title="Security"
        capability="read-only"
        description="The authentication policy this server is enforcing right now."
      />

      {unencryptedOnNetwork && (
        <div className="set-consequence standalone" role="status">
          <strong>Sign-in traffic is not encrypted.</strong>
          <p>
            This server accepts connections from the network without TLS, so passwords and
            session tokens cross it in the clear. Configure native HTTPS or put a trusted
            reverse proxy in front before using it beyond a trusted local network.
          </p>
        </div>
      )}

      <SettingsCard
        title="Sessions"
        capability="read-only"
        description="How long a successful sign-in stays valid."
      >
        <FactGrid>
          <Fact
            label="Session lifetime"
            value={formatHours(security.session_lifetime_hours)}
            hint="Set with DOSEHEARTH_SESSION_HOURS on the host process."
          />
          <Fact
            label="Transport encryption"
            value={security.transport_encrypted ? "TLS enabled" : "Not encrypted by this server"}
            warn={unencryptedOnNetwork}
          />
        </FactGrid>
      </SettingsCard>

      <SettingsCard
        title="Sign-in protection"
        capability="read-only"
        description="Brute-force limits, counted in the database so a restart cannot reset them."
      >
        <FactGrid>
          <Fact
            label="Attempts per login name"
            value={security.login_max_attempts_per_account}
            hint="Protects one account from a password-guessing run."
          />
          <Fact
            label="Attempts per client address"
            value={security.login_max_attempts_per_address}
            hint="Protects the household from one password sprayed across many names."
          />
          <Fact label="Counting window" value={formatMinutes(security.login_window_minutes)} />
          <Fact
            label="Password storage"
            value={security.password_hash_algorithm}
            hint="Passwords are stored only as a slow one-way hash, never recoverable."
          />
        </FactGrid>
      </SettingsCard>

      <SettingsCard
        title="Accounts, devices, and activity"
        capability="configurable"
        description="Signed-in devices, password changes, and the security audit trail."
      >
        <p className="set-prose">
          Revoking a device session, changing your password, disabling an account, and reviewing
          mandatory security audit events are managed in People and security.
        </p>
        <div className="set-actions">
          <button className="set-button primary" type="button" onClick={onOpenPeople}>
            Open People and security
          </button>
        </div>
      </SettingsCard>
    </div>
  );
}

export function BackupsSection({ status }: { status: ServerStatus }) {
  const { runtime } = status;
  return (
    <div className="set-section">
      <SectionHeader
        kicker="Durability"
        title="Backups & Storage"
        capability="planned"
        description="Where household data lives, and what DoseHearth does not yet do for you."
      />

      <SettingsCard
        title="Storage"
        capability="read-only"
        description="The database backing this household."
      >
        <FactGrid>
          <Fact
            label="Database backend"
            value={runtime.database_backend}
            hint={
              runtime.database_backend === "sqlite"
                ? "A single embedded database file inside the installed data directory."
                : "An external database server configured on the host."
            }
          />
          <Fact
            label="Schema migrations"
            value={runtime.auto_migrate ? "Applied automatically on start" : "Applied by an operator"}
            hint={
              runtime.auto_migrate
                ? "A household server has no database administrator, so it migrates itself on boot."
                : "DOSEHEARTH_AUTO_MIGRATE is false. The server still refuses to start against a stale schema."
            }
          />
        </FactGrid>
        <p className="set-fact-hint">
          The data directory path is host configuration and is deliberately not exposed to the
          browser. Native installers retain it across package removal and upgrades.
        </p>
      </SettingsCard>

      <SettingsCard
        title="Automated backup and restore"
        capability="planned"
        description="Not implemented — there is nothing to switch on here yet."
      >
        <p className="set-prose">
          DoseHearth does not yet schedule backups, verify a restore, or export household data
          from this UI. No control on this page performs a backup, and none is shown as though
          it did.
        </p>
        <NotImplementedNote>
          Until the automated workflow exists, use a backup procedure appropriate to the live
          database backend and test a restore before relying on it.
        </NotImplementedNote>
        {runtime.database_backend === "postgresql" ? (
          <HostInstruction title="Manual PostgreSQL backup:">
            <p className="set-prose">
              Household database records live in PostgreSQL, not in the native application data
              directory. If this is the shipped Compose deployment, run the following from the
              Compose project directory; it uses the database identity already configured inside
              the PostgreSQL container:
            </p>
            <pre className="set-code">
              <code>
                {"docker compose exec -T postgres sh -c 'pg_dump -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" --format=custom' > dosehearth-postgres.dump"}
              </code>
            </pre>
            <p className="set-fact-hint">
              If PostgreSQL is hosted externally instead, use that server or provider's supported
              <code> pg_dump</code>, snapshot, or backup workflow rather than this Compose command.
              Store the result securely, back up operator-owned configuration separately, and test
              a restore into a disposable database before treating the backup as usable.
            </p>
          </HostInstruction>
        ) : runtime.database_backend === "sqlite" ? (
          <HostInstruction title="Manual backup for this SQLite/native backend:">
            <p className="set-prose">
              Stop the DoseHearth service, copy the retained installed data directory with the
              host's own backup tooling, restart the service, and verify restoration using a
              separate test location before relying on the backup.
            </p>
          </HostInstruction>
        ) : (
          <HostInstruction title={`Manual backup for ${runtime.database_backend}:`}>
            <p className="set-prose">
              Use that database engine's supported consistent backup/export procedure. Do not
              assume that copying the native DoseHearth data directory captures an external
              database, and verify a restore independently.
            </p>
          </HostInstruction>
        )}
      </SettingsCard>
    </div>
  );
}

export function IntegrationsSection({
  status,
  onOpenAi,
}: {
  status: ServerStatus;
  onOpenAi: () => void;
}) {
  const { household } = status;
  return (
    <div className="set-section">
      <SectionHeader
        kicker="Outbound"
        title="Notifications & Integrations"
        description="Everything that could send data or alerts outside this server."
      />

      <SettingsCard
        title="AI provider"
        capability="configurable"
        description="The one integration that is implemented and configurable today."
      >
        <p className="set-prose">
          An OpenAI-compatible endpoint can be configured for future document intelligence. It
          is the only outbound integration DoseHearth currently supports.
        </p>
        <div className="set-actions">
          <button className="set-button primary" type="button" onClick={onOpenAi}>
            Open AI & Document Intelligence
          </button>
        </div>
      </SettingsCard>

      <SettingsCard
        title="Push notification relay"
        capability="planned"
        description="Not implemented — reminders are not delivered off-device by this server."
      >
        <FactGrid>
          <Fact
            label="Relay state"
            value={
              household.push_relay_enabled
                ? "Preference recorded: enabled"
                : "Preference recorded: disabled"
            }
            hint="This stored preference has no delivery effect yet because the push relay itself is not implemented."
          />
        </FactGrid>
        <NotImplementedNote>
          There is no relay to configure yet, so no toggle is offered. The mobile app handles its
          own local reminders on the device.
        </NotImplementedNote>
      </SettingsCard>

      <SettingsCard
        title="Caregiver escalation"
        capability="planned"
        description="Not implemented — a missed dose does not notify anyone else."
      >
        <p className="set-prose">
          Escalating an overdue or missed dose to another household member is planned work.
          Nothing on this server currently watches for it or sends an alert.
        </p>
      </SettingsCard>

      <SettingsCard
        title="Email and webhooks"
        capability="planned"
        description="Not implemented."
      >
        <p className="set-prose">
          DoseHearth has no outbound email, SMTP configuration, or webhook delivery. No
          credentials for such services are stored.
        </p>
      </SettingsCard>
    </div>
  );
}

export function AboutSection({ status }: { status: ServerStatus }) {
  const { runtime, network } = status;
  return (
    <div className="set-section">
      <SectionHeader
        kicker="Diagnostics"
        title="About & Diagnostics"
        capability="read-only"
        description="Version and environment details worth quoting in a bug report."
      />

      <SettingsCard title="Build" capability="read-only">
        <FactGrid>
          <Fact label="DoseHearth version" value={runtime.version} />
          <Fact label="Platform" value={runtime.platform} />
          <Fact label="Architecture" value={runtime.architecture} />
          <Fact label="Python runtime" value={runtime.python_version} />
          <Fact
            label="Packaged runtime"
            value={yesNo(runtime.packaged_runtime)}
            hint={
              runtime.packaged_runtime
                ? "Running from a native installer build."
                : "Running from a Python environment."
            }
          />
          <Fact label="Database backend" value={runtime.database_backend} />
        </FactGrid>
      </SettingsCard>

      <SettingsCard
        title="Implemented capabilities"
        capability="read-only"
        description="What this server actually does today."
      >
        <ul className="set-capability-list">
          <li>Household setup, authentication, and session management</li>
          <li>Profiles, medication catalogue, and per-profile authorization</li>
          <li>Regimens with explicit supersession, fixed-interval and PRN schedules</li>
          <li>Timezone and DST resolution</li>
          <li>Dose logging with offline idempotency</li>
          <li>Inventory lots, an explicit transaction ledger, and run-out forecasting</li>
          <li>Manager-controlled AI provider configuration</li>
          <li>
            Host network policy and, on Windows, a notification-area controller
            {network.available ? "" : " (managed by the surrounding deployment here)"}
          </li>
        </ul>
      </SettingsCard>

      <SettingsCard
        title="Not implemented"
        capability="planned"
        description="Known gaps, stated so this page is not mistaken for a complete feature set."
      >
        <ul className="set-capability-list muted">
          <li>Document capture and OCR extraction</li>
          <li>Push notification relay</li>
          <li>Caregiver escalation workflow</li>
          <li>Automated backup and verified restore</li>
          <li>Changing household name, default timezone, or locale after setup</li>
          <li>Changing host network policy from this browser (host administrator only)</li>
        </ul>
      </SettingsCard>

      <SettingsCard title="Medical scope" tone="warn">
        <p className="set-prose">
          DoseHearth is administrative software. It records what a household enters and what it
          logs. It does not give medical advice, check interactions, warn about contraindications,
          or change a dosage. Every number it shows traces back to the household's own data.
        </p>
      </SettingsCard>
    </div>
  );
}
