using System.Drawing;
using System.Net;
using System.Net.Sockets;
using System.ServiceProcess;
using System.Windows.Forms;

namespace DoseHearth.Controller;

internal sealed class TrayContext : ApplicationContext
{
    private readonly NotifyIcon _icon;
    private readonly ToolStripMenuItem _status;
    private readonly ToolStripMenuItem _addresses;
    private readonly System.Windows.Forms.Timer _timer;
    private bool _probing;

    public TrayContext(bool openOnStart)
    {
        _status = new ToolStripMenuItem("Server: checking…") { Enabled = false };
        _addresses = new ToolStripMenuItem("Phone addresses");

        ContextMenuStrip menu = new();
        menu.Items.Add(_status);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Open DoseHearth", null, (_, _) => OpenDoseHearth());
        menu.Items.Add(_addresses);
        menu.Items.Add("Network settings…", null, (_, _) => ShowNetworkSettings());
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Restart server", null, (_, _) => Launcher.LaunchElevated("--restart-service"));
        menu.Items.Add("View logs", null, (_, _) => Launcher.OpenLogs());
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

        if (openOnStart)
        {
            OpenDoseHearth();
        }
    }

    private async void RefreshStatus()
    {
        if (_probing)
        {
            return;
        }
        _probing = true;
        try
        {
            ServiceControllerStatus? status = Launcher.ServiceStatus();
            if (status is null)
            {
                _status.Text = "Server: unavailable";
                return;
            }
            if (status != ServiceControllerStatus.Running)
            {
                _status.Text = $"Server: {status}";
                return;
            }
            bool ready = await Readiness.IsReadyAsync(StoredNetworkConfig.Load().BrowserUrl());
            _status.Text = ready ? "Server: running" : "Server: starting…";
        }
        catch
        {
            _status.Text = "Server: unavailable";
        }
        finally
        {
            _probing = false;
        }
    }

    private void RefreshAddressMenu()
    {
        _addresses.DropDownItems.Clear();
        StoredNetworkConfig config = StoredNetworkConfig.Load();
        bool hasAdvertisedUrl = !string.IsNullOrWhiteSpace(config.AdvertisedUrl);
        if (config.ListenMode == "local" && hasAdvertisedUrl)
        {
            // Loopback bind behind a reverse proxy: the advertised URL is the
            // reachable endpoint, so offer it instead of the loopback warning.
            string advertised = config.AdvertisedUrl!.TrimEnd('/');
            _addresses.DropDownItems.Add(new ToolStripMenuItem("Click the address to copy it for the phone app")
            {
                Enabled = false,
            });
            ToolStripMenuItem proxied = new($"{advertised}   (Advertised)");
            proxied.Click += (_, _) => CopyAddress(advertised);
            _addresses.DropDownItems.Add(proxied);
            return;
        }
        if (config.ListenMode == "local")
        {
            _addresses.DropDownItems.Add(new ToolStripMenuItem(
                "Phones cannot connect: the server only accepts this PC")
            {
                Enabled = false,
            });
            _addresses.DropDownItems.Add(
                "Change in Network settings…",
                null,
                (_, _) => ShowNetworkSettings()
            );
            return;
        }

        string scheme = config.TlsEnabled ? "https" : "http";
        List<(string Label, string Url)> entries = new();
        if (!string.IsNullOrWhiteSpace(config.AdvertisedUrl))
        {
            entries.Add(("Advertised", config.AdvertisedUrl!.TrimEnd('/')));
        }
        else if (config.ListenMode == "address" &&
                 !string.IsNullOrWhiteSpace(config.ListenAddress) &&
                 !IPAddress.TryParse(config.ListenAddress, out _))
        {
            // A hostname bind target never equals a detected IP literal, so
            // offer the configured hostname itself as the phone address.
            entries.Add(("Configured hostname", $"{scheme}://{config.ListenAddress}:{config.Port}"));
        }
        foreach ((string name, string address) in NetworkAddresses.Detect())
        {
            if (!IPAddress.TryParse(address, out IPAddress? ip) ||
                ip.AddressFamily != AddressFamily.InterNetwork)
            {
                // IPv6 addresses are long and rarely what a phone needs.
                continue;
            }
            if (config.ListenMode == "address" && address != config.ListenAddress)
            {
                continue;
            }
            string label = NetworkAddresses.IsTailscale(name, ip) ? "Tailscale (works away from home)" : name;
            entries.Add((label, $"{scheme}://{address}:{config.Port}"));
        }

        if (entries.Count == 0)
        {
            _addresses.DropDownItems.Add(new ToolStripMenuItem("No network connection found")
            {
                Enabled = false,
            });
            return;
        }

        _addresses.DropDownItems.Add(new ToolStripMenuItem("Click an address to copy it for the phone app")
        {
            Enabled = false,
        });
        foreach ((string label, string url) in entries)
        {
            ToolStripMenuItem item = new($"{url}   ({label})");
            item.Click += (_, _) => CopyAddress(url);
            _addresses.DropDownItems.Add(item);
        }
    }

    private void CopyAddress(string url)
    {
        try
        {
            Clipboard.SetText(url);
            _icon.ShowBalloonTip(1800, "DoseHearth", $"Copied {url}", ToolTipIcon.Info);
        }
        catch
        {
            // Clipboard access is best-effort; the address remains visible in the menu.
        }
    }

    private async void OpenDoseHearth()
    {
        await Launcher.OpenWhenReadyAsync(message =>
            _icon.ShowBalloonTip(4000, "DoseHearth", message, ToolTipIcon.Info));
    }

    private static void ShowNetworkSettings()
    {
        using NetworkSettingsForm form = new();
        form.ShowDialog();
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
