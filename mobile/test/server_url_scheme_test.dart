import 'package:dosehearth_mobile/src/auth/auth_api.dart';
import 'package:dosehearth_mobile/src/auth/auth_controller.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('withDefaultScheme', () {
    test('prepends http to a LAN address with a port', () {
      expect(withDefaultScheme('192.168.1.20:8765'), 'http://192.168.1.20:8765');
    });

    test('prepends http to a Tailscale IP address with a port', () {
      expect(withDefaultScheme('100.101.102.103:8765'), 'http://100.101.102.103:8765');
    });

    test('prepends http to a Tailscale MagicDNS host with a port', () {
      expect(
        withDefaultScheme('my-pc.tail1234.ts.net:8765'),
        'http://my-pc.tail1234.ts.net:8765',
      );
    });

    test('does not invent a port for a bare host', () {
      expect(withDefaultScheme('my-pc.tail1234.ts.net'), 'http://my-pc.tail1234.ts.net');
      expect(withDefaultScheme('192.168.1.20'), 'http://192.168.1.20');
    });

    test('leaves explicit http and https addresses unchanged', () {
      expect(withDefaultScheme('http://192.168.1.20:8765'), 'http://192.168.1.20:8765');
      expect(withDefaultScheme('https://dosehearth.example'), 'https://dosehearth.example');
      expect(withDefaultScheme('HTTPS://dosehearth.example'), 'HTTPS://dosehearth.example');
    });

    test('trims whitespace before deciding whether a scheme is present', () {
      expect(withDefaultScheme('  192.168.1.20:8765  '), 'http://192.168.1.20:8765');
      expect(withDefaultScheme('  https://dosehearth.example/ '), 'https://dosehearth.example/');
    });

    test('returns empty input unchanged so normalization reports it', () {
      expect(withDefaultScheme(''), '');
      expect(withDefaultScheme('   '), '');
      expect(
        () => normalizeDoseHearthServerUrl(withDefaultScheme('  ')),
        throwsFormatException,
      );
    });

    test('leaves other explicit schemes for normalization to reject', () {
      expect(withDefaultScheme('ftp://192.168.1.20:8765'), 'ftp://192.168.1.20:8765');
      expect(
        () => normalizeDoseHearthServerUrl(withDefaultScheme('ftp://192.168.1.20:8765')),
        throwsFormatException,
      );
    });

    test('a scheme-less address normalizes to HTTP only with explicit consent', () {
      final String value = withDefaultScheme('192.168.1.20:8765');
      expect(
        () => normalizeDoseHearthServerUrl(value),
        throwsFormatException,
      );
      expect(
        normalizeDoseHearthServerUrl(value, allowInsecureHttp: true),
        'http://192.168.1.20:8765',
      );
    });
  });

  group('unreachableDoseHearthServerMessage', () {
    const String guidance =
        'Could not reach the DoseHearth server. Check that the phone is on the same Wi-Fi (or Tailscale is connected), the address and port are right, and the server PC is on.';

    test('gives actionable guidance and keeps the technical detail', () {
      expect(
        unreachableDoseHearthServerMessage('Connection refused'),
        '$guidance Technical detail: Connection refused',
      );
    });

    test('omits the technical detail when the transport gave none', () {
      expect(unreachableDoseHearthServerMessage(''), guidance);
      expect(unreachableDoseHearthServerMessage('   '), guidance);
    });
  });
}
