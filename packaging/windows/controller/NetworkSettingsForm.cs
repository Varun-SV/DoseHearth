using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Windows.Forms;

namespace DoseHearth.Controller;

internal sealed class NetworkSettingsForm : Form
{
    private readonly ComboBox _mode;
    private readonly TextBox _address;
    private readonly NumericUpDown _port;
    private readonly TextBox _advertised;
    private readonly TextBox _certificate;
    private readonly TextBox _privateKey;
    private readonly Label _warning;
    private readonly ListBox _detected;

    public NetworkSettingsForm()
    {
        Text = "DoseHearth network settings";
        Width = 700;
        Height = 650;
        MinimumSize = new Size(620, 560);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.Sizable;
        MaximizeBox = false;

        StoredNetworkConfig config = StoredNetworkConfig.Load();

        TableLayoutPanel layout = new()
        {
            Dock = DockStyle.Fill,
            Padding = new Padding(18),
            ColumnCount = 2,
            RowCount = 10,
            AutoScroll = true,
        };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 190));
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));

        Label intro = new()
        {
            AutoSize = true,
            MaximumSize = new Size(620, 0),
            Text = "Choose where DoseHearth listens. VPN products are not special-cased: any " +
                   "active adapter, private LAN, DNS hostname, reverse proxy, or routable address can be used.",
        };
        layout.Controls.Add(intro, 0, 0);
        layout.SetColumnSpan(intro, 2);

        _mode = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Fill };
        _mode.Items.AddRange(new object[]
        {
            "Local only",
            "All interfaces",
            "Specific address or hostname",
        });
        _mode.SelectedIndex = config.ListenMode switch
        {
            "all" => 1,
            "address" => 2,
            _ => 0,
        };
        _mode.SelectedIndexChanged += (_, _) => UpdateEnabledState();
        AddRow(layout, 1, "Listen policy", _mode);

        _address = new TextBox { Dock = DockStyle.Fill, Text = config.ListenAddress ?? "" };
        AddRow(layout, 2, "Address / hostname", _address);

        _port = new NumericUpDown
        {
            Dock = DockStyle.Left,
            Minimum = 1,
            Maximum = 65535,
            Value = Math.Clamp(config.Port, 1, 65535),
            Width = 120,
        };
        AddRow(layout, 3, "Port", _port);

        _advertised = new TextBox { Dock = DockStyle.Fill, Text = config.AdvertisedUrl ?? "" };
        AddRow(layout, 4, "Advertised URL", _advertised);

        _certificate = new TextBox { Dock = DockStyle.Fill, Text = config.TlsCertificate ?? "" };
        AddRow(layout, 5, "TLS certificate", _certificate);

        _privateKey = new TextBox { Dock = DockStyle.Fill, Text = config.TlsPrivateKey ?? "" };
        AddRow(layout, 6, "TLS private key", _privateKey);

        _warning = new Label
        {
            AutoSize = true,
            MaximumSize = new Size(620, 0),
            ForeColor = SystemColors.GrayText,
        };
        layout.Controls.Add(_warning, 0, 7);
        layout.SetColumnSpan(_warning, 2);

        _detected = new ListBox { Dock = DockStyle.Fill, Height = 130 };
        foreach ((string name, string address) in NetworkAddresses.Detect())
        {
            _detected.Items.Add($"{name} — {address}");
        }
        GroupBox detectedGroup = new()
        {
            Text = "Active addresses detected by Windows (read-only)",
            Dock = DockStyle.Fill,
            Height = 165,
        };
        detectedGroup.Controls.Add(_detected);
        layout.Controls.Add(detectedGroup, 0, 8);
        layout.SetColumnSpan(detectedGroup, 2);

        FlowLayoutPanel actions = new()
        {
            FlowDirection = FlowDirection.RightToLeft,
            Dock = DockStyle.Fill,
            AutoSize = true,
        };
        Button save = new() { Text = "Save and restart", AutoSize = true };
        Button cancel = new() { Text = "Cancel", AutoSize = true };
        save.Click += (_, _) => Save();
        cancel.Click += (_, _) => Close();
        actions.Controls.Add(save);
        actions.Controls.Add(cancel);
        layout.Controls.Add(actions, 0, 9);
        layout.SetColumnSpan(actions, 2);

        Controls.Add(layout);
        UpdateEnabledState();
    }

    private static void AddRow(TableLayoutPanel layout, int row, string label, Control control)
    {
        layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        Label caption = new()
        {
            Text = label,
            AutoSize = true,
            Padding = new Padding(0, 7, 0, 0),
        };
        layout.Controls.Add(caption, 0, row);
        layout.Controls.Add(control, 1, row);
    }

    private void UpdateEnabledState()
    {
        _address.Enabled = _mode.SelectedIndex == 2;
        bool external = _mode.SelectedIndex != 0;
        _warning.Text = external
            ? "External listening makes the service reachable wherever routing and the operating-system " +
              "firewall permit. DoseHearth does not treat a VPN or LAN as authentication. Use HTTPS " +
              "(native certificate or reverse proxy) for authenticated mobile access."
            : "Local only keeps the server on loopback. This is the safest default.";
    }

    private void Save()
    {
        string mode = _mode.SelectedIndex switch
        {
            1 => "all",
            2 => "address",
            _ => "local",
        };
        string? address = mode == "address" ? NullIfBlank(_address.Text) : null;
        if (mode == "address" && address is null)
        {
            ShowValidation("Enter an IP address or hostname for the specific-address policy.");
            return;
        }

        string? advertised = NullIfBlank(_advertised.Text);
        if (advertised is not null)
        {
            if (!Uri.TryCreate(advertised, UriKind.Absolute, out Uri? uri) ||
                (uri.Scheme != Uri.UriSchemeHttp && uri.Scheme != Uri.UriSchemeHttps) ||
                uri.UserInfo.Length != 0 ||
                (uri.AbsolutePath != "/" && uri.AbsolutePath.Length != 0) ||
                uri.Query.Length != 0 ||
                uri.Fragment.Length != 0)
            {
                ShowValidation("Advertised URL must be a root http:// or https:// URL without credentials, query, or fragment.");
                return;
            }
        }

        string? certificate = NullIfBlank(_certificate.Text);
        string? privateKey = NullIfBlank(_privateKey.Text);
        if ((certificate is null) != (privateKey is null))
        {
            ShowValidation("TLS certificate and TLS private key must be configured together.");
            return;
        }
        if (certificate is not null && !File.Exists(certificate))
        {
            ShowValidation("The TLS certificate file does not exist.");
            return;
        }
        if (privateKey is not null && !File.Exists(privateKey))
        {
            ShowValidation("The TLS private key file does not exist.");
            return;
        }

        StoredNetworkConfig config = new()
        {
            ListenMode = mode,
            ListenAddress = address,
            Port = Decimal.ToInt32(_port.Value),
            AdvertisedUrl = advertised,
            TlsCertificate = certificate,
            TlsPrivateKey = privateKey,
        };

        string json = JsonSerializer.Serialize(config);
        string encoded = Convert.ToBase64String(Encoding.UTF8.GetBytes(json));
        try
        {
            using Process? process = Process.Start(
                new ProcessStartInfo(Application.ExecutablePath, $"--apply-network {encoded}")
                {
                    UseShellExecute = true,
                    Verb = "runas",
                }
            );
            if (process is null)
            {
                ShowValidation("Could not start the privileged network configuration helper.");
                return;
            }
            process.WaitForExit();
            if (process.ExitCode == 0)
            {
                MessageBox.Show(
                    "Network settings were saved and the DoseHearth service was restarted.",
                    "DoseHearth",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Information
                );
                Close();
            }
        }
        catch (System.ComponentModel.Win32Exception)
        {
            // UAC was cancelled.
        }
    }

    private static string? NullIfBlank(string value)
    {
        string stripped = value.Trim();
        return stripped.Length == 0 ? null : stripped;
    }

    private static void ShowValidation(string message)
    {
        MessageBox.Show(message, "DoseHearth network settings", MessageBoxButtons.OK, MessageBoxIcon.Warning);
    }
}
