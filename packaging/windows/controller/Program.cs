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

        ApplicationConfiguration.Initialize();
        if (args.Length == 1 && args[0] == "--open")
        {
            Launcher.OpenWhenReadyAsync().GetAwaiter().GetResult();
            return 0;
        }

        // --background: start the tray only (sign-in autostart).
        // no arguments or --show: start the tray if needed and open the app
        // once the server answers (Start menu shortcut and installer finish).
        bool background = args.Length == 1 && args[0] == "--background";
        using Mutex mutex = new(true, @"Local\DoseHearth.Controller", out bool createdNew);
        if (!createdNew)
        {
            if (!background)
            {
                Launcher.OpenWhenReadyAsync().GetAwaiter().GetResult();
            }
            return 0;
        }

        Application.Run(new TrayContext(openOnStart: !background));
        return 0;
    }
}
