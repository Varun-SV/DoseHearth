using System.Diagnostics;
using System.ServiceProcess;
using System.Windows.Forms;

namespace DoseHearth.Controller;

internal static class Launcher
{
    private static readonly TimeSpan StartupTimeout = TimeSpan.FromSeconds(120);

    /// <summary>
    /// Opens DoseHearth in the default browser once the server answers, so the
    /// first page a family member sees is the app rather than a browser error.
    /// </summary>
    public static async Task OpenWhenReadyAsync(Action<string>? notify = null)
    {
        string url = StoredNetworkConfig.Load().BrowserUrl();
        if (!await Readiness.IsReadyAsync(url))
        {
            if (ServiceStatus() == ServiceControllerStatus.Stopped)
            {
                DialogResult start = MessageBox.Show(
                    "DoseHearth Server is stopped. Start it now?" + Environment.NewLine +
                    Environment.NewLine + "Windows will ask for permission.",
                    "DoseHearth",
                    MessageBoxButtons.YesNo,
                    MessageBoxIcon.Question
                );
                if (start != DialogResult.Yes)
                {
                    return;
                }
                LaunchElevated("--restart-service");
            }

            notify?.Invoke(
                "DoseHearth is starting. Your browser will open when it is ready " +
                "(the first start can take a minute)."
            );
            if (!await Readiness.WaitAsync(url, StartupTimeout))
            {
                DialogResult choice = MessageBox.Show(
                    $"DoseHearth Server did not respond at {url}." + Environment.NewLine +
                    $"Server status: {ServiceStatusText()}" + Environment.NewLine +
                    Environment.NewLine +
                    "Yes — open the browser anyway" + Environment.NewLine +
                    "No — open the log folder to see why" + Environment.NewLine +
                    "Cancel — do nothing",
                    "DoseHearth",
                    MessageBoxButtons.YesNoCancel,
                    MessageBoxIcon.Warning
                );
                if (choice == DialogResult.No)
                {
                    OpenLogs();
                }
                if (choice != DialogResult.Yes)
                {
                    return;
                }
            }
        }
        OpenUrl(url);
    }

    public static ServiceControllerStatus? ServiceStatus()
    {
        try
        {
            using ServiceController service = new("DoseHearth");
            service.Refresh();
            return service.Status;
        }
        catch
        {
            return null;
        }
    }

    public static string ServiceStatusText() =>
        ServiceStatus()?.ToString() ?? "not installed or unavailable";

    public static void OpenUrl(string url)
    {
        try
        {
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        }
        catch (Exception error)
        {
            MessageBox.Show(
                $"Could not open {url}.{Environment.NewLine}{Environment.NewLine}{error.Message}",
                "DoseHearth",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
        }
    }

    public static void OpenLogs()
    {
        try
        {
            Directory.CreateDirectory(Paths.LogsDirectory);
            Process.Start(new ProcessStartInfo(Paths.LogsDirectory) { UseShellExecute = true });
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "DoseHearth", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    public static void LaunchElevated(string arguments)
    {
        try
        {
            Process.Start(
                new ProcessStartInfo(Application.ExecutablePath, arguments)
                {
                    UseShellExecute = true,
                    Verb = "runas",
                }
            );
        }
        catch (System.ComponentModel.Win32Exception)
        {
            // UAC was cancelled.
        }
    }
}
