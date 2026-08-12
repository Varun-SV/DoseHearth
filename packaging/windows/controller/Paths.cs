namespace DoseHearth.Controller;

internal static class Paths
{
    public static readonly string InstallDirectory = AppContext.BaseDirectory;
    public static readonly string DataDirectory = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
        "DoseHearth"
    );
    public static readonly string NetworkConfig = Path.Combine(DataDirectory, "network.json");
    public static readonly string ServerExecutable = Path.Combine(InstallDirectory, "dosehearth-server.exe");
    public static readonly string LogsDirectory = Path.Combine(DataDirectory, "logs");
}
