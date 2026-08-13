import { describe, expect, it } from "vitest";

import type { ServerStatus } from "./api";
import {
  describeListenPolicy,
  describeTls,
  formatHours,
  formatMinutes,
  isClientTransportUnencrypted,
  isNetworkExposed,
  reachableEndpoint,
  willDropStoredApiKey,
} from "./settingsFormat";

type NetworkStatus = ServerStatus["network"];

function network(overrides: Partial<NetworkStatus> = {}): NetworkStatus {
  return {
    available: true,
    unavailable_reason: null,
    managed_by: "host_administrator",
    listen_mode: "local",
    listen_address: null,
    effective_host: "127.0.0.1",
    port: 8765,
    advertised_url: null,
    browser_url: "http://127.0.0.1:8765",
    tls_enabled: false,
    tls_certificate_configured: false,
    tls_private_key_configured: false,
    detected_addresses: [],
    ...overrides,
  };
}

describe("describeListenPolicy", () => {
  it("names each implemented listen mode", () => {
    expect(describeListenPolicy(network({ listen_mode: "local" }))).toMatch(/this machine only/i);
    expect(describeListenPolicy(network({ listen_mode: "all" }))).toMatch(/all network interfaces/i);
    expect(
      describeListenPolicy(network({ listen_mode: "address", listen_address: "192.168.1.50" })),
    ).toContain("192.168.1.50");
  });

  it("does not claim a policy when the deployment owns networking", () => {
    const unavailable = network({ available: false, listen_mode: null, browser_url: null });
    expect(describeListenPolicy(unavailable)).toMatch(/deployment/i);
  });
});

describe("isNetworkExposed", () => {
  it("treats loopback as unexposed and any bound interface as exposed", () => {
    expect(isNetworkExposed(network({ listen_mode: "local" }))).toBe(false);
    expect(isNetworkExposed(network({ listen_mode: "all" }))).toBe(true);
    expect(
      isNetworkExposed(network({ listen_mode: "address", listen_address: "10.0.0.4" })),
    ).toBe(true);
  });

  it("never claims exposure it cannot verify", () => {
    expect(isNetworkExposed(network({ available: false, listen_mode: null }))).toBe(false);
  });
});

describe("isClientTransportUnencrypted", () => {
  it("warns for an advertised HTTP endpoint even when the native socket is loopback-only", () => {
    expect(
      isClientTransportUnencrypted(
        network({
          listen_mode: "local",
          advertised_url: "http://dosehearth.home.example",
          browser_url: "http://dosehearth.home.example",
        }),
      ),
    ).toBe(true);
  });

  it("does not treat advertised HTTPS over a loopback native socket as cleartext", () => {
    expect(
      isClientTransportUnencrypted(
        network({
          listen_mode: "local",
          advertised_url: "https://dosehearth.home.example",
          browser_url: "https://dosehearth.home.example",
        }),
      ),
    ).toBe(false);
  });

  it("still warns when native HTTP is network-exposed behind an advertised HTTPS proxy", () => {
    expect(
      isClientTransportUnencrypted(
        network({
          listen_mode: "all",
          effective_host: "0.0.0.0",
          advertised_url: "https://dosehearth.home.example",
          browser_url: "https://dosehearth.home.example",
          tls_enabled: false,
        }),
      ),
    ).toBe(true);
  });
});

describe("reachableEndpoint", () => {
  it("reports a specific network endpoint", () => {
    expect(
      reachableEndpoint(
        network({
          listen_mode: "address",
          listen_address: "192.168.1.50",
          effective_host: "192.168.1.50",
          browser_url: "http://192.168.1.50:8765",
        }),
      ),
    ).toBe("http://192.168.1.50:8765");
  });

  it("does not advertise loopback as a family-device endpoint", () => {
    expect(reachableEndpoint(network({ listen_mode: "local" }))).toBeNull();
  });

  it("does not expose the local wildcard fallback as a family-device endpoint", () => {
    expect(
      reachableEndpoint(
        network({
          listen_mode: "all",
          effective_host: "0.0.0.0",
          browser_url: "http://127.0.0.1:8765",
        }),
      ),
    ).toBeNull();
  });

  it("keeps an advertised URL authoritative on an all-interface bind", () => {
    expect(
      reachableEndpoint(
        network({
          listen_mode: "all",
          effective_host: "0.0.0.0",
          advertised_url: "https://dosehearth.home.example",
          browser_url: "https://dosehearth.home.example",
        }),
      ),
    ).toBe("https://dosehearth.home.example");
  });

  it("returns null rather than a placeholder when unavailable", () => {
    expect(reachableEndpoint(network({ available: false, browser_url: null }))).toBeNull();
  });
});

describe("describeTls", () => {
  it("does not warn about plain HTTP on loopback", () => {
    const result = describeTls(network({ listen_mode: "local", tls_enabled: false }));
    expect(result.warn).toBe(false);
    expect(result.label).toMatch(/loopback/i);
  });

  it("warns when unencrypted traffic is reachable from the network", () => {
    const result = describeTls(network({ listen_mode: "all", tls_enabled: false }));
    expect(result.warn).toBe(true);
    expect(result.label).toMatch(/unencrypted/i);
  });

  it("warns when the family-device endpoint is explicitly advertised over HTTP", () => {
    const result = describeTls(
      network({
        listen_mode: "local",
        tls_enabled: false,
        advertised_url: "http://dosehearth.home.example",
        browser_url: "http://dosehearth.home.example",
      }),
    );
    expect(result.warn).toBe(true);
    expect(result.label).toMatch(/advertised endpoint uses http/i);
  });

  it("accepts an advertised HTTPS endpoint over a loopback native socket", () => {
    const result = describeTls(
      network({
        listen_mode: "local",
        tls_enabled: false,
        advertised_url: "https://dosehearth.home.example",
        browser_url: "https://dosehearth.home.example",
      }),
    );
    expect(result.warn).toBe(false);
    expect(result.label).toMatch(/advertised endpoint uses https/i);
  });

  it("does not let advertised HTTPS hide a network-exposed native HTTP socket", () => {
    const result = describeTls(
      network({
        listen_mode: "all",
        effective_host: "0.0.0.0",
        tls_enabled: false,
        advertised_url: "https://dosehearth.home.example",
        browser_url: "https://dosehearth.home.example",
      }),
    );
    expect(result.warn).toBe(true);
    expect(result.label).toMatch(/unencrypted/i);
  });

  it("reports enabled TLS without a warning", () => {
    const result = describeTls(network({ listen_mode: "all", tls_enabled: true }));
    expect(result.warn).toBe(false);
    expect(result.label).toMatch(/enabled/i);
  });
});

describe("formatHours / formatMinutes", () => {
  it("formats durations with correct pluralisation", () => {
    expect(formatHours(1)).toBe("1 hour");
    expect(formatHours(12)).toBe("12 hours");
    expect(formatHours(0.5)).toBe("30 minutes");
    expect(formatMinutes(15)).toBe("15 minutes");
    expect(formatMinutes(1)).toBe("1 minute");
  });

  it("renders a dash instead of a nonsense duration", () => {
    expect(formatHours(0)).toBe("—");
    expect(formatMinutes(Number.NaN)).toBe("—");
  });
});

describe("willDropStoredApiKey", () => {
  const base = {
    savedBaseUrl: "https://provider-a.example/v1",
    draftBaseUrl: "https://provider-a.example/v1",
    apiKeyConfigured: true,
    replacementApiKey: "",
    clearApiKey: false,
  };

  it("warns when the endpoint changes and no replacement key is supplied", () => {
    expect(
      willDropStoredApiKey({ ...base, draftBaseUrl: "http://192.168.1.50:8000/v1" }),
    ).toBe(true);
  });

  it("stays quiet when the endpoint is unchanged", () => {
    expect(willDropStoredApiKey(base)).toBe(false);
  });

  it("stays quiet when a replacement key is supplied with the new endpoint", () => {
    expect(
      willDropStoredApiKey({
        ...base,
        draftBaseUrl: "http://192.168.1.50:8000/v1",
        replacementApiKey: "sk-new",
      }),
    ).toBe(false);
  });

  it("stays quiet when no key is stored, or removal is already explicit", () => {
    expect(
      willDropStoredApiKey({
        ...base,
        apiKeyConfigured: false,
        draftBaseUrl: "http://192.168.1.50:8000/v1",
      }),
    ).toBe(false);
    expect(
      willDropStoredApiKey({
        ...base,
        clearApiKey: true,
        draftBaseUrl: "http://192.168.1.50:8000/v1",
      }),
    ).toBe(false);
  });

  it("normalizes syntax the same way as the server before warning", () => {
    expect(willDropStoredApiKey({ ...base, draftBaseUrl: "  https://Provider-A.example/v1/  " }))
      .toBe(false);
  });

  it("still distinguishes an explicit port because the server preserves it", () => {
    expect(
      willDropStoredApiKey({ ...base, draftBaseUrl: "https://provider-a.example:443/v1" }),
    ).toBe(true);
  });

  it("warns when clearing a configured endpoint would destroy the stored key", () => {
    expect(willDropStoredApiKey({ ...base, draftBaseUrl: "" })).toBe(true);
  });
});
