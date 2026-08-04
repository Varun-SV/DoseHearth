using System.Diagnostics;
using System.ServiceProcess;

namespace DoseHearth.ServiceHost;

internal sealed class DoseHearthService : ServiceBase
{
    private Process? _server;

    public DoseHearthService()
    {
        ServiceName = "DoseHearth";
        CanStop = true;
        CanShutdown = true;
        AutoLog = true;
    }

    protected override void OnStart(string[] args)
    {
        string installDirectory = AppContext.BaseDirectory;
        string executable = Path.Combine(installDirectory, "dosehearth-server.exe");
        string dataDirectory = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
            "DoseHearth"
        );
        Directory.CreateDirectory(dataDirectory);

        ProcessStartInfo startInfo = new()
        {
            FileName = executable,
            Arguments = $"serve --data-dir \"{dataDirectory}\"",
            WorkingDirectory = installDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        startInfo.Environment["DOSEHEARTH_DATA_DIR"] = dataDirectory;
        _server = Process.Start(startInfo)
            ?? throw new InvalidOperationException("DoseHearth server process did not start.");
    }

    protected override void OnStop() => StopServer();

    protected override void OnShutdown()
    {
        StopServer();
        base.OnShutdown();
    }

    private void StopServer()
    {
        if (_server is null || _server.HasExited)
        {
            return;
        }

        _server.Kill(entireProcessTree: true);
        _server.WaitForExit(15_000);
        _server.Dispose();
        _server = null;
    }
}

internal static class Program
{
    private static void Main()
    {
        if (Environment.UserInteractive)
        {
            Console.Error.WriteLine("DoseHearth.Service is installed and controlled by Windows SCM.");
            return;
        }

        ServiceBase.Run(new DoseHearthService());
    }
}
