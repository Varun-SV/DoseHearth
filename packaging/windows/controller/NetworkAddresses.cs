using System.Net;
using System.Net.NetworkInformation;

namespace DoseHearth.Controller;

internal static class NetworkAddresses
{
    public static List<(string Name, string Address)> Detect()
    {
        List<(string Name, string Address)> result = new();
        foreach (NetworkInterface adapter in NetworkInterface.GetAllNetworkInterfaces())
        {
            if (adapter.OperationalStatus != OperationalStatus.Up ||
                adapter.NetworkInterfaceType == NetworkInterfaceType.Loopback)
            {
                continue;
            }

            foreach (UnicastIPAddressInformation unicast in adapter.GetIPProperties().UnicastAddresses)
            {
                IPAddress address = unicast.Address;
                if (IPAddress.IsLoopback(address) ||
                    address.Equals(IPAddress.Any) ||
                    address.Equals(IPAddress.IPv6Any) ||
                    address.IsIPv6LinkLocal)
                {
                    continue;
                }
                result.Add((adapter.Name, address.ToString()));
            }
        }

        return result
            .Distinct()
            .OrderBy(item => item.Name, StringComparer.OrdinalIgnoreCase)
            .ThenBy(item => item.Address, StringComparer.OrdinalIgnoreCase)
            .ToList();
    }

    /// <summary>Tailscale uses the 100.64.0.0/10 CGNAT range for device addresses.</summary>
    public static bool IsTailscale(string adapterName, IPAddress address)
    {
        if (adapterName.Contains("Tailscale", StringComparison.OrdinalIgnoreCase))
        {
            return true;
        }
        byte[] bytes = address.GetAddressBytes();
        return bytes.Length == 4 && bytes[0] == 100 && bytes[1] >= 64 && bytes[1] <= 127;
    }
}
