using System.Net;
using System.Net.Sockets;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace DoseHearth.Controller;

internal sealed class StoredNetworkConfig
{
    [JsonPropertyName("schema_version")]
    public int SchemaVersion { get; set; } = 1;

    // Must match the server schema default for an omitted field ("local").
    // The fresh-install phone-access default is handled in Load() instead.
    [JsonPropertyName("listen_mode")]
    public string ListenMode { get; set; } = "local";

    [JsonPropertyName("listen_address")]
    public string? ListenAddress { get; set; }

    [JsonPropertyName("port")]
    public int Port { get; set; } = 8765;

    [JsonPropertyName("advertised_url")]
    public string? AdvertisedUrl { get; set; }

    [JsonPropertyName("tls_certificate")]
    public string? TlsCertificate { get; set; }

    [JsonPropertyName("tls_private_key")]
    public string? TlsPrivateKey { get; set; }

    public static StoredNetworkConfig Load()
    {
        try
        {
            string path = Paths.NetworkConfig;
            if (!File.Exists(path))
            {
                // The Windows server writes network.json on first start with
                // listen_mode "all" (phone access default), so describe that
                // until the file exists.
                return new StoredNetworkConfig { ListenMode = "all" };
            }

            return JsonSerializer.Deserialize<StoredNetworkConfig>(File.ReadAllText(path))
                ?? new StoredNetworkConfig();
        }
        catch
        {
            return new StoredNetworkConfig();
        }
    }

    [JsonIgnore]
    public bool TlsEnabled =>
        !string.IsNullOrWhiteSpace(TlsCertificate) && !string.IsNullOrWhiteSpace(TlsPrivateKey);

    public string BrowserUrl()
    {
        if (!string.IsNullOrWhiteSpace(AdvertisedUrl))
        {
            return AdvertisedUrl!;
        }

        string scheme = TlsEnabled ? "https" : "http";
        string target = ListenMode == "address" && !string.IsNullOrWhiteSpace(ListenAddress)
            ? ListenAddress!
            : "127.0.0.1";
        if (IPAddress.TryParse(target, out IPAddress? ip) && ip.AddressFamily == AddressFamily.InterNetworkV6)
        {
            target = $"[{target}]";
        }
        return $"{scheme}://{target}:{Port}";
    }
}
