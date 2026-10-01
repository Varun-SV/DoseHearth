using System.Diagnostics;
using System.ServiceProcess;

namespace DoseHearth.ServiceHost;

internal sealed class DoseHearthService : ServiceBase
{
    private Process? _server;
    private StreamWriter? _logWriter;
    private readonly object _logLock = new();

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
        string logDirectory = Path.Combine(dataDirectory, "logs");
        Directory.CreateDirectory(logDirectory);
        string logPath = Path.Combine(logDirectory, "server.log");
        _logWriter = new StreamWriter(
            new FileStream(logPath, FileMode.Append, FileAccess.Write, FileShare.ReadWrite)
        )
        {
            AutoFlush = true,
        };
        WriteLog($"DoseHearth service starting child process from {installDirectory}");

        ProcessStartInfo startInfo = new()
        {
            FileName = executable,
            Arguments = $"serve --data-dir \"{dataDirectory}\"",
            WorkingDirectory = installDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        startInfo.Environment["DOSEHEARTH_DATA_DIR"] = dataDirectory;

        try
        {
            _server = new Process
            {
                StartInfo = startInfo,
                EnableRaisingEvents = true,
            };
            _server.OutputDataReceived += (_, eventArgs) =>
                WriteLog(eventArgs.Data, "stdout");
            _server.ErrorDataReceived += (_, eventArgs) =>
                WriteLog(eventArgs.Data, "stderr");
            _server.Exited += (_, _) =>
                WriteLog($"DoseHearth server child exited with code {_server?.ExitCode}.");
            if (!_server.Start())
            {
                throw new InvalidOperationException("DoseHearth server process did not start.");
            }
            _server.BeginOutputReadLine();
            _server.BeginErrorReadLine();
        }
        catch
        {
            DisposeLog();
            throw;
        }
    }

    protected override void OnStop() => StopServer();

    protected override void OnShutdown()
    {
        StopServer();
        base.OnShutdown();
    }

    private void StopServer()
    {
        try
        {
            if (_server is not null && !_server.HasExited)
            {
                _server.Kill(entireProcessTree: true);
                _server.WaitForExit(15_000);
            }
            _server?.Dispose();
            _server = null;
        }
        finally
        {
            DisposeLog();
        }
    }

    private void WriteLog(string? message, string stream = "service")
    {
        if (string.IsNullOrWhiteSpace(message))
        {
            return;
        }

        lock (_logLock)
        {
            _logWriter?.WriteLine(
                $"{DateTimeOffset.Now:O} [{stream}] {message}"
            );
        }
    }

    private void DisposeLog()
    {
        lock (_logLock)
        {
            _logWriter?.Flush();
            _logWriter?.Dispose();
            _logWriter = null;
        }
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
