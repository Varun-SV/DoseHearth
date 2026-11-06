using System.Diagnostics;
using System.ServiceProcess;

namespace DoseHearth.ServiceHost;

internal sealed class DoseHearthService : ServiceBase
{
    private Process? _server;
    private StreamWriter? _logWriter;
    private readonly object _logLock = new();
    private bool _stopping;
    // Serializes shutdown with delayed restarts so no child can be launched
    // after StopServer has finished (it would outlive the service and hold
    // the port, breaking the next start).
    private readonly object _lifecycleLock = new();
    private string _installDirectory = AppContext.BaseDirectory;
    private string _dataDirectory = "";
    private readonly Queue<DateTimeOffset> _recentRestarts = new();
    private const int MaxRestartsPerWindow = 5;
    private static readonly TimeSpan RestartWindow = TimeSpan.FromMinutes(10);

    public DoseHearthService()
    {
        ServiceName = "DoseHearth";
        CanStop = true;
        CanShutdown = true;
        AutoLog = true;
    }

    protected override void OnStart(string[] args)
    {
        _stopping = false;
        _installDirectory = AppContext.BaseDirectory;
        _dataDirectory = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
            "DoseHearth"
        );
        Directory.CreateDirectory(_dataDirectory);
        string logDirectory = Path.Combine(_dataDirectory, "logs");
        Directory.CreateDirectory(logDirectory);
        string logPath = Path.Combine(logDirectory, "server.log");
        _logWriter = new StreamWriter(
            new FileStream(logPath, FileMode.Append, FileAccess.Write, FileShare.ReadWrite)
        )
        {
            AutoFlush = true,
        };
        WriteLog($"DoseHearth service starting child process from {_installDirectory}");

        // Firewall rules are refreshed off the SCM start path: netsh is quick,
        // but a slow policy store must never make Windows time out the start.
        string executable = Path.Combine(_installDirectory, "dosehearth-server.exe");
        Task.Run(() => FirewallRules.Ensure(executable, message => WriteLog(message, "firewall")));

        try
        {
            StartServerProcess();
        }
        catch (Exception error)
        {
            WriteLog($"DoseHearth server child failed to start: {error}");
            _stopping = true;
            try
            {
                if (_server is not null && !_server.HasExited)
                {
                    _server.Kill(entireProcessTree: true);
                    _server.WaitForExit(15_000);
                }
            }
            catch (Exception cleanupError)
            {
                WriteLog($"Could not clean up server child after startup failure: {cleanupError}");
            }
            finally
            {
                _server?.Dispose();
                _server = null;
                DisposeLog();
            }
            throw;
        }
    }

    private void StartServerProcess()
    {
        string executable = Path.Combine(_installDirectory, "dosehearth-server.exe");
        ProcessStartInfo startInfo = new()
        {
            FileName = executable,
            Arguments = $"serve --data-dir \"{_dataDirectory}\"",
            WorkingDirectory = _installDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        startInfo.Environment["DOSEHEARTH_DATA_DIR"] = _dataDirectory;

        Process server = new()
        {
            StartInfo = startInfo,
            EnableRaisingEvents = true,
        };
        server.OutputDataReceived += (_, eventArgs) => WriteLog(eventArgs.Data, "stdout");
        server.ErrorDataReceived += (_, eventArgs) => WriteLog(eventArgs.Data, "stderr");
        server.Exited += (_, _) => HandleUnexpectedServerExit(server);
        _server = server;
        if (!server.Start())
        {
            throw new InvalidOperationException("DoseHearth server process did not start.");
        }
        server.BeginOutputReadLine();
        server.BeginErrorReadLine();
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
            lock (_lifecycleLock)
            {
                _stopping = true;
                if (_server is not null && !_server.HasExited)
                {
                    _server.Kill(entireProcessTree: true);
                    _server.WaitForExit(15_000);
                }
                _server?.Dispose();
                _server = null;
            }
        }
        finally
        {
            DisposeLog();
        }
    }

    private void HandleUnexpectedServerExit(Process exited)
    {
        int childExitCode = 1;
        try
        {
            childExitCode = exited.ExitCode;
        }
        catch
        {
            childExitCode = 1;
        }

        WriteLog($"DoseHearth server child exited with code {childExitCode}.");
        if (_stopping || !ReferenceEquals(exited, _server))
        {
            return;
        }

        // A crash (for example a transient port or file lock conflict at boot)
        // should not leave the family without a server until someone notices.
        // Restart a bounded number of times with backoff; only a persistent
        // failure stops the service so the tray shows the real state.
        DateTimeOffset now = DateTimeOffset.Now;
        while (_recentRestarts.Count > 0 && now - _recentRestarts.Peek() > RestartWindow)
        {
            _recentRestarts.Dequeue();
        }
        if (_recentRestarts.Count < MaxRestartsPerWindow)
        {
            _recentRestarts.Enqueue(now);
            int attempt = _recentRestarts.Count;
            TimeSpan delay = TimeSpan.FromSeconds(Math.Min(60, 5 * attempt));
            WriteLog($"Restarting DoseHearth server in {delay.TotalSeconds:0} s (attempt {attempt} of {MaxRestartsPerWindow}).");
            Task.Delay(delay).ContinueWith(_ =>
            {
                bool failed = false;
                lock (_lifecycleLock)
                {
                    // Re-checked under the lock: StopServer sets _stopping and
                    // tears down while holding it, so a restart either runs
                    // fully before shutdown (and is then killed by it) or not
                    // at all.
                    if (_stopping)
                    {
                        return;
                    }
                    try
                    {
                        exited.Dispose();
                        StartServerProcess();
                    }
                    catch (Exception error)
                    {
                        WriteLog($"Restarting the DoseHearth server failed: {error.Message}");
                        failed = true;
                    }
                }
                if (failed)
                {
                    // Stop() re-enters StopServer, which takes the lock.
                    StopAfterFailure(childExitCode);
                }
            });
            return;
        }

        WriteLog("DoseHearth server keeps exiting; stopping the service. See the lines above for the cause.");
        StopAfterFailure(childExitCode);
    }

    private void StopAfterFailure(int childExitCode)
    {
        // The SCM-visible service must not remain "Running" after the actual
        // HTTP server has died. Preserve a non-zero failure code and stop the
        // wrapper so the tray controller and operators see the real state.
        ExitCode = childExitCode == 0 ? 1 : childExitCode;
        try
        {
            Stop();
        }
        catch (Exception error)
        {
            WriteLog($"Could not stop service after child exit: {error.Message}");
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
    private static int Main(string[] args)
    {
        // Invoked by the MSI (deferred, as LocalSystem) during uninstall. That
        // context is not interactive, so check arguments before SCM dispatch.
        if (args.Length == 1 && args[0] == "--remove-firewall-rules")
        {
            FirewallRules.Remove(message => Console.Error.WriteLine(message));
            return 0;
        }

        if (Environment.UserInteractive)
        {
            Console.Error.WriteLine("DoseHearth.Service is installed and controlled by Windows SCM.");
            return 0;
        }

        ServiceBase.Run(new DoseHearthService());
        return 0;
    }
}
