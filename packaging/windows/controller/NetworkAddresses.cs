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
}
