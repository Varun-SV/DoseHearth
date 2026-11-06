using System.Diagnostics;

namespace DoseHearth.ServiceHost;

/// <summary>
/// Inbound Windows Firewall rules that let household phones reach the server.
///
/// Rules are scoped to the server executable rather than a port, so changing
/// the port in Network settings keeps working. They allow Private and Domain
/// networks from any address, and any network profile only from Tailscale's
/// address ranges, so a laptop on public Wi-Fi is not exposed while a phone
/// connected through Tailscale still works wherever it is.
/// </summary>
internal static class FirewallRules
{
    private const string PrivateRuleName = "DoseHearth Server (Private network)";
    private const string TailscaleRuleName = "DoseHearth Server (Tailscale)";
    private const string TailscaleRanges = "100.64.0.0/10,fd7a:115c:a1e0::/48";

    public static void Ensure(string serverExecutable, Action<string> log)
    {
        try
        {
            // Delete then add keeps the rules idempotent and corrects a stale
            // program path after the install folder moves.
            Remove(log);
            Add(
                $"name=\"{PrivateRuleName}\" dir=in action=allow enable=yes protocol=TCP " +
                $"profile=private,domain program=\"{serverExecutable}\" " +
                "description=\"Lets household devices reach DoseHearth Server.\"",
                log
            );
            Add(
                $"name=\"{TailscaleRuleName}\" dir=in action=allow enable=yes protocol=TCP " +
                $"profile=any remoteip={TailscaleRanges} program=\"{serverExecutable}\" " +
                "description=\"Lets household devices on Tailscale reach DoseHearth Server.\"",
                log
            );
        }
        catch (Exception error)
        {
            log($"Could not configure Windows Firewall rules: {error.Message}");
        }
    }

    public static void Remove(Action<string> log)
    {
        foreach (string name in new[] { PrivateRuleName, TailscaleRuleName })
        {
            // netsh exits non-zero when no rule matches, which is fine here.
            Run($"advfirewall firewall delete rule name=\"{name}\"", log, reportFailure: false);
        }
    }

    private static void Add(string ruleArguments, Action<string> log)
    {
        Run($"advfirewall firewall add rule {ruleArguments}", log, reportFailure: true);
    }

    private static void Run(string arguments, Action<string> log, bool reportFailure)
    {
        string netsh = Path.Combine(Environment.SystemDirectory, "netsh.exe");
        ProcessStartInfo start = new(netsh, arguments)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        using Process? process = Process.Start(start);
        if (process is null)
        {
            log("Could not start netsh to configure Windows Firewall.");
            return;
        }
        // Drain both pipes asynchronously so a stalled netsh cannot block a
        // synchronous read past the timeout (the MSI runs removal as a
        // synchronous deferred action, so a hang here would hang uninstall).
        Task<string> stdout = process.StandardOutput.ReadToEndAsync();
        Task<string> stderr = process.StandardError.ReadToEndAsync();
        if (!process.WaitForExit(20_000))
        {
            try
            {
                process.Kill(entireProcessTree: true);
            }
            catch
            {
                // Best effort: the rule state is reported below either way.
            }
            log($"netsh timed out: {arguments}");
            return;
        }
        Task.WaitAll(new Task[] { stdout, stderr }, 5_000);
        if (process.ExitCode != 0 && reportFailure)
        {
            string output = (stdout.IsCompletedSuccessfully ? stdout.Result : "") +
                (stderr.IsCompletedSuccessfully ? stderr.Result : "");
            log($"netsh failed ({process.ExitCode}): {output.Trim()}");
        }
    }
}
