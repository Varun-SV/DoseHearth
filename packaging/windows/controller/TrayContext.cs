using System.Diagnostics;
using System.Drawing;
using System.ServiceProcess;
using System.Windows.Forms;

namespace DoseHearth.Controller;

internal sealed class TrayContext : ApplicationContext
{
    private readonly NotifyIcon _icon;
    private readonly ToolStripMenuItem _status;
    private readonly ToolStripMenuItem _addresses;
    private readonly System.Windows.Forms.Timer _timer;

    public TrayContext()
    {
        _status = new ToolStripMenuItem("Server: checking…") { Enabled = false };
        _addresses = new ToolStripMenuItem("Detected network addresses");

        ContextMenuStrip menu = new();
        menu.Items.Add(_status);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Open DoseHearth", null, (_, _) => OpenDoseHearth());
        menu.Items.Add("Network settings…", null, (_, _) => ShowNetworkSettings());
        menu.Items.Add(_addresses);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Restart server", null, (_, _) => LaunchElevated("--restart-service"));
        menu.Items.Add("View logs", null, (_, _) => OpenLogs());
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Quit controller", null, (_, _) => ExitThread());
        menu.Opening += (_, _) => RefreshAddressMenu();

        _icon = new NotifyIcon
        {
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath) ?? SystemIcons.Information,
            Text = "DoseHearth Server",
            ContextMenuStrip = menu,
            Visible = true,
        };
        _icon.DoubleClick += (_, _) => OpenDoseHearth();

        _timer = new System.Windows.Forms.Timer { Interval = 5000 };
        _timer.Tick += (_, _) => RefreshStatus();
        _timer.Start();
        RefreshStatus();
        RefreshAddressMenu();
    }

    private void RefreshStatus()
    {
        try
        {
            using ServiceController service = new("DoseHearth");
            service.Refresh();
            _status.Text = $"Server: {service.Status}";
        }
        catch
        {
            _status.Text = "Server: unavailable";
        }
    }

    private void RefreshAddressMenu()
    {
        _addresses.DropDownItems.Clear();
        List<(string Name, string Address)> entries = NetworkAddresses.Detect();
        if (entries.Count == 0)
        {
            _addresses.DropDownItems.Add(new ToolStripMenuItem("No active non-loopback addresses")
            {
                Enabled = false,
            });
            return;
        }

        foreach ((string name, string address) in entries)
        {
            ToolStripMenuItem item = new($"{name} — {address}");
            item.Click += (_, _) =>
            {
                try
                {
                    Clipboard.SetText(address);
                    _icon.ShowBalloonTip(
                        1800,
                        "DoseHearth",
                        $"Copied {address}",
                        ToolTipIcon.Info
                    );
                }
                catch
                {
                    // Clipboard access is best-effort; the address remains visible in the menu.
                }
            };
            _addresses.DropDownItems.Add(item);
        }
    }

    private static void OpenDoseHearth()
    {
        OpenUrl(StoredNetworkConfig.Load().BrowserUrl());
    }

    private static void ShowNetworkSettings()
    {
        using NetworkSettingsForm form = new();
        form.ShowDialog();
    }

    private static void OpenLogs()
    {
        Directory.CreateDirectory(Paths.LogsDirectory);
        Process.Start(new ProcessStartInfo(Paths.LogsDirectory) { UseShellExecute = true });
    }

    private static void OpenUrl(string url)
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

    private static void LaunchElevated(string arguments)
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

    protected override void ExitThreadCore()
    {
        _timer.Stop();
        _timer.Dispose();
        _icon.Visible = false;
        _icon.Dispose();
        base.ExitThreadCore();
    }
}
