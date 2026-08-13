/**
 * Typed client for the DoseHearth household server.
 *
 * Every call goes through `request`, which attaches the bearer token and turns
 * a non-2xx response into an ApiError carrying the server's own message. The
 * server's detail strings are written for people, so they are shown as-is.
 */

const TOKEN_KEY = "dosehearth.session";
const DEVICE_KEY = "dosehearth.device";
const SEQUENCE_KEY = "dosehearth.sequence";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "ApiError";
  }
}

export type Session = {
  access_token: string;
  expires_at: string;
  account_id: string;
  household_id: string;
  role: string;
  display_name: string;
  password_reset_required: boolean;
};

export type Principal = {
  account_id: string;
  login_name: string;
  display_name: string;
  household_id: string;
  role: string;
  password_reset_required: boolean;
};

export type Member = {
  account_id: string;
  login_name: string;
  display_name: string;
  role: Role;
  expires_at: string | null;
  disabled_at: string | null;
  password_reset_required: boolean;
  created_at: string;
};

export type Role = "manager" | "member" | "caregiver" | "guest";

export type ProfileAccess = {
  account_id: string;
  login_name: string;
  display_name: string;
  role: Role;
  self_profile_id: string | null;
  granted_profile_ids: string[];
};

export type AuthSessionSummary = {
  id: string;
  client_label: string | null;
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  current: boolean;
};

export type AuditEvent = {
  id: string;
  actor_account_id: string | null;
  event_type: string;
  target_type: string | null;
  target_id: string | null;
  security_mandatory: boolean;
  details: Record<string, unknown>;
  occurred_at: string;
};

export type Profile = {
  id: string;
  display_name: string;
  profile_type: "adult" | "child" | "dependent_adult" | "pet";
  timezone: string | null;
  locale: string | null;
  archived_at: string | null;
};

export type Medication = {
  id: string;
  exact_wording: string;
  active_ingredient: string | null;
  strength_value: string | null;
  strength_unit: string | null;
  dose_form: string | null;
  canonical_unit: string;
  unit_conversions: { from_unit: string; to_unit: string; multiplier: string }[];
};

export type DoseStatus =
  | "upcoming"
  | "due"
  | "overdue"
  | "taken"
  | "skipped"
  | "refused"
  | "missed";

export type ScheduledDose = {
  occurrence_id: string;
  regimen_id: string;
  profile_id: string;
  profile_name: string;
  medication_id: string;
  medication_wording: string;
  scheduled_at: string;
  nominal_local: string | null;
  timezone: string | null;
  dose_quantity: string;
  dose_unit: string;
  status: DoseStatus;
  recorded_action: string | null;
  recorded_at: string | null;
};

export type StockLot = {
  id: string;
  medication_id: string;
  quantity: string;
  canonical_unit: string;
  batch_number: string | null;
  expires_on: string | null;
  acquired_on: string | null;
  location: string | null;
};

export type InventoryTransaction = {
  id: string;
  stock_lot_id: string;
  medication_id: string;
  dose_event_id: string | null;
  actor_account_id: string | null;
  actor_display_name: string | null;
  transaction_type: string;
  quantity_delta: string;
  canonical_unit: string;
  quantity_before: string | null;
  quantity_after: string | null;
  note: string | null;
  occurred_at: string;
};

export type Forecast = {
  medication_id: string;
  usable_quantity: string;
  unit: string;
  projected_daily_use: string;
  days_remaining: string | null;
  projected_runout_at: string | null;
  expired_lot_ids: string[];
  expiring_lot_ids: string[];
  disclaimer: string;
};

export type AiSettings = {
  provider: "openai_compatible";
  configured: boolean;
  base_url: string | null;
  api_key_configured: boolean;
  ocr_model: string | null;
  vision_model: string | null;
  text_model: string | null;
  request_timeout_seconds: number;
  fallback_policy: "local_ocr_then_queue_model_required";
  updated_at: string | null;
};

export type AiSettingsUpdate = {
  base_url?: string | null;
  api_key?: string | null;
  clear_api_key?: boolean;
  ocr_model?: string | null;
  vision_model?: string | null;
  text_model?: string | null;
  request_timeout_seconds?: number | null;
};

export type AiProviderProbe = {
  status: string;
  base_url: string;
  model_count: number;
  latency_ms: number;
};

export type AiModelCatalogue = {
  base_url: string;
  models: string[];
  checked_at: string;
};

/**
 * Read-only server administration status.
 *
 * Host networking is reported, never set, from the browser: that policy is
 * written by a host administrator (`dosehearth network set` under sudo, or the
 * Windows controller behind UAC). `network.available` is false wherever this
 * server process does not own the host network policy, and the UI must say so
 * rather than render defaults as if they were live.
 */
export type ServerStatus = {
  runtime: {
    version: string;
    platform: string;
    architecture: string;
    python_version: string;
    deployment_mode: string;
    packaged_runtime: boolean;
    serves_web_ui: boolean;
    database_backend: string;
    auto_migrate: boolean;
    allowed_origins: string[];
  };
  network: {
    available: boolean;
    unavailable_reason: string | null;
    managed_by: string;
    listen_mode: "local" | "all" | "address" | null;
    listen_address: string | null;
    effective_host: string | null;
    port: number | null;
    advertised_url: string | null;
    browser_url: string | null;
    tls_enabled: boolean | null;
    tls_certificate_configured: boolean | null;
    tls_private_key_configured: boolean | null;
    detected_addresses: string[];
  };
  security: {
    session_lifetime_hours: number;
    login_max_attempts_per_account: number;
    login_max_attempts_per_address: number;
    login_window_minutes: number;
    password_hash_algorithm: string;
    transport_encrypted: boolean;
  };
  household: {
    name: string;
    default_timezone: string;
    default_locale: string;
    created_at: string;
    profile_count: number;
    active_profile_count: number;
    medication_count: number;
    active_regimen_count: number;
    push_relay_enabled: boolean;
  };
};

export type Regimen = {
  id: string;
  profile_id: string;
  medication_id: string;
  medication_wording: string;
  status: string;
  schedule_rule: Record<string, unknown>;
  dose_quantity: string;
  dose_unit: string;
  home_timezone: string;
  timezone_behavior: string;
  instructions_as_written: string | null;
  start_at: string;
  end_at: string | null;
  stopped_at: string | null;
};

export function storedToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function storeToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

/**
 * A stable per-browser device id and a monotonic sequence.
 *
 * The server treats (device_id, device_sequence) as the idempotency key for a
 * dose, so a retried or double-clicked submission records once rather than
 * decrementing stock twice.
 */
function deviceId(): string {
  let existing = localStorage.getItem(DEVICE_KEY);
  if (!existing) {
    existing = crypto.randomUUID();
    localStorage.setItem(DEVICE_KEY, existing);
  }
  return existing;
}

/** A short, non-identifying description of this browser for the session list. */
function describeClient(): string {
  const agent = navigator.userAgent;
  const platform =
    /Android/i.test(agent) ? "Android"
    : /iPhone|iPad|iPod/i.test(agent) ? "iOS"
    : /Macintosh/i.test(agent) ? "Mac"
    : /Windows/i.test(agent) ? "Windows"
    : /Linux/i.test(agent) ? "Linux"
    : "Unknown device";
  const browser =
    /Edg\//.test(agent) ? "Edge"
    : /Chrome\//.test(agent) ? "Chrome"
    : /Safari\//.test(agent) ? "Safari"
    : /Firefox\//.test(agent) ? "Firefox"
    : "browser";
  return `${browser} on ${platform}`.slice(0, 120);
}

function nextSequence(): number {
  const current = Number.parseInt(localStorage.getItem(SEQUENCE_KEY) ?? "0", 10) + 1;
  localStorage.setItem(SEQUENCE_KEY, String(current));
  return current;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  const token = storedToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const response = await fetch(path, { ...init, headers });

  if (response.status === 204) return undefined as T;

  const text = await response.text();
  const body = text ? JSON.parse(text) : null;

  if (!response.ok) {
    if (response.status === 401) clearToken();
    throw new ApiError(response.status, detailOf(body) ?? `Request failed (${response.status})`);
  }
  return body as T;
}

/** FastAPI reports validation errors as a list; flatten either shape to text. */
function detailOf(body: unknown): string | null {
  if (!body || typeof body !== "object") return null;
  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (item && typeof item === "object" && "msg" in item) {
          const location = Array.isArray((item as { loc?: unknown[] }).loc)
            ? (item as { loc: unknown[] }).loc.slice(1).join(".")
            : "";
          return location ? `${location}: ${(item as { msg: string }).msg}` : String((item as { msg: string }).msg);
        }
        return String(item);
      })
      .join("; ");
  }
  return null;
}

export const api = {
  setupStatus: () => request<{ configured: boolean }>("/api/v1/setup/status"),

  runSetup: (payload: {
    household_name: string;
    default_timezone: string;
    manager_login_name: string;
    manager_display_name: string;
    manager_password: string;
  }) => request<Session>("/api/v1/setup", { method: "POST", body: JSON.stringify(payload) }),

  login: (login_name: string, password: string) =>
    request<Session>("/api/v1/auth/login", {
      method: "POST",
      // The label appears in the session list so a person can tell which
      // device to sign out.
      body: JSON.stringify({ login_name, password, client_label: describeClient() }),
    }),

  changePassword: (current_password: string, new_password: string) =>
    request<void>("/api/v1/auth/password", {
      method: "POST",
      body: JSON.stringify({ current_password, new_password }),
    }),

  members: () => request<Member[]>("/api/v1/members"),

  createMember: (payload: {
    login_name: string;
    display_name: string;
    role: Role;
    initial_password: string;
    expires_at?: string | null;
  }) => request<Member>("/api/v1/members", { method: "POST", body: JSON.stringify(payload) }),

  setMemberEnabled: (accountId: string, enabled: boolean) =>
    request<Member>(`/api/v1/members/${accountId}/${enabled ? "enable" : "disable"}`, {
      method: "POST",
    }),

  resetMemberPassword: (accountId: string, new_password: string) =>
    request<Member>(`/api/v1/members/${accountId}/reset-password`, {
      method: "POST",
      body: JSON.stringify({ new_password }),
    }),

  sessions: () => request<AuthSessionSummary[]>("/api/v1/auth/sessions"),

  revokeSession: (sessionId: string) =>
    request<void>(`/api/v1/auth/sessions/${sessionId}`, { method: "DELETE" }),

  revokeOtherSessions: () =>
    request<{ revoked: number }>("/api/v1/auth/sessions/revoke-others", { method: "POST" }),

  audit: (securityOnly: boolean, limit = 100) =>
    request<AuditEvent[]>(
      `/api/v1/audit?security_only=${securityOnly ? "true" : "false"}&limit=${limit}`,
    ),

  logout: () => request<void>("/api/v1/auth/logout", { method: "POST" }),

  me: () => request<Principal>("/api/v1/auth/me"),

  profiles: () => request<Profile[]>("/api/v1/profiles"),

  createProfile: (payload: {
    display_name: string;
    profile_type: string;
    timezone?: string | null;
  }) => request<Profile>("/api/v1/profiles", { method: "POST", body: JSON.stringify(payload) }),

  archiveProfile: (profileId: string) =>
    request<void>(`/api/v1/profiles/${profileId}`, { method: "DELETE" }),

  profileAccess: () => request<ProfileAccess[]>("/api/v1/profile-access"),

  setProfileLink: (accountId: string, profileId: string) =>
    request<ProfileAccess>(`/api/v1/members/${accountId}/profile-link`, {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId }),
    }),

  clearProfileLink: (accountId: string) =>
    request<void>(`/api/v1/members/${accountId}/profile-link`, { method: "DELETE" }),

  grantProfile: (accountId: string, profileId: string) =>
    request<ProfileAccess>(`/api/v1/members/${accountId}/profile-grants`, {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId }),
    }),

  revokeProfileGrant: (accountId: string, profileId: string) =>
    request<void>(`/api/v1/members/${accountId}/profile-grants/${profileId}`, {
      method: "DELETE",
    }),

  medications: () => request<Medication[]>("/api/v1/medications"),

  createMedication: (payload: {
    exact_wording: string;
    canonical_unit: string;
    dose_form?: string | null;
    unit_conversions?: { from_unit: string; to_unit: string; multiplier: string }[];
  }) =>
    request<Medication>("/api/v1/medications", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  regimens: () => request<Regimen[]>("/api/v1/regimens"),

  createRegimen: (payload: {
    profile_id: string;
    medication_id: string;
    schedule_rule: Record<string, unknown>;
    dose_quantity: string;
    dose_unit: string;
    home_timezone: string;
    timezone_behavior: string;
    start_at: string;
    supersedes_regimen_id?: string | null;
    acknowledge_concurrent?: boolean;
  }) => request<Regimen>("/api/v1/regimens", { method: "POST", body: JSON.stringify(payload) }),

  stopRegimen: (regimenId: string, reason: string | null) =>
    request<Regimen>(`/api/v1/regimens/${regimenId}/stop`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  today: () => request<ScheduledDose[]>("/api/v1/schedule/today"),

  lots: () => request<StockLot[]>("/api/v1/inventory/lots"),

  createLot: (payload: {
    medication_id: string;
    quantity: string;
    canonical_unit: string;
    batch_number?: string | null;
    expires_on?: string | null;
    acquired_on?: string | null;
    location?: string | null;
    note?: string | null;
  }) =>
    request<StockLot>("/api/v1/inventory/lots", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  adjustLot: (
    lotId: string,
    payload: {
      quantity_delta: string;
      transaction_type: "purchase" | "adjust" | "discard" | "expire" | "correction";
      note?: string | null;
    },
  ) =>
    request<StockLot>(`/api/v1/inventory/lots/${lotId}/adjust`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  inventoryTransactions: (limit = 200) =>
    request<InventoryTransaction[]>(`/api/v1/inventory/transactions?limit=${limit}`),

  forecast: (medicationId: string) =>
    request<Forecast>(`/api/v1/inventory/forecast/${medicationId}`),

  logDose: (dose: ScheduledDose, action: "taken" | "skipped") =>
    request<{ id: string; duplicate: boolean; inventory_applied: boolean }>("/api/v1/doses", {
      method: "POST",
      body: JSON.stringify({
        regimen_id: dose.regimen_id,
        occurrence_id: dose.occurrence_id,
        action,
        occurred_at: new Date().toISOString(),
        device_id: deviceId(),
        device_sequence: nextSequence(),
      }),
    }),

  aiSettings: () => request<AiSettings>("/api/v1/settings/ai"),

  saveAiSettings: (payload: AiSettingsUpdate) =>
    request<AiSettings>("/api/v1/settings/ai", { method: "POST", body: JSON.stringify(payload) }),

  testAiProvider: () =>
    request<AiProviderProbe>("/api/v1/settings/ai/test", { method: "POST" }),

  discoverAiModels: () =>
    request<AiModelCatalogue>("/api/v1/settings/ai/models", { method: "POST" }),

  serverStatus: () => request<ServerStatus>("/api/v1/system/server-status"),

  health: () => request<{ status: string; version: string }>("/healthz"),
};
