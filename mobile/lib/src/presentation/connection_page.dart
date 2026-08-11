import 'package:flutter/material.dart';

import 'ui.dart';

class ConnectionPage extends StatefulWidget {
  const ConnectionPage({super.key});

  @override
  State<ConnectionPage> createState() => _ConnectionPageState();
}

class _ConnectionPageState extends State<ConnectionPage> {
  final TextEditingController _serverController = TextEditingController();
  final TextEditingController _inviteController = TextEditingController();

  @override
  void dispose() {
    _serverController.dispose();
    _inviteController.dispose();
    super.dispose();
  }

  void _showFoundationMessage(String action) {
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          '$action is represented in the UI foundation; secure enrollment will be wired to the server API next.',
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const DoseHearthLogo(compact: true)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(18, 18, 18, 28),
          children: <Widget>[
            const Text(
              'Welcome to DoseHearth',
              style: TextStyle(
                color: AppPalette.violetDark,
                fontSize: 29,
                fontWeight: FontWeight.w900,
              ),
            ),
            const SizedBox(height: 6),
            const Text(
              'Connect to your household server to manage medication information privately.',
              style: TextStyle(color: AppPalette.muted, fontSize: 13),
            ),
            const SizedBox(height: 18),
            SoftCard(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  const Row(
                    children: <Widget>[
                      CircleAvatar(
                        radius: 14,
                        backgroundColor: AppPalette.violet,
                        child: Text(
                          '1',
                          style: TextStyle(
                            color: Colors.white,
                            fontSize: 11,
                            fontWeight: FontWeight.w900,
                          ),
                        ),
                      ),
                      SizedBox(width: 9),
                      Expanded(
                        child: Text(
                          'Connect to your household server',
                          style: TextStyle(
                            color: AppPalette.violetDark,
                            fontSize: 16,
                            fontWeight: FontWeight.w900,
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  const Padding(
                    padding: EdgeInsets.only(left: 38),
                    child: Text(
                      'Choose how you would like to connect.',
                      style: TextStyle(color: AppPalette.muted, fontSize: 11),
                    ),
                  ),
                  const SizedBox(height: 14),
                  _ConnectionMethod(
                    icon: Icons.qr_code_scanner_rounded,
                    title: 'Scan QR code',
                    subtitle: 'Use your camera to scan a server enrollment code.',
                    onTap: () => _showFoundationMessage('QR enrollment'),
                  ),
                  const SizedBox(height: 8),
                  _ConnectionMethod(
                    icon: Icons.public_rounded,
                    title: 'Enter server address',
                    subtitle: 'Connect using a direct HTTPS address.',
                    onTap: () => _showFoundationMessage('Direct HTTPS enrollment'),
                  ),
                  const SizedBox(height: 8),
                  _ConnectionMethod(
                    icon: Icons.wifi_find_rounded,
                    title: 'Discover on local network',
                    subtitle: 'Find a DoseHearth server on the current network.',
                    onTap: () => _showFoundationMessage('Local discovery'),
                  ),
                  const SizedBox(height: 12),
                  const _PrivacyCallout(),
                  const SizedBox(height: 16),
                  TextField(
                    controller: _serverController,
                    keyboardType: TextInputType.url,
                    decoration: const InputDecoration(
                      labelText: 'Server URL',
                      hintText: 'https://your-server.example.com',
                      prefixIcon: Icon(Icons.lock_outline_rounded),
                    ),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    controller: _inviteController,
                    obscureText: true,
                    decoration: const InputDecoration(
                      labelText: 'Household invite code',
                      hintText: 'Enter invite code',
                      prefixIcon: Icon(Icons.key_rounded),
                    ),
                  ),
                  const SizedBox(height: 14),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton.icon(
                      onPressed: () => _showFoundationMessage('Secure connection'),
                      icon: const Icon(Icons.lock_rounded),
                      label: const Text('Connect securely'),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: () => _showFoundationMessage('QR enrollment'),
                      icon: const Icon(Icons.qr_code_scanner_rounded),
                      label: const Text('Scan QR instead'),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 16),
            const _TrustPanel(),
          ],
        ),
      ),
    );
  }
}

class _ConnectionMethod extends StatelessWidget {
  const _ConnectionMethod({
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.onTap,
  });

  final IconData icon;
  final String title;
  final String subtitle;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: const Color(0xFFFCFBFE),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: const BorderSide(color: AppPalette.border),
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Row(
            children: <Widget>[
              Container(
                width: 40,
                height: 40,
                decoration: BoxDecoration(
                  color: AppPalette.violetSoft,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Icon(icon, color: AppPalette.violetDark, size: 21),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      title,
                      style: const TextStyle(
                        color: AppPalette.ink,
                        fontSize: 13,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      subtitle,
                      style: const TextStyle(color: AppPalette.muted, fontSize: 10),
                    ),
                  ],
                ),
              ),
              const Icon(Icons.chevron_right_rounded, color: AppPalette.muted),
            ],
          ),
        ),
      ),
    );
  }
}

class _PrivacyCallout extends StatelessWidget {
  const _PrivacyCallout();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: const Color(0xFFF7F4FF),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: const Color(0xFFE0D8FF)),
      ),
      child: const Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(Icons.shield_outlined, color: AppPalette.violetDark, size: 20),
          SizedBox(width: 9),
          Expanded(
            child: Text(
              'Use direct HTTPS or a VPN for remote connections. DoseHearth does not require a vendor relay service.',
              style: TextStyle(color: AppPalette.muted, fontSize: 10),
            ),
          ),
        ],
      ),
    );
  }
}

class _TrustPanel extends StatelessWidget {
  const _TrustPanel();

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      background: const Color(0xFFF7F4FF),
      borderColor: const Color(0xFFE0D8FF),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Row(
            children: <Widget>[
              Icon(Icons.verified_user_outlined,
                  color: AppPalette.violetDark, size: 20),
              SizedBox(width: 8),
              Text(
                'Your household stays in control',
                style: TextStyle(
                  color: AppPalette.violetDark,
                  fontSize: 14,
                  fontWeight: FontWeight.w900,
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          const _TrustItem(
            icon: Icons.lock_outline_rounded,
            title: 'Encrypted transport',
            subtitle: 'Server enrollment will validate trust before syncing data.',
          ),
          const SizedBox(height: 10),
          const _TrustItem(
            icon: Icons.cloud_off_outlined,
            title: 'Offline-first',
            subtitle: 'Dose actions are designed to remain usable during outages.',
          ),
          const SizedBox(height: 10),
          const _TrustItem(
            icon: Icons.science_outlined,
            title: 'Private pre-alpha',
            subtitle: 'This UI still uses synthetic records while storage and enrollment are built.',
          ),
        ],
      ),
    );
  }
}

class _TrustItem extends StatelessWidget {
  const _TrustItem({
    required this.icon,
    required this.title,
    required this.subtitle,
  });

  final IconData icon;
  final String title;
  final String subtitle;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Icon(icon, size: 18, color: AppPalette.violet),
        const SizedBox(width: 8),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                title,
                style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w800),
              ),
              Text(
                subtitle,
                style: const TextStyle(color: AppPalette.muted, fontSize: 9),
              ),
            ],
          ),
        ),
      ],
    );
  }
}
