/**
 * Pure presentation helpers for the settings control centre.
 *
 * These translate server status into the wording the UI shows. They are kept
 * free of React so the phrasing — especially anything that describes a network
 * exposure or a security consequence — can be asserted directly in tests.
 */

import type { ServerStatus } from "./api";

export type NetworkStatus = ServerStatus["network"];

/** How much authority a settings control actually has. */
export type Capability =
  /** The manager can change this here, and it takes effect. */
  | "configurable"
  /** Real live state, but changed somewhere other than this browser. */
  | "read-only"
  /** Not built yet. Shown so the gap is explicit, never as a dead control. */
  | "planned";

export const CAPABILITY_LABEL: Record<Capability, string> = {
  configurable: "Configurable",
  "read-only": "Read-only",
  planned: "Not implemented",
};

/**
 * A one-line description of where the server accepts connections.
 *
 * The distinction that matters to a household is reachability, so the copy
 * leads with who can connect rather than with the bind address.
 */
export function describeListenPolicy(network: NetworkStatus): string {
  if (!network.available) return "Managed by the surrounding deployment";
  switch (network.listen_mode) {
    case "local":
      return "This machine only (loopback)";
    case "all":
      return "All network interfaces on this machine";
    case "address":
      return network.listen_address
        ? `One specific address — ${network.listen_address}`
        : "One specific address";
    default:
      return "Unknown";
  }
}

/**
 * Whether the current listen policy makes the server reachable off-machine.
 *
 * Used to raise the exposure notice; `local` is the safe default shipped by
 * the installers.
 */
export function isNetworkExposed(network: NetworkStatus): boolean {
  if (!network.available) return false;
  return network.listen_mode === "all" || network.listen_mode === "address";
}

/** Whether an explicitly advertised family-device endpoint uses cleartext HTTP. */
function advertisedEndpointUsesHttp(network: NetworkStatus): boolean {
  return network.advertised_url?.trim().toLowerCase().startsWith("http://") ?? false;
}

/**
 * Whether any client-facing path reported here can carry sign-in traffic in cleartext.
 *
 * Native TLS protects the bound socket. An advertised URL may instead point at a
 * reverse proxy, so its scheme must be considered separately from the bind policy.
 */
export function isClientTransportUnencrypted(network: NetworkStatus): boolean {
  if (!network.available) return false;
  if (advertisedEndpointUsesHttp(network)) return true;
  return isNetworkExposed(network) && !network.tls_enabled;
}

/**
 * The reachable endpoint, preferring an explicitly advertised URL.
 *
 * `browser_url` already resolves that precedence server-side; this only
 * guards the unavailable case so the UI never prints "null".
 */
export function reachableEndpoint(network: NetworkStatus): string | null {
  if (!network.available) return null;
  if (network.advertised_url) return network.advertised_url;
  // runtime_browser_url() intentionally maps wildcard binds to loopback so the
  // host launcher can open a local browser. That URL is not reachable from a
  // phone or another family device, so do not present it as a client endpoint.
  if (network.listen_mode === "all" || network.listen_mode === "local") return null;
  return network.browser_url ?? null;
}

/** Short human duration for policy values reported in hours. */
export function formatHours(hours: number): string {
  if (!Number.isFinite(hours) || hours <= 0) return "—";
  if (hours < 1) {
    const minutes = Math.round(hours * 60);
    return `${minutes} minute${minutes === 1 ? "" : "s"}`;
  }
  const rounded = Math.round(hours * 10) / 10;
  return `${rounded} hour${rounded === 1 ? "" : "s"}`;
}

/** Short human duration for policy values reported in minutes. */
export function formatMinutes(minutes: number): string {
  if (!Number.isFinite(minutes) || minutes <= 0) return "—";
  const rounded = Math.round(minutes * 10) / 10;
  return `${rounded} minute${rounded === 1 ? "" : "s"}`;
}

function normalizeProviderBaseUrlForComparison(value: string): string {
  const raw = value.trim();
  const match = /^(https?):\/\/([^/?#]+)([^?#]*)$/i.exec(raw);
  if (!match) return raw;

  const scheme = match[1].toLowerCase();
  const authority = match[2];
  if (authority.includes("@")) return raw;

  let host: string;
  let port: string | null = null;
  if (authority.startsWith("[")) {
    const close = authority.indexOf("]");
    if (close < 0) return raw;
    host = authority.slice(0, close + 1).toLowerCase();
    const suffix = authority.slice(close + 1);
    if (suffix) {
      if (!/^:\d+$/.test(suffix)) return raw;
      const parsedPort = Number.parseInt(suffix.slice(1), 10);
      if (parsedPort < 0 || parsedPort > 65535) return raw;
      port = String(parsedPort);
    }
  } else {
    const colon = authority.lastIndexOf(":");
    if (colon >= 0) {
      if (authority.indexOf(":") !== colon) return raw;
      const rawPort = authority.slice(colon + 1);
      if (!/^\d+$/.test(rawPort)) return raw;
      const parsedPort = Number.parseInt(rawPort, 10);
      if (parsedPort < 0 || parsedPort > 65535) return raw;
      host = authority.slice(0, colon).toLowerCase();
      port = String(parsedPort);
    } else {
      host = authority.toLowerCase();
    }
  }
  if (!host) return raw;

  const path = match[3].replace(/\/+$/, "");
  return `${scheme}://${host}${port === null ? "" : `:${port}`}${path}`;
}

/**
 * Whether saving would silently drop the stored provider credential.
 *
 * PR #34 binds an API key to the endpoint it was entered for: changing the
 * base URL without supplying a replacement clears the stored key server-side.
 * That is correct, but it must be stated before the manager saves, not
 * discovered afterwards when the connection test fails.
 */
export function willDropStoredApiKey(input: {
  savedBaseUrl: string | null;
  draftBaseUrl: string;
  apiKeyConfigured: boolean;
  replacementApiKey: string;
  clearApiKey: boolean;
}): boolean {
  if (!input.apiKeyConfigured) return false;
  if (input.clearApiKey) return false;
  if (input.replacementApiKey.trim()) return false;
  const saved = normalizeProviderBaseUrlForComparison(input.savedBaseUrl ?? "");
  const draft = normalizeProviderBaseUrlForComparison(input.draftBaseUrl);
  if (!draft) return Boolean(saved);
  return Boolean(saved) && saved !== draft;
}

/** TLS state as a short status phrase plus whether it is a warning. */
export function describeTls(network: NetworkStatus): { label: string; warn: boolean } {
  if (!network.available) {
    return { label: "Managed by the deployment", warn: false };
  }
  if (advertisedEndpointUsesHttp(network)) {
    return { label: "Advertised endpoint uses HTTP — client traffic is unencrypted", warn: true };
  }
  if (network.tls_enabled) {
    return { label: "Enabled — native HTTPS", warn: false };
  }
  if (network.advertised_url?.trim().toLowerCase().startsWith("https://")) {
    return { label: "Native TLS not configured — advertised endpoint uses HTTPS", warn: false };
  }
  // Plain HTTP is fine on loopback and a real risk once the socket is open to
  // a network, so the same fact is framed by its actual consequence.
  return isNetworkExposed(network)
    ? { label: "Not configured — traffic is unencrypted", warn: true }
    : { label: "Not configured — loopback only", warn: false };
}
