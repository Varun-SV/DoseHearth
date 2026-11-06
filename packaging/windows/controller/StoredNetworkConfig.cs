using System.Net;
using System.Net.Sockets;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace DoseHearth.Controller;

internal sealed class StoredNetworkConfig
{
    [JsonPropertyName("schema_version")]
    public int SchemaVersion { get; set; } = 1;

    // Matches the Windows server default: listen on the network so phones can
    // connect (firewall rules limit this to Private networks and Tailscale).
    [JsonPropertyName("listen_mode")]
    public string ListenMode { get; set; } = "all";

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
                return new StoredNetworkConfig();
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
