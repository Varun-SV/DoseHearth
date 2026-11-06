using System.Net.Http;

namespace DoseHearth.Controller;

/// <summary>
/// Waits for the local DoseHearth server to answer HTTP before a browser is
/// opened. On first start the server unpacks, migrates its database, and may
/// be scanned by antivirus, so opening the browser immediately used to show
/// "This site can't be reached" even though nothing was wrong.
/// </summary>
internal static class Readiness
{
    public static async Task<bool> IsReadyAsync(string baseUrl, CancellationToken cancellation = default)
    {
        using HttpClientHandler handler = new()
        {
            // This probe only reads a public status endpoint on this machine.
            // Accept a self-signed household certificate so TLS setups work.
            ServerCertificateCustomValidationCallback = (_, _, _, _) => true,
            UseProxy = false,
        };
        using HttpClient client = new(handler) { Timeout = TimeSpan.FromSeconds(3) };
        try
        {
            using HttpResponseMessage response = await client.GetAsync(
                baseUrl.TrimEnd('/') + "/api/v1/setup/status",
                cancellation
            );
            return (int)response.StatusCode < 500;
        }
        catch (Exception) when (!cancellation.IsCancellationRequested)
        {
            return false;
        }
    }

    public static async Task<bool> WaitAsync(string baseUrl, TimeSpan timeout)
    {
        DateTime deadline = DateTime.UtcNow + timeout;
        while (DateTime.UtcNow < deadline)
        {
            if (await IsReadyAsync(baseUrl))
            {
                return true;
            }
            await Task.Delay(1500);
        }
        return await IsReadyAsync(baseUrl);
    }
}
