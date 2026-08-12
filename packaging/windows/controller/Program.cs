using System.Diagnostics;
using System.Threading;
using System.Windows.Forms;

namespace DoseHearth.Controller;

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length == 2 && args[0] == "--apply-network")
        {
            return PrivilegedActions.ApplyNetwork(args[1]);
        }
        if (args.Length == 1 && args[0] == "--restart-service")
        {
            return PrivilegedActions.RestartServiceCommand();
        }
        if (args.Length == 1 && args[0] == "--open")
        {
            Process.Start(
                new ProcessStartInfo(StoredNetworkConfig.Load().BrowserUrl())
                {
                    UseShellExecute = true,
                }
            );
            return 0;
        }

        bool background = args.Length == 1 && args[0] == "--background";
        ApplicationConfiguration.Initialize();
        using Mutex mutex = new(true, @"Local\DoseHearth.Controller", out bool createdNew);
        if (!createdNew)
        {
            if (!background)
            {
                Process.Start(
                    new ProcessStartInfo(StoredNetworkConfig.Load().BrowserUrl())
                    {
                        UseShellExecute = true,
                    }
                );
            }
            return 0;
        }

        if (!background)
        {
            Process.Start(
                new ProcessStartInfo(StoredNetworkConfig.Load().BrowserUrl())
                {
                    UseShellExecute = true,
                }
            );
        }
        Application.Run(new TrayContext());
        return 0;
    }
}
