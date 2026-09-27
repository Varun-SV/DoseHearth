import { useEffect, useState, type FormEvent } from "react";

import {
  ApiError,
  api,
  type NotificationDelivery,
  type NotificationSettings,
} from "./api";
import { SettingsCard } from "./SettingsPrimitives";

type Draft = {
  relayMode: NotificationSettings["relay_mode"];
  relayUrl: string;
  relayToken: string;
  clearRelayToken: boolean;
  smtpEnabled: boolean;
  smtpHost: string;
  smtpPort: string;
  smtpSecurity: NotificationSettings["smtp_security"];
  smtpUsername: string;
  smtpPassword: string;
  clearSmtpPassword: boolean;
  smtpFromAddress: string;
  smtpRecipients: string;
  webhookEnabled: boolean;
  webhookUrl: string;
  webhookSecret: string;
  clearWebhookSecret: boolean;
};

function draftOf(settings: NotificationSettings): Draft {
  return {
    relayMode: settings.relay_mode,
    relayUrl: settings.relay_url ?? "",
    relayToken: "",
    clearRelayToken: false,
    smtpEnabled: settings.smtp_enabled,
    smtpHost: settings.smtp_host ?? "",
    smtpPort: String(settings.smtp_port),
    smtpSecurity: settings.smtp_security,
    smtpUsername: settings.smtp_username ?? "",
    smtpPassword: "",
    clearSmtpPassword: false,
    smtpFromAddress: settings.smtp_from_address ?? "",
    smtpRecipients: settings.smtp_recipients.join(", "),
    webhookEnabled: settings.webhook_enabled,
    webhookUrl: settings.webhook_url ?? "",
    webhookSecret: "",
    clearWebhookSecret: false,
  };
}

function messageOf(error: unknown): string {
  if (error instanceof ApiError || error instanceof Error) return error.message;
  return "Notification settings could not be updated.";
}

export function NotificationSettingsPanel() {
  const [settings, setSettings] = useState<NotificationSettings | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [deliveries, setDeliveries] = useState<NotificationDelivery[]>([]);
  const [busy, setBusy] = useState(false);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void Promise.all([api.notificationSettings(), api.notificationDeliveries(20)])
      .then(([nextSettings, nextDeliveries]) => {
        if (cancelled) return;
        setSettings(nextSettings);
        setDraft(draftOf(nextSettings));
        setDeliveries(nextDeliveries);
      })
      .catch((caught) => {
        if (!cancelled) setError(messageOf(caught));
      });
    return () => { cancelled = true; };
  }, []);

  function update(values: Partial<Draft>) {
    setDraft((current) => current == null ? current : { ...current, ...values });
    setSaved(false);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (draft == null) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const next = await api.saveNotificationSettings({
        relay_mode: draft.relayMode,
        relay_url: draft.relayUrl.trim() || null,
        ...(draft.relayToken.trim() ? { relay_token: draft.relayToken.trim() } : {}),
        clear_relay_token: draft.clearRelayToken,
        smtp_enabled: draft.smtpEnabled,
        smtp_host: draft.smtpHost.trim() || null,
        smtp_port: Number.parseInt(draft.smtpPort, 10),
        smtp_security: draft.smtpSecurity,
        smtp_username: draft.smtpUsername.trim() || null,
        ...(draft.smtpPassword ? { smtp_password: draft.smtpPassword } : {}),
        clear_smtp_password: draft.clearSmtpPassword,
        smtp_from_address: draft.smtpFromAddress.trim() || null,
        smtp_recipients: draft.smtpRecipients.split(",").map((item) => item.trim()).filter(Boolean),
        webhook_enabled: draft.webhookEnabled,
        webhook_url: draft.webhookUrl.trim() || null,
        ...(draft.webhookSecret ? { webhook_secret: draft.webhookSecret } : {}),
        clear_webhook_secret: draft.clearWebhookSecret,
      });
      setSettings(next);
      setDraft(draftOf(next));
      setSaved(true);
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  async function retryDelivery(deliveryId: string) {
    setRetryingId(deliveryId);
    setError(null);
    try {
      const next = await api.retryNotificationDelivery(deliveryId);
      setDeliveries((current) => current.map((item) => item.id === next.id ? next : item));
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setRetryingId(null);
    }
  }

  if (draft == null || settings == null) {
    return <SettingsCard title="Notification delivery" capability="configurable"><p className="set-prose">{error ?? "Loading notification settings…"}</p></SettingsCard>;
  }

  const smtpCredentialWillBeDropped = settings.smtp_password_configured &&
    (draft.smtpHost.trim() !== (settings.smtp_host ?? "") ||
      draft.smtpUsername.trim() !== (settings.smtp_username ?? ""));
  const webhookSigningWillBeDropped = settings.webhook_secret_configured &&
    draft.webhookUrl.trim() !== (settings.webhook_url ?? "");

  return (
    <form className="set-section" onSubmit={(event) => void submit(event)}>
      <SettingsCard
        title="Android and iOS push"
        capability="configurable"
        description="Choose a self-hosted or hosted opaque relay. Registration exchanges the platform token for a handle; later wake requests contain only that handle and a random event ID."
      >
        <div className="set-form-grid">
          <label>Relay mode
            <select value={draft.relayMode} onChange={(event) => update({ relayMode: event.target.value as Draft["relayMode"] })}>
              <option value="disabled">Disabled</option>
              <option value="self_hosted">Self-hosted relay</option>
              <option value="hosted_opaque">Hosted opaque relay</option>
            </select>
          </label>
          <label>Relay endpoint
            <input type="url" value={draft.relayUrl} onChange={(event) => update({ relayUrl: event.target.value })} placeholder="https://relay.example/v1/relay" disabled={draft.relayMode === "disabled"} />
          </label>
          <label>Replace relay token
            <input type="password" value={draft.relayToken} onChange={(event) => update({ relayToken: event.target.value, clearRelayToken: false })} autoComplete="new-password" placeholder={settings.relay_token_configured ? "Stored — enter to replace" : "Bearer token (optional)"} disabled={draft.relayMode === "disabled"} />
          </label>
          {settings.relay_token_configured && <label className="checkbox-row"><input type="checkbox" checked={draft.clearRelayToken} onChange={(event) => update({ clearRelayToken: event.target.checked, relayToken: "" })} /><span>Remove stored relay token</span></label>}
        </div>
        <p className="set-prose">Hosted relay endpoints must use HTTPS. Wake messages contain no profile, medication, schedule, household, server URL, or dose outcome data; the authenticated manager app fetches the Attention inbox from the home server.</p>
      </SettingsCard>

      <SettingsCard
        title="SMTP manager email"
        capability="configurable"
        description="Email carries only an opaque event ID and asks the caregiver to open DoseHearth."
      >
        <label className="checkbox-row"><input type="checkbox" checked={draft.smtpEnabled} onChange={(event) => update({ smtpEnabled: event.target.checked })} /><span>Enable SMTP escalation</span></label>
        <div className="set-form-grid">
          <label>SMTP host<input value={draft.smtpHost} onChange={(event) => update({ smtpHost: event.target.value })} disabled={!draft.smtpEnabled} /></label>
          <label>Port<input type="number" min="1" max="65535" value={draft.smtpPort} onChange={(event) => update({ smtpPort: event.target.value })} inputMode="numeric" disabled={!draft.smtpEnabled} /></label>
          <label>Transport<select value={draft.smtpSecurity} onChange={(event) => update({ smtpSecurity: event.target.value as Draft["smtpSecurity"] })} disabled={!draft.smtpEnabled}><option value="starttls">STARTTLS</option><option value="tls">TLS</option><option value="none">None</option></select></label>
          <label>Username<input value={draft.smtpUsername} onChange={(event) => update({ smtpUsername: event.target.value })} autoComplete="username" disabled={!draft.smtpEnabled} /></label>
          <label>Password<input type="password" value={draft.smtpPassword} onChange={(event) => update({ smtpPassword: event.target.value, clearSmtpPassword: false })} autoComplete="new-password" placeholder={settings.smtp_password_configured ? "Stored — enter to replace" : "Optional for unauthenticated SMTP"} required={draft.smtpEnabled && draft.smtpUsername.trim() !== "" && (!settings.smtp_password_configured || smtpCredentialWillBeDropped)} disabled={!draft.smtpEnabled} /></label>
          <label>From address<input type="email" value={draft.smtpFromAddress} onChange={(event) => update({ smtpFromAddress: event.target.value })} disabled={!draft.smtpEnabled} /></label>
          <label className="set-form-wide">Manager recipients (comma separated)<input value={draft.smtpRecipients} onChange={(event) => update({ smtpRecipients: event.target.value })} disabled={!draft.smtpEnabled} /></label>
          {settings.smtp_password_configured && <label className="checkbox-row"><input type="checkbox" checked={draft.clearSmtpPassword} onChange={(event) => update({ clearSmtpPassword: event.target.checked, smtpPassword: "", smtpEnabled: event.target.checked ? false : draft.smtpEnabled })} /><span>Disable SMTP and remove stored password</span></label>}
        </div>
        {smtpCredentialWillBeDropped && draft.smtpEnabled && !draft.smtpPassword && <p className="set-alert warning" role="status">Changing the SMTP host or username drops the stored password. Enter the password for the new destination before saving.</p>}
        {draft.smtpEnabled && draft.smtpSecurity === "none" && <p className="set-alert warning" role="status">Unencrypted SMTP can expose account credentials and opaque escalation IDs in transit. Use it only on a network you explicitly trust.</p>}
      </SettingsCard>

      <SettingsCard
        title="Generic webhook"
        capability="configurable"
        description="Signed opaque events for an operator-controlled automation endpoint."
      >
        <label className="checkbox-row"><input type="checkbox" checked={draft.webhookEnabled} onChange={(event) => update({ webhookEnabled: event.target.checked })} /><span>Enable webhook escalation</span></label>
        <div className="set-form-grid">
          <label>Webhook URL<input type="url" value={draft.webhookUrl} onChange={(event) => update({ webhookUrl: event.target.value })} disabled={!draft.webhookEnabled} /></label>
          <label>Replace signing secret<input type="password" value={draft.webhookSecret} onChange={(event) => update({ webhookSecret: event.target.value, clearWebhookSecret: false })} autoComplete="new-password" placeholder={settings.webhook_secret_configured ? "Stored — enter to replace" : "Required HMAC secret"} required={draft.webhookEnabled && (!settings.webhook_secret_configured || webhookSigningWillBeDropped)} disabled={!draft.webhookEnabled} /></label>
          {settings.webhook_secret_configured && <label className="checkbox-row"><input type="checkbox" checked={draft.clearWebhookSecret} onChange={(event) => update({ clearWebhookSecret: event.target.checked, webhookSecret: "", webhookEnabled: event.target.checked ? false : draft.webhookEnabled })} /><span>Disable webhook and remove stored secret</span></label>}
        </div>
        {webhookSigningWillBeDropped && draft.webhookEnabled && !draft.webhookSecret && <p className="set-alert warning" role="status">Changing the webhook URL drops the stored signing secret. Enter a secret for the new destination before saving.</p>}
      </SettingsCard>

      <SettingsCard title="Delivery health" capability="read-only" description="Recent retryable outbound deliveries. The in-app manager inbox does not depend on these services.">
        {deliveries.length === 0 ? <p className="set-prose">No outbound escalation has been queued yet.</p> : <ul className="set-delivery-list">{deliveries.map((delivery) => <li key={delivery.id}><strong>{delivery.channel}</strong><span>{delivery.status} · {delivery.attempts} attempt{delivery.attempts === 1 ? "" : "s"}</span>{delivery.last_error && <small>{delivery.last_error}</small>}{delivery.status === "failed" && !delivery.last_error?.toLowerCase().includes("configured") && <button className="set-button quiet" type="button" disabled={retryingId != null} onClick={() => void retryDelivery(delivery.id)}>{retryingId === delivery.id ? "Queuing…" : "Retry"}</button>}</li>)}</ul>}
      </SettingsCard>

      {error && <p className="set-alert error" role="alert">{error}</p>}
      {saved && <p className="set-alert" role="status">Notification settings saved.</p>}
      <div className="set-actions"><button className="set-button primary" type="submit" disabled={busy}>{busy ? "Saving…" : "Save notification settings"}</button></div>
    </form>
  );
}
