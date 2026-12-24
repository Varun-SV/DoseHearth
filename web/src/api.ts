/**
 * Typed client for the DoseHearth household server.
 *
 * Every call goes through `request`, which sends the HttpOnly browser session
 * cookie and a synchronizer token for state-changing requests. A non-2xx
 * response becomes an ApiError carrying the server's own human-readable detail.
 */

import { uuid } from "./uuid";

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
  household_slug: string;
  role: string;
  display_name: string;
  password_reset_required: boolean;
  browser_session: boolean;
  profile_scope: ProfileScope;
};

export type ProfileCapability = {
  profile_id: string;
  actions: string[];
  record_categories: string[];
  expires_at: string | null;
};

export type ProfileScope = {
  mode: "household" | "self" | "delegated" | "none";
  profile_ids: string[];
  capabilities: ProfileCapability[];
};

export type Principal = {
  account_id: string;
  login_name: string;
  display_name: string;
  household_id: string;
  household_slug: string;
  role: string;
  password_reset_required: boolean;
  profile_scope: ProfileScope;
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
  grants: ProfileGrant[];
};

export type ProfileGrant = {
  id: string;
  profile_id: string;
  actions: string[];
  record_categories: string[];
  valid_from: string;
  expires_at: string | null;
  revoked_at: string | null;
};

export type ProfileGrantInput = {
  profile_id: string;
  actions: string[];
  record_categories: string[];
  valid_from?: string | null;
  expires_at?: string | null;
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

export type DoseVariant = {
  variant_id: string;
  label: string;
  prescribed_quantity: string;
  prescribed_unit: string;
  inventory_quantity: string;
  inventory_unit: string;
};

export type CalendarRecurrence = {
  kind: "daily" | "weekly" | "specific_dates" | "cycle";
  anchor_date?: string | null;
  interval?: number;
  weekdays?: number[];
  specific_dates?: string[];
  on_days?: number | null;
  off_days?: number | null;
};

export type ScheduleRuleV2 =
  | {
      kind: "calendar";
      rule_id: string;
      dose_variant_id: string;
      local_times: string[];
      recurrence: CalendarRecurrence;
      included_dates?: string[];
      excluded_dates?: string[];
      active_from?: string | null;
      active_until?: string | null;
      ambiguous_time_policy?: "earlier" | "later";
    }
  | {
      kind: "relative";
      rule_id: string;
      dose_variant_id: string;
      routine_anchor_id: string;
      offset_minutes: number;
      recurrence: CalendarRecurrence;
      included_dates?: string[];
      excluded_dates?: string[];
      active_from?: string | null;
      active_until?: string | null;
      ambiguous_time_policy?: "earlier" | "later";
    }
  | {
      kind: "elapsed_interval";
      rule_id: string;
      dose_variant_id: string;
      anchor_utc: string;
      every_minutes: string;
    }
  | {
      kind: "prn";
      rule_id: string;
      dose_variant_id: string;
      max_doses: number;
      rolling_window_hours: string;
      minimum_interval_hours: string | null;
    };

export type SchedulePlanV2 = {
  version: 2;
  inventory_consuming_actions?: DoseAction[];
  dose_variants: DoseVariant[];
  rules: ScheduleRuleV2[];
};

export type RoutineAnchor = {
  id: string;
  profile_id: string;
  label: string;
  default_local_time: string;
  archived_at: string | null;
};

export type RoutineAnchorOverride = {
  id: string;
  routine_anchor_id: string;
  local_date: string;
  local_time: string | null;
  note: string | null;
};

export type TravelContext = {
  id: string;
  profile_id: string;
  timezone: string;
  effective_from: string;
  effective_until: string | null;
  verified_by: string;
  note: string | null;
  created_at: string;
};

export type TravelImpact = {
  occurrence_id: string;
  regimen_id: string;
  medication_wording: string;
  before_scheduled_at: string | null;
  before_timezone: string | null;
  after_scheduled_at: string | null;
  after_timezone: string | null;
};

export type OccurrencePreview = {
  occurrence_id: string;
  rule_id: string;
  dose_variant_id: string | null;
  scheduled_at: string;
  nominal_local: string | null;
  nominal_slot: string | null;
  timezone: string | null;
};

export type DoseStatus =
  | "upcoming"
  | "due"
  | "overdue"
  | "taken"
  | "skipped"
  | "refused"
  | "held"
  | "vomited"
  | "other"
  | "missed";

export type ReminderChannel = "in_app" | "push" | "smtp" | "webhook";

export type ReminderPolicy = {
  enabled: boolean;
  due_grace_minutes: number;
  re_alert_interval_minutes: number;
  max_re_alerts: number;
  escalation_after_minutes: number;
  channels: ReminderChannel[];
};


export type DoseAction = "taken" | "skipped" | "refused" | "held" | "vomited" | "missed" | "other";

export type ScheduledDose = {
  allowed_actions?: DoseAction[] | null;
  occurrence_id: string;
  rule_id: string;
  dose_variant_id: string;
  dose_variant_label: string;
  regimen_id: string;
  profile_id: string;
  profile_name: string;
  medication_id: string;
  medication_wording: string;
  scheduled_at: string;
  nominal_local: string | null;
  nominal_slot: string | null;
  timezone: string | null;
  prescribed_quantity: string;
  prescribed_unit: string;
  inventory_quantity: string;
  inventory_unit: string;
  dose_quantity: string;
  dose_unit: string;
  status: DoseStatus;
  recorded_action: string | null;
  recorded_at: string | null;
  resolution_revision: number;
  inventory_status: string;
  reminder_policy: ReminderPolicy;
  reminder_status: string;
  reminder_revision: number;
  reminder_re_alert_count: number;
  reminder_next_alert_at: string | null;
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
  reverses_transaction_id: string | null;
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
  forecastability: string;
  schedule_horizon_days: number;
  disclaimer: string;
};

export type AiSettings = {
  provider_allowed: boolean;
  local_ocr_media_types: string[];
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
  schedule: SchedulePlanV2;
  schedule_rule: Record<string, unknown>;
  dose_quantity: string;
  dose_unit: string;
  home_timezone: string;
  timezone_behavior: string;
  instructions_as_written: string | null;
  reminder_policy: ReminderPolicy;
  start_at: string;
  end_at: string | null;
  stopped_at: string | null;
};

export type RegimenCreatePayload = {
  profile_id: string;
  medication_id: string;
  schedule: SchedulePlanV2;
  home_timezone: string;
  timezone_behavior: "home" | "travel_local" | "elapsed";
  instructions_as_written?: string | null;
  reminder_policy?: ReminderPolicy;
  allowed_actions?: DoseAction[] | null;
  start_at: string;
  end_at?: string | null;
  supersedes_regimen_id?: string | null;
  acknowledge_concurrent?: boolean;
};

export type LegacyRegimenCreatePayload = {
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
};

export type DoseEventResult = {
  id: string;
  occurrence_id: string;
  action: string;
  revision: number;
  inventory_status: string;
  inventory_applied: boolean;
  duplicate: boolean;
  current: boolean;
};

export type DoseInventoryAttention = {
  occurrence_id: string;
  regimen_id: string;
  profile_id: string;
  current_event_id: string;
  profile_name: string;
  medication_wording: string;
  prescribed_quantity: string | null;
  prescribed_unit: string | null;
  inventory_quantity: string | null;
  inventory_unit: string | null;
  action: string;
  revision: number;
  inventory_status: string;
  updated_at: string;
};

export type NotificationSettings = {
  relay_mode: "disabled" | "self_hosted" | "hosted_opaque";
  relay_url: string | null;
  relay_token_configured: boolean;
  smtp_enabled: boolean;
  smtp_host: string | null;
  smtp_port: number;
  smtp_security: "none" | "starttls" | "tls";
  smtp_username: string | null;
  smtp_password_configured: boolean;
  smtp_from_address: string | null;
  smtp_recipients: string[];
  webhook_enabled: boolean;
  webhook_url: string | null;
  webhook_secret_configured: boolean;
  updated_at: string | null;
};

export type NotificationSettingsUpdate = Partial<{
  relay_mode: NotificationSettings["relay_mode"];
  relay_url: string | null;
  relay_token: string | null;
  clear_relay_token: boolean;
  smtp_enabled: boolean;
  smtp_host: string | null;
  smtp_port: number;
  smtp_security: NotificationSettings["smtp_security"];
  smtp_username: string | null;
  smtp_password: string | null;
  clear_smtp_password: boolean;
  smtp_from_address: string | null;
  smtp_recipients: string[];
  webhook_enabled: boolean;
  webhook_url: string | null;
  webhook_secret: string | null;
  clear_webhook_secret: boolean;
}>;

export type NotificationDelivery = {
  id: string;
  alert_id: string;
  channel: "push" | "smtp" | "webhook";
  status: "pending" | "delivered" | "failed" | "cancelled";
  attempts: number;
  next_attempt_at: string;
  delivered_at: string | null;
  last_error: string | null;
};

export type CaregiverAlert = {
  id: string;
  occurrence_id: string;
  regimen_id: string;
  profile_id: string;
  profile_name: string;
  medication_wording: string;
  scheduled_at: string;
  status: "open" | "acknowledged" | "resolved";
  reason: string;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
};

export type BackupSettings = {
  enabled: boolean;
  interval_hours: number;
  retention_count: number;
  local_directory: string;
  passphrase_configured: boolean;
  webdav_enabled: boolean;
  webdav_url: string | null;
  webdav_username: string | null;
  webdav_password_configured: boolean;
  s3_enabled: boolean;
  s3_endpoint: string | null;
  s3_bucket: string | null;
  s3_prefix: string;
  s3_region: string;
  s3_credentials_configured: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  deployment_supported: boolean;
};

export type BackupSettingsUpdate = Partial<{
  enabled: boolean;
  interval_hours: number;
  retention_count: number;
  local_directory: string | null;
  encryption_passphrase: string;
  clear_encryption_passphrase: boolean;
  webdav_enabled: boolean;
  webdav_url: string | null;
  webdav_username: string | null;
  webdav_password: string;
  clear_webdav_password: boolean;
  s3_enabled: boolean;
  s3_endpoint: string | null;
  s3_bucket: string | null;
  s3_prefix: string;
  s3_region: string;
  s3_access_key: string;
  s3_secret_key: string;
  clear_s3_credentials: boolean;
}>;

export type BackupRun = {
  id: string;
  kind: string;
  status: string;
  backup_name: string | null;
  sha256: string | null;
  size_bytes: number | null;
  schema_revision: string | null;
  destinations: Record<string, string>;
  restore_verified_at: string | null;
  error_code: string | null;
  error_detail: string | null;
  started_at: string;
  completed_at: string | null;
};

export type OperationalAlert = {
  id: string;
  category: string;
  status: "open" | "acknowledged" | "resolved";
  summary: string;
  source_type: string | null;
  source_id: string | null;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
};

export type DocumentRecord = {
  id: string;
  profile_id: string;
  document_type: string;
  status: string;
  original_filename: string;
  media_type: string;
  locale: string | null;
  sha256: string;
  size_bytes: number;
  created_at: string;
};

export type OcrRun = {
  id: string;
  document_id: string;
  engine: string;
  engine_version: string;
  model_id: string | null;
  locale: string | null;
  status: string;
  error_code: string | null;
  error_detail: string | null;
  started_at: string | null;
  completed_at: string | null;
};

export type ExtractedField = {
  id: string;
  document_id: string;
  ocr_run_id: string;
  field_key: string;
  raw_text: string;
  candidate: unknown;
  page_number: number;
  bounding_box: Record<string, unknown> | null;
  confidence: string | null;
  model_id: string | null;
  model_version: string | null;
  warnings: string[];
  review_status: string;
  reviewed_value: unknown | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
};

export type PrescriptionVersion = {
  id: string;
  profile_id: string;
  document_id: string;
  version_number: number;
  status: string;
  source_sha256: string;
  reviewed_fields: Record<string, unknown>;
  approved_by: string | null;
  approved_at: string | null;
  activated_at: string | null;
  created_at: string;
};

export type ShareCreated = {
  id: string;
  token: string;
  relative_url: string;
  expires_at: string;
  categories: string[];
};

export type ShareSummary = {
  id: string;
  profile_id: string;
  status: string;
  categories: string[];
  expires_at: string;
  revoked_at: string | null;
  created_at: string;
  last_accessed_at: string | null;
};

export type FhirVersion = "R4" | "R5";

export type FhirImport = {
  id: string;
  profile_id: string;
  adapter: string;
  status: string;
  proposed_fields: {
    fhir_version?: string;
    requests?: Array<Record<string, unknown>>;
    reviewed?: Record<string, unknown>;
    warnings?: string[];
    [key: string]: unknown;
  };
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
};

export function storedToken(): string | null {
  const value = localStorage.getItem(TOKEN_KEY);
  // Pre-cookie development builds stored a bearer token here. Never reuse or
  // expose it: clear it and require one fresh browser sign-in.
  if (value && value !== "cookie") {
    localStorage.removeItem(TOKEN_KEY);
    return null;
  }
  return value;
}

export function storeToken(_token: string): void {
  localStorage.setItem(TOKEN_KEY, "cookie");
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
    existing = uuid();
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
  if (init.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  headers.set("X-DoseHearth-Client", "web");
  const method = (init.method ?? "GET").toUpperCase();
  if (!["GET", "HEAD", "OPTIONS", "TRACE"].includes(method)) {
    const csrf = document.cookie
      .split(";")
      .map((part) => part.trim())
      .find((part) => part.startsWith("dosehearth_csrf="))
      ?.slice("dosehearth_csrf=".length);
    if (csrf) headers.set("X-CSRF-Token", decodeURIComponent(csrf));
  }

  const response = await fetch(path, { ...init, headers, credentials: "same-origin" });

  if (response.status === 204) return undefined as T;

  const text = await response.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    throw new ApiError(response.ok ? 502 : response.status,
      "The server returned an unexpected response. Try again after startup completes.");
  }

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
  if (detail && typeof detail === "object" && "message" in detail) {
    return String((detail as { message: unknown }).message);
  }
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

export type ExtractionOptions = {
  model_task: "ocr" | "vision" | "text";
  settings_updated_at: string | null;
  source_field_id?: string;
};

function documentMediaType(file: File): string {
  if (file.type && file.type !== "application/octet-stream") return file.type;
  const types: Record<string, string> = {
    png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", pdf: "application/pdf",
    tif: "image/tiff", tiff: "image/tiff", heic: "image/heic", heif: "image/heif", txt: "text/plain",
  };
  return types[file.name.split(".").pop()?.toLowerCase() ?? ""] ?? "application/octet-stream";
}

export const api = {
  setupStatus: (signal?: AbortSignal) =>
    request<{ configured: boolean; deployment_mode: "single_household" | "multi_household" }>(
      "/api/v1/setup/status",
      { signal },
    ),

  runSetup: (payload: {
    household_name: string;
    household_slug?: string | null;
    default_timezone: string;
    manager_login_name: string;
    manager_display_name: string;
    manager_password: string;
  }) => request<Session>("/api/v1/setup", {
    method: "POST",
    body: JSON.stringify({ ...payload, client_kind: "web" }),
  }),

  login: (login_name: string, password: string, household_slug?: string | null) =>
    request<Session>("/api/v1/auth/login", {
      method: "POST",
      // The label appears in the session list so a person can tell which
      // device to sign out.
      body: JSON.stringify({
        login_name,
        password,
        household_slug: household_slug || null,
        client_label: describeClient(),
        client_kind: "web",
      }),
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

  archiveProfile: (profileId: string, stopActiveRegimens = false) =>
    request<void>(
      `/api/v1/profiles/${profileId}?stop_active_regimens=${stopActiveRegimens ? "true" : "false"}`,
      { method: "DELETE" },
    ),

  profileAccess: () => request<ProfileAccess[]>("/api/v1/profile-access"),

  setProfileLink: (accountId: string, profileId: string) =>
    request<ProfileAccess>(`/api/v1/members/${accountId}/profile-link`, {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId }),
    }),

  clearProfileLink: (accountId: string) =>
    request<void>(`/api/v1/members/${accountId}/profile-link`, { method: "DELETE" }),

  grantProfile: (accountId: string, payload: ProfileGrantInput) =>
    request<ProfileAccess>(`/api/v1/members/${accountId}/profile-grants`, {
      method: "POST",
      body: JSON.stringify(payload),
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

  createRegimen: (payload: RegimenCreatePayload | LegacyRegimenCreatePayload) =>
    request<Regimen>("/api/v1/regimens", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  previewSchedule: (payload: {
    schedule: SchedulePlanV2;
    profile_id?: string | null;
    home_timezone: string;
    timezone_behavior: "home" | "travel_local" | "elapsed";
    travel_timezone?: string | null;
    window_start: string;
    window_end: string;
  }) =>
    request<OccurrencePreview[]>("/api/v1/schedule/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  stopRegimen: (regimenId: string, reason: string | null) =>
    request<Regimen>(`/api/v1/regimens/${regimenId}/stop`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  today: () => request<ScheduledDose[]>("/api/v1/schedule/today"),

  routineAnchors: (profileId?: string) =>
    request<RoutineAnchor[]>(
      `/api/v1/routines/anchors${profileId ? `?profile_id=${encodeURIComponent(profileId)}` : ""}`,
    ),

  createRoutineAnchor: (payload: {
    profile_id: string;
    label: string;
    default_local_time: string;
  }) =>
    request<RoutineAnchor>("/api/v1/routines/anchors", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  setRoutineAnchorOverride: (
    anchorId: string,
    payload: { local_date: string; local_time: string | null; note?: string | null },
  ) =>
    request<RoutineAnchorOverride>(`/api/v1/routines/anchors/${anchorId}/overrides`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  archiveRoutineAnchor: (anchorId: string) =>
    request<void>(`/api/v1/routines/anchors/${anchorId}`, { method: "DELETE" }),

  travelContexts: (profileId?: string) =>
    request<TravelContext[]>(
      `/api/v1/travel-contexts${profileId ? `?profile_id=${encodeURIComponent(profileId)}` : ""}`,
    ),

  createTravelContext: (payload: {
    profile_id: string;
    timezone: string;
    effective_from: string;
    effective_until?: string | null;
    note?: string | null;
  }) =>
    request<TravelContext>("/api/v1/travel-contexts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  previewTravelContext: (payload: {
    profile_id: string;
    timezone: string;
    effective_from: string;
    effective_until?: string | null;
    note?: string | null;
  }) =>
    request<TravelImpact[]>("/api/v1/travel-contexts/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  endTravelContext: (contextId: string, payload: { effective_until: string }) =>
    request<TravelContext>(`/api/v1/travel-contexts/${contextId}/end`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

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

  logDose: (
    dose: ScheduledDose,
    action: DoseAction,
  ) =>
    request<DoseEventResult>("/api/v1/doses", {
      method: "POST",
      body: JSON.stringify({
        regimen_id: dose.regimen_id,
        occurrence_id: dose.occurrence_id,
        occurrence_kind: "scheduled",
        rule_id: dose.rule_id,
        dose_variant_id: dose.dose_variant_id,
        scheduled_at: dose.scheduled_at,
        expected_revision: dose.resolution_revision,
        action,
        occurred_at: new Date().toISOString(),
        device_id: deviceId(),
        device_sequence: nextSequence(),
      }),
    }),

  doseInventoryAttention: () =>
    request<DoseInventoryAttention[]>("/api/v1/doses/attention"),

  markDoseInventoryReconciled: (occurrenceId: string, note: string) =>
    request<DoseInventoryAttention>(
      `/api/v1/doses/attention/${occurrenceId}/mark-reconciled`,
      { method: "POST", body: JSON.stringify({ note }) },
    ),

  notificationSettings: () =>
    request<NotificationSettings>("/api/v1/reminders/settings"),

  saveNotificationSettings: (payload: NotificationSettingsUpdate) =>
    request<NotificationSettings>("/api/v1/reminders/settings", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  notificationDeliveries: (limit = 100) =>
    request<NotificationDelivery[]>(`/api/v1/reminders/deliveries?limit=${limit}`),

  caregiverInbox: (includeResolved = false, limit = 100) =>
    request<CaregiverAlert[]>(
      `/api/v1/reminders/inbox?include_resolved=${includeResolved ? "true" : "false"}&limit=${limit}`,
    ),

  acknowledgeCaregiverAlert: (alertId: string) =>
    request<CaregiverAlert>(`/api/v1/reminders/inbox/${alertId}/acknowledge`, {
      method: "POST",
    }),

  retryNotificationDelivery: (deliveryId: string) =>
    request<NotificationDelivery>(
      `/api/v1/reminders/deliveries/${deliveryId}/retry`,
      { method: "POST" },
    ),

  backupSettings: () => request<BackupSettings>("/api/v1/backups/settings"),

  saveBackupSettings: (payload: BackupSettingsUpdate) =>
    request<BackupSettings>("/api/v1/backups/settings", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  runBackup: () =>
    request<BackupRun>("/api/v1/backups/run", { method: "POST" }),

  backupRuns: () => request<BackupRun[]>("/api/v1/backups/runs"),

  backupDownloadUrl: (runId: string) => `/api/v1/backups/runs/${runId}/download`,

  operationalAlerts: (includeResolved = false) =>
    request<OperationalAlert[]>(
      `/api/v1/backups/alerts?include_resolved=${includeResolved ? "true" : "false"}`,
    ),

  acknowledgeOperationalAlert: (alertId: string) =>
    request<OperationalAlert>(`/api/v1/backups/alerts/${alertId}/acknowledge`, {
      method: "POST",
    }),

  documents: (profileId?: string) =>
    request<DocumentRecord[]>(
      `/api/v1/documents${profileId ? `?profile_id=${encodeURIComponent(profileId)}` : ""}`,
    ),

  uploadDocument: (
    profileId: string,
    documentType: string,
    locale: string | null,
    file: File,
  ) => {
    const query = new URLSearchParams({ profile_id: profileId, document_type: documentType });
    if (locale) query.set("locale", locale);
    return request<DocumentRecord>(`/api/v1/documents?${query.toString()}`, {
      method: "POST",
      headers: {
          "Content-Type": documentMediaType(file),
          "X-DoseHearth-Filename-UTF8": encodeURIComponent(file.name),
      },
      body: file,
    });
  },

  documentContentUrl: (documentId: string) => `/api/v1/documents/${documentId}/content`,

  extractDocument: (documentId: string, options: ExtractionOptions | null) =>
    request<OcrRun>(`/api/v1/documents/${documentId}/extract`, {
      method: "POST",
      body: JSON.stringify({ use_structured_model: !!options, ...options }),
    }),

  documentFields: (documentId: string) =>
    request<ExtractedField[]>(`/api/v1/documents/${documentId}/fields`),

  addDocumentField: (
    documentId: string,
    payload: { field_key: string; raw_text: string; candidate: unknown },
  ) => request<ExtractedField>(`/api/v1/documents/${documentId}/fields`, {
    method: "POST",
    body: JSON.stringify(payload),
  }),

  reviewDocumentField: (
    documentId: string,
    fieldId: string,
    decision: "confirmed" | "corrected" | "rejected",
    reviewedValue?: unknown,
  ) => request<ExtractedField>(`/api/v1/documents/${documentId}/fields/${fieldId}/review`, {
    method: "POST",
    body: JSON.stringify({
      decision,
      ...(decision === "corrected" ? { reviewed_value: reviewedValue } : {}),
    }),
  }),

  createPrescriptionDraft: (documentId: string) =>
    request<PrescriptionVersion>(`/api/v1/documents/${documentId}/prescription-draft`, {
      method: "POST",
    }),

  prescriptions: (profileId?: string) =>
    request<PrescriptionVersion[]>(
      `/api/v1/prescriptions${profileId ? `?profile_id=${encodeURIComponent(profileId)}` : ""}`,
    ),

  approvePrescription: (prescriptionId: string) =>
    request<PrescriptionVersion>(`/api/v1/prescriptions/${prescriptionId}/approve`, {
      method: "POST",
    }),

  activatePrescription: (prescriptionId: string, regimen: RegimenCreatePayload) =>
    request<Regimen>(`/api/v1/prescriptions/${prescriptionId}/activate`, {
      method: "POST",
      body: JSON.stringify({ regimen }),
    }),

  emergencyCard: (profileId: string) =>
    request<Record<string, unknown>>(`/api/v1/emergency-card/${profileId}`),

  shares: () => request<ShareSummary[]>("/api/v1/shares"),

  createShare: (payload: {
    profile_id: string;
    categories: string[];
    expires_in_hours: number;
  }) => request<ShareCreated>("/api/v1/shares", {
    method: "POST",
    body: JSON.stringify(payload),
  }),

  revokeShare: (shareId: string) =>
    request<void>(`/api/v1/shares/${shareId}`, { method: "DELETE" }),

  fhirExportUrl: (version: FhirVersion, profileId: string, includeDoseHistory = true) =>
    `/api/v1/interoperability/fhir/${version}/profiles/${profileId}/export?include_dose_history=${includeDoseHistory ? "true" : "false"}`,

  importFhir: (version: FhirVersion, profileId: string, bundle: Record<string, unknown>) =>
    request<FhirImport>(`/api/v1/interoperability/fhir/${version}/profiles/${profileId}/imports`, {
      method: "POST",
      body: JSON.stringify(bundle),
    }),

  fhirImports: () => request<FhirImport[]>("/api/v1/interoperability/fhir/imports"),

  reviewFhirImport: (importId: string, payload: {
    request_index: number;
    subject_profile_id: string;
    subject_confirmed: true;
    medication_exact_wording: string;
    instructions_as_written?: string | null;
    dose_quantity?: string | null;
    dose_unit?: string | null;
  }) => request<FhirImport>(`/api/v1/interoperability/fhir/imports/${importId}/review`, {
    method: "POST",
    body: JSON.stringify(payload),
  }),

  activateFhirImport: (importId: string, regimen: RegimenCreatePayload) =>
    request<Regimen>(`/api/v1/interoperability/fhir/imports/${importId}/activate`, {
      method: "POST",
      body: JSON.stringify({ regimen }),
    }),

  rejectFhirImport: (importId: string) =>
    request<void>(`/api/v1/interoperability/fhir/imports/${importId}`, { method: "DELETE" }),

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
