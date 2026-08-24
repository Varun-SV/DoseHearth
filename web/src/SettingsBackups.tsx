import { useCallback, useEffect, useState, type FormEvent } from "react";

import {
  ApiError,
  api,
  type BackupRun,
  type BackupSettings,
  type OperationalAlert,
  type ServerStatus,
} from "./api";
import { Fact, FactGrid, SectionHeader, SettingsCard } from "./SettingsPrimitives";

type Draft = {
  enabled: boolean;
  intervalHours: string;
  retentionCount: string;
  localDirectory: string;
  passphrase: string;
  webdavEnabled: boolean;
  webdavUrl: string;
  webdavUsername: string;
  webdavPassword: string;
  s3Enabled: boolean;
  s3Endpoint: string;
  s3Bucket: string;
  s3Prefix: string;
  s3Region: string;
  s3AccessKey: string;
  s3SecretKey: string;
};

function draftOf(settings: BackupSettings): Draft {
  return {
    enabled: settings.enabled,
    intervalHours: String(settings.interval_hours),
    retentionCount: String(settings.retention_count),
    localDirectory: settings.local_directory,
    passphrase: "",
    webdavEnabled: settings.webdav_enabled,
    webdavUrl: settings.webdav_url ?? "",
    webdavUsername: settings.webdav_username ?? "",
    webdavPassword: "",
    s3Enabled: settings.s3_enabled,
    s3Endpoint: settings.s3_endpoint ?? "",
    s3Bucket: settings.s3_bucket ?? "",
    s3Prefix: settings.s3_prefix,
    s3Region: settings.s3_region,
    s3AccessKey: "",
    s3SecretKey: "",
  };
}

function messageOf(caught: unknown): string {
  if (caught instanceof ApiError || caught instanceof Error) return caught.message;
  return "Backup operation failed.";
}

function dateTime(value: string | null): string {
  return value ? new Date(value).toLocaleString() : "Never";
}

function fileSize(bytes: number | null): string {
  if (bytes == null) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

export function BackupsPanel({ status }: { status: ServerStatus }) {
  const [settings, setSettings] = useState<BackupSettings | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [runs, setRuns] = useState<BackupRun[]>([]);
  const [alerts, setAlerts] = useState<OperationalAlert[]>([]);
  const [busy, setBusy] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [nextSettings, nextRuns, nextAlerts] = await Promise.all([
      api.backupSettings(),
      api.backupRuns(),
      api.operationalAlerts(),
    ]);
    setSettings(nextSettings);
    setDraft(draftOf(nextSettings));
    setRuns(nextRuns);
    setAlerts(nextAlerts);
  }, []);

  useEffect(() => {
    let cancelled = false;
    void load().catch((caught) => {
      if (!cancelled) setError(messageOf(caught));
    });
    return () => { cancelled = true; };
  }, [load]);

  function update(values: Partial<Draft>) {
    setDraft((current) => current == null ? current : { ...current, ...values });
    setNotice(null);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!draft || !settings) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const next = await api.saveBackupSettings({
        enabled: draft.enabled,
        interval_hours: Number.parseInt(draft.intervalHours, 10),
        retention_count: Number.parseInt(draft.retentionCount, 10),
        local_directory: draft.localDirectory.trim() || null,
        ...(draft.passphrase ? { encryption_passphrase: draft.passphrase } : {}),
        webdav_enabled: draft.webdavEnabled,
        webdav_url: draft.webdavUrl.trim() || null,
        webdav_username: draft.webdavUsername.trim() || null,
        ...(draft.webdavPassword ? { webdav_password: draft.webdavPassword } : {}),
        s3_enabled: draft.s3Enabled,
        s3_endpoint: draft.s3Endpoint.trim() || null,
        s3_bucket: draft.s3Bucket.trim() || null,
        s3_prefix: draft.s3Prefix.trim() || "dosehearth",
        s3_region: draft.s3Region.trim() || "us-east-1",
        ...(draft.s3AccessKey && draft.s3SecretKey
          ? { s3_access_key: draft.s3AccessKey, s3_secret_key: draft.s3SecretKey }
          : {}),
      });
      setSettings(next);
      setDraft(draftOf(next));
      setNotice("Backup settings saved.");
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  async function runNow() {
    setRunning(true);
    setError(null);
    setNotice("Creating an encrypted backup and testing a disposable restore…");
    try {
      const run = await api.runBackup();
      setRuns((current) => [run, ...current.filter((item) => item.id !== run.id)]);
      setNotice(
        run.status === "succeeded"
          ? "Backup completed and its restore was verified."
          : `Backup did not complete: ${run.error_detail ?? run.error_code ?? run.status}`,
      );
      setAlerts(await api.operationalAlerts());
    } catch (caught) {
      setError(messageOf(caught));
      setNotice(null);
    } finally {
      setRunning(false);
    }
  }

  async function acknowledge(alertId: string) {
    try {
      const next = await api.acknowledgeOperationalAlert(alertId);
      setAlerts((current) => current.map((item) => item.id === next.id ? next : item));
    } catch (caught) {
      setError(messageOf(caught));
    }
  }

  if (!settings || !draft) {
    return <div className="set-section"><p className="set-loading">{error ?? "Loading backup health…"}</p></div>;
  }

  const latestVerified = runs.find((run) => run.restore_verified_at != null);
  const passphraseRequired = draft.enabled && !settings.passphrase_configured;
  const webdavCredentialRequired = draft.webdavEnabled &&
    !settings.webdav_password_configured && !draft.webdavPassword;
  const s3CredentialRequired = draft.s3Enabled &&
    !settings.s3_credentials_configured && !(draft.s3AccessKey && draft.s3SecretKey);

  return (
    <form className="set-section" onSubmit={(event) => void save(event)}>
      <SectionHeader
        kicker="Durability"
        title="Backups & Storage"
        capability="configurable"
        description="Encrypted exports, scheduled destinations, restore verification, and visible backup health."
      />

      <SettingsCard title="Backup health" capability="read-only">
        <FactGrid>
          <Fact label="Database backend" value={status.runtime.database_backend} />
          <Fact label="Last backup" value={dateTime(settings.last_run_at)} />
          <Fact
            label="Last verified restore"
            value={dateTime(latestVerified?.restore_verified_at ?? null)}
            warn={!latestVerified}
          />
          <Fact label="Next scheduled run" value={dateTime(settings.next_run_at)} />
        </FactGrid>
        {!settings.deployment_supported && (
          <p className="set-alert warning" role="status">
            Multi-household backup is installation-scoped. Configure and run it with the
            operator command so one household manager cannot export another tenant.
          </p>
        )}
      </SettingsCard>

      <SettingsCard
        title="Encrypted scheduled backup"
        capability="configurable"
        description="Every completed run is decrypted into a disposable database and checked before it is marked successful."
      >
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={draft.enabled}
            disabled={!settings.deployment_supported}
            onChange={(event) => update({ enabled: event.target.checked })}
          />
          <span>Enable scheduled verified backups</span>
        </label>
        <div className="set-form-grid">
          <label>Run every (hours)
            <input type="number" min="1" max="744" value={draft.intervalHours} onChange={(event) => update({ intervalHours: event.target.value })} />
          </label>
          <label>Retained local backups
            <input type="number" min="1" max="1000" value={draft.retentionCount} onChange={(event) => update({ retentionCount: event.target.value })} />
          </label>
          <label className="set-form-wide">Local destination
            <input value={draft.localDirectory} onChange={(event) => update({ localDirectory: event.target.value })} />
          </label>
          <label className="set-form-wide">Recovery passphrase
            <input
              type="password"
              value={draft.passphrase}
              onChange={(event) => update({ passphrase: event.target.value })}
              autoComplete="new-password"
              minLength={16}
              required={passphraseRequired}
              placeholder={settings.passphrase_configured ? "Stored encrypted — enter only to replace" : "At least 16 characters"}
            />
          </label>
        </div>
        <p className="set-alert warning" role="status">
          Keep the recovery passphrase outside this server. A backup cannot be restored without
          it. The browser never reveals a stored passphrase.
        </p>
      </SettingsCard>

      <SettingsCard title="WebDAV destination" capability="configurable">
        <label className="checkbox-row"><input type="checkbox" checked={draft.webdavEnabled} onChange={(event) => update({ webdavEnabled: event.target.checked })} /><span>Copy verified backups to WebDAV</span></label>
        <div className="set-form-grid">
          <label className="set-form-wide">HTTPS WebDAV URL<input type="url" value={draft.webdavUrl} onChange={(event) => update({ webdavUrl: event.target.value })} disabled={!draft.webdavEnabled} required={draft.webdavEnabled} /></label>
          <label>Username<input value={draft.webdavUsername} onChange={(event) => update({ webdavUsername: event.target.value })} disabled={!draft.webdavEnabled} autoComplete="username" /></label>
          <label>Password<input type="password" value={draft.webdavPassword} onChange={(event) => update({ webdavPassword: event.target.value })} disabled={!draft.webdavEnabled} required={webdavCredentialRequired} autoComplete="new-password" placeholder={settings.webdav_password_configured ? "Stored — enter to replace" : "Required"} /></label>
        </div>
      </SettingsCard>

      <SettingsCard title="S3-compatible destination" capability="configurable">
        <label className="checkbox-row"><input type="checkbox" checked={draft.s3Enabled} onChange={(event) => update({ s3Enabled: event.target.checked })} /><span>Copy verified backups to S3-compatible storage</span></label>
        <div className="set-form-grid">
          <label className="set-form-wide">HTTPS endpoint<input type="url" value={draft.s3Endpoint} onChange={(event) => update({ s3Endpoint: event.target.value })} disabled={!draft.s3Enabled} required={draft.s3Enabled} /></label>
          <label>Bucket<input value={draft.s3Bucket} onChange={(event) => update({ s3Bucket: event.target.value })} disabled={!draft.s3Enabled} required={draft.s3Enabled} /></label>
          <label>Prefix<input value={draft.s3Prefix} onChange={(event) => update({ s3Prefix: event.target.value })} disabled={!draft.s3Enabled} /></label>
          <label>Region<input value={draft.s3Region} onChange={(event) => update({ s3Region: event.target.value })} disabled={!draft.s3Enabled} /></label>
          <label>Access key<input value={draft.s3AccessKey} onChange={(event) => update({ s3AccessKey: event.target.value })} disabled={!draft.s3Enabled} required={s3CredentialRequired} autoComplete="off" placeholder={settings.s3_credentials_configured ? "Stored — enter both to replace" : "Required"} /></label>
          <label>Secret key<input type="password" value={draft.s3SecretKey} onChange={(event) => update({ s3SecretKey: event.target.value })} disabled={!draft.s3Enabled} required={s3CredentialRequired} autoComplete="new-password" placeholder={settings.s3_credentials_configured ? "Stored — enter both to replace" : "Required"} /></label>
        </div>
      </SettingsCard>

      {alerts.length > 0 && (
        <SettingsCard title="Backup Attention" capability="read-only">
          <ul className="set-delivery-list">
            {alerts.map((alert) => (
              <li key={alert.id}>
                <strong>{alert.status}</strong>
                <span>{alert.summary}</span>
                <small>{dateTime(alert.updated_at)}</small>
                {alert.status === "open" && <button className="set-button quiet" type="button" onClick={() => void acknowledge(alert.id)}>Acknowledge</button>}
              </li>
            ))}
          </ul>
        </SettingsCard>
      )}

      <SettingsCard
        title="Verified backup runs"
        capability="read-only"
        description="A download is offered only for a successful locally retained artifact. Restore is an explicit native/operator command."
      >
        <div className="set-actions">
          <button className="set-button" type="button" disabled={running || !settings.deployment_supported} onClick={() => void runNow()}>
            {running ? "Backing up and verifying…" : "Run and verify now"}
          </button>
        </div>
        {runs.length === 0 ? <p className="set-prose">No backup has run yet.</p> : (
          <ul className="set-delivery-list">
            {runs.slice(0, 20).map((run) => (
              <li key={run.id}>
                <strong>{run.status}</strong>
                <span>{run.backup_name ?? run.kind} · {fileSize(run.size_bytes)}</span>
                <small>
                  {dateTime(run.started_at)} · restore {run.restore_verified_at ? `verified ${dateTime(run.restore_verified_at)}` : "not verified"}
                  {run.error_detail ? ` · ${run.error_detail}` : ""}
                </small>
                {run.status === "succeeded" && run.backup_name && (
                  <a className="set-button quiet" href={api.backupDownloadUrl(run.id)}>Download</a>
                )}
              </li>
            ))}
          </ul>
        )}
      </SettingsCard>

      {error && <p className="set-alert error" role="alert">{error}</p>}
      {notice && <p className="set-alert" role="status">{notice}</p>}
      <div className="set-actions">
        <button className="set-button primary" type="submit" disabled={busy || !settings.deployment_supported}>
          {busy ? "Saving…" : "Save backup settings"}
        </button>
      </div>
    </form>
  );
}
