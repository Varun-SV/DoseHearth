using System.Diagnostics;
using System.ServiceProcess;
using System.Text;
using System.Text.Json;
using System.Windows.Forms;

namespace DoseHearth.Controller;

internal static class PrivilegedActions
{
    public static int ApplyNetwork(string encoded)
    {
        try
        {
            string json = Encoding.UTF8.GetString(Convert.FromBase64String(encoded));
            StoredNetworkConfig config =
                JsonSerializer.Deserialize<StoredNetworkConfig>(json)
                ?? throw new InvalidOperationException("Network configuration was empty.");

            List<string> arguments = new()
            {
                "network",
                "set",
                "--data-dir",
                Paths.DataDirectory,
                "--listen-mode",
                config.ListenMode,
                "--port",
                config.Port.ToString(),
            };
            if (!string.IsNullOrWhiteSpace(config.ListenAddress))
            {
                arguments.Add("--listen-address");
                arguments.Add(config.ListenAddress);
            }
            if (!string.IsNullOrWhiteSpace(config.AdvertisedUrl))
            {
                arguments.Add("--advertised-url");
                arguments.Add(config.AdvertisedUrl);
            }
            else
            {
                arguments.Add("--clear-advertised-url");
            }

            bool hasCertificate = !string.IsNullOrWhiteSpace(config.TlsCertificate);
            bool hasPrivateKey = !string.IsNullOrWhiteSpace(config.TlsPrivateKey);
            if (hasCertificate != hasPrivateKey)
            {
                throw new InvalidOperationException(
                    "TLS certificate and TLS private key must be configured together."
                );
            }
            if (hasCertificate)
            {
                arguments.Add("--tls-certificate");
                arguments.Add(config.TlsCertificate!);
                arguments.Add("--tls-private-key");
                arguments.Add(config.TlsPrivateKey!);
            }
            else
            {
                arguments.Add("--clear-tls");
            }

            ProcessStartInfo start = new(Paths.ServerExecutable)
            {
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
            };
            foreach (string argument in arguments)
            {
                start.ArgumentList.Add(argument);
            }

            using Process process = Process.Start(start)
                ?? throw new InvalidOperationException("Could not start DoseHearth network helper.");
            string stderr = process.StandardError.ReadToEnd();
            process.WaitForExit();
            if (process.ExitCode != 0)
            {
                throw new InvalidOperationException(
                    string.IsNullOrWhiteSpace(stderr) ? "Network configuration was rejected." : stderr.Trim()
                );
            }

            RestartService();
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(
                error.Message,
                "DoseHearth network settings",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }

    public static int RestartServiceCommand()
    {
        try
        {
            RestartService();
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(
                error.Message,
                "DoseHearth",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }

    private static void RestartService()
    {
        using ServiceController service = new("DoseHearth");
        service.Refresh();
        if (service.Status != ServiceControllerStatus.Stopped &&
            service.Status != ServiceControllerStatus.StopPending)
        {
            service.Stop();
        }
        if (service.Status != ServiceControllerStatus.Stopped)
        {
            service.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(30));
        }
        service.Start();
        service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(30));
    }
}
