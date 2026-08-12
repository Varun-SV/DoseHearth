import 'package:flutter/material.dart';

import 'connection_page.dart';
import 'home_shell.dart';
import 'ui.dart';

enum DemoAccessRole { manager, member }

extension on DemoAccessRole {
  String get label =>
      this == DemoAccessRole.manager ? 'Manager' : 'Family member';

  String get description => this == DemoAccessRole.manager
      ? 'Household-wide administration and family oversight.'
      : 'Only your own linked profile, medicines, reminders, and records.';
}

class RoleAwareLoginPage extends StatefulWidget {
  const RoleAwareLoginPage({super.key});

  @override
  State<RoleAwareLoginPage> createState() => _RoleAwareLoginPageState();
}

class _RoleAwareLoginPageState extends State<RoleAwareLoginPage> {
  final TextEditingController _loginController =
      TextEditingController(text: 'varun');
  final TextEditingController _passwordController =
      TextEditingController(text: 'mockup-password');
  DemoAccessRole _previewRole = DemoAccessRole.member;
  bool _obscurePassword = true;

  @override
  void dispose() {
    _loginController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  void _openDashboard() {
    Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => _previewRole == DemoAccessRole.manager
            ? const HouseholdHomeShell()
            : const MemberHomeShell(),
      ),
    );
  }

  void _openConnection() {
    Navigator.of(context).push<void>(
      MaterialPageRoute<void>(builder: (_) => const ConnectionPage()),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        toolbarHeight: 72,
        titleSpacing: 18,
        title: const DoseHearthLogo(compact: true),
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(18, 18, 18, 30),
          children: <Widget>[
            const Text(
              'Sign in to your household',
              style: TextStyle(
                color: AppPalette.violetDark,
                fontSize: 29,
                fontWeight: FontWeight.w900,
              ),
            ),
            const SizedBox(height: 7),
            const Text(
              'Your account decides which household profiles this device is allowed to receive.',
              style: TextStyle(
                color: AppPalette.muted,
                fontSize: 13,
                height: 1.35,
              ),
            ),
            const SizedBox(height: 18),
            SoftCard(
              background: const Color(0xFFF8F6FF),
              borderColor: const Color(0xFFE2DAFF),
              child: Row(
                children: <Widget>[
                  Container(
                    width: 44,
                    height: 44,
                    decoration: BoxDecoration(
                      color: AppPalette.violetSoft,
                      borderRadius: BorderRadius.circular(14),
                    ),
                    child: const Icon(
                      Icons.dns_outlined,
                      color: AppPalette.violetDark,
                    ),
                  ),
                  const SizedBox(width: 12),
                  const Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          'Varun Household',
                          style: TextStyle(
                            color: AppPalette.ink,
                            fontSize: 14,
                            fontWeight: FontWeight.w900,
                          ),
                        ),
                        SizedBox(height: 2),
                        Row(
                          children: <Widget>[
                            Icon(Icons.lock_rounded,
                                color: AppPalette.green, size: 13),
                            SizedBox(width: 4),
                            Text(
                              'Connected securely · dosehearth.home',
                              style: TextStyle(
                                color: AppPalette.muted,
                                fontSize: 10,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),
                  TextButton(
                    onPressed: _openConnection,
                    child: const Text('Change'),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 14),
            SoftCard(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  const Text(
                    'Account',
                    style: TextStyle(
                      color: AppPalette.ink,
                      fontSize: 16,
                      fontWeight: FontWeight.w900,
                    ),
                  ),
                  const SizedBox(height: 14),
                  TextField(
                    controller: _loginController,
                    textInputAction: TextInputAction.next,
                    decoration: const InputDecoration(
                      labelText: 'Login name',
                      prefixIcon: Icon(Icons.person_outline_rounded),
                    ),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    controller: _passwordController,
                    obscureText: _obscurePassword,
                    decoration: InputDecoration(
                      labelText: 'Password',
                      prefixIcon: const Icon(Icons.password_rounded),
                      suffixIcon: IconButton(
                        tooltip: _obscurePassword
                            ? 'Show password'
                            : 'Hide password',
                        onPressed: () {
                          setState(() => _obscurePassword = !_obscurePassword);
                        },
                        icon: Icon(
                          _obscurePassword
                              ? Icons.visibility_outlined
                              : Icons.visibility_off_outlined,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 14),
                  const _AccessScopeCallout(),
                  const SizedBox(height: 16),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton.icon(
                      onPressed: _openDashboard,
                      icon: const Icon(Icons.login_rounded),
                      label: const Text('Sign in'),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 18),
            const SectionHeader(title: 'Mockup role preview'),
            const SizedBox(height: 6),
            const Text(
              'This selector exists only in the design mockup. The production app will use the role returned by the server after login.',
              style: TextStyle(
                  color: AppPalette.muted, fontSize: 10, height: 1.35),
            ),
            const SizedBox(height: 10),
            Row(
              children:
                  DemoAccessRole.values.map<Widget>((DemoAccessRole role) {
                final bool selected = _previewRole == role;
                return Expanded(
                  child: Padding(
                    padding: EdgeInsets.only(
                      right: role == DemoAccessRole.manager ? 5 : 0,
                      left: role == DemoAccessRole.member ? 5 : 0,
                    ),
                    child: _RolePreviewCard(
                      role: role,
                      selected: selected,
                      onTap: () => setState(() => _previewRole = role),
                    ),
                  ),
                );
              }).toList(growable: false),
            ),
          ],
        ),
      ),
    );
  }
}

class _AccessScopeCallout extends StatelessWidget {
  const _AccessScopeCallout();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: const Color(0xFFF2FAF7),
        borderRadius: BorderRadius.circular(15),
        border: Border.all(color: const Color(0xFFCDEBE1)),
      ),
      child: const Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(Icons.shield_outlined, color: AppPalette.green, size: 19),
          SizedBox(width: 9),
          Expanded(
            child: Text(
              'Profile access is enforced by the household server. The app does not download family data that this account cannot access.',
              style: TextStyle(
                color: AppPalette.ink,
                fontSize: 10,
                fontWeight: FontWeight.w600,
                height: 1.35,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _RolePreviewCard extends StatelessWidget {
  const _RolePreviewCard({
    required this.role,
    required this.selected,
    required this.onTap,
  });

  final DemoAccessRole role;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final Color accent =
        role == DemoAccessRole.manager ? AppPalette.violet : AppPalette.green;
    return Material(
      color: selected ? accent.withValues(alpha: .08) : Colors.white,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(18),
        side: BorderSide(
          color: selected ? accent : AppPalette.border,
          width: selected ? 1.5 : 1,
        ),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(18),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                children: <Widget>[
                  Icon(
                    role == DemoAccessRole.manager
                        ? Icons.admin_panel_settings_outlined
                        : Icons.person_outline_rounded,
                    color: accent,
                    size: 21,
                  ),
                  const Spacer(),
                  Icon(
                    selected
                        ? Icons.radio_button_checked_rounded
                        : Icons.radio_button_off_rounded,
                    color: selected ? accent : AppPalette.muted,
                    size: 18,
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Text(
                role.label,
                style: const TextStyle(
                  color: AppPalette.ink,
                  fontSize: 13,
                  fontWeight: FontWeight.w900,
                ),
              ),
              const SizedBox(height: 3),
              Text(
                role.description,
                style: const TextStyle(
                  color: AppPalette.muted,
                  fontSize: 9,
                  height: 1.3,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class MemberHomeShell extends StatefulWidget {
  const MemberHomeShell({super.key});

  @override
  State<MemberHomeShell> createState() => _MemberHomeShellState();
}

class _MemberHomeShellState extends State<MemberHomeShell> {
  int _selectedIndex = 0;

  @override
  Widget build(BuildContext context) {
    const List<Widget> pages = <Widget>[
      _MemberTodayPage(),
      _MemberMedicinesPage(),
      _MemberRecordsPage(),
    ];

    return Scaffold(
      appBar: AppBar(
        toolbarHeight: 82,
        titleSpacing: 18,
        title: const Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            DoseHearthLogo(compact: true),
            SizedBox(height: 3),
            Row(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                Icon(Icons.verified_user_outlined,
                    color: AppPalette.green, size: 13),
                SizedBox(width: 5),
                Text(
                  'Varun · Member · self profile only',
                  style: TextStyle(
                    color: AppPalette.muted,
                    fontSize: 10,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ],
        ),
        actions: <Widget>[
          IconButton(
            tooltip: 'Account',
            onPressed: () {},
            icon: const CircleAvatar(
              radius: 17,
              backgroundColor: AppPalette.violetSoft,
              child: Text(
                'V',
                style: TextStyle(
                  color: AppPalette.violetDark,
                  fontWeight: FontWeight.w900,
                ),
              ),
            ),
          ),
          const SizedBox(width: 7),
        ],
      ),
      body: Column(
        children: <Widget>[
          Expanded(
            child: IndexedStack(index: _selectedIndex, children: pages),
          ),
          const OfflinePrivacyBar(),
        ],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _selectedIndex,
        onDestinationSelected: (int index) {
          setState(() => _selectedIndex = index);
        },
        destinations: const <NavigationDestination>[
          NavigationDestination(
            icon: Icon(Icons.home_outlined),
            selectedIcon: Icon(Icons.home_rounded),
            label: 'Today',
          ),
          NavigationDestination(
            icon: Icon(Icons.medication_outlined),
            selectedIcon: Icon(Icons.medication_rounded),
            label: 'Medicines',
          ),
          NavigationDestination(
            icon: Icon(Icons.description_outlined),
            selectedIcon: Icon(Icons.description_rounded),
            label: 'Records',
          ),
        ],
      ),
    );
  }
}

class _MemberTodayPage extends StatelessWidget {
  const _MemberTodayPage();

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 24),
      children: const <Widget>[
        Row(
          children: <Widget>[
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    'My day',
                    style: TextStyle(
                      color: AppPalette.ink,
                      fontSize: 24,
                      fontWeight: FontWeight.w900,
                    ),
                  ),
                  SizedBox(height: 2),
                  Text(
                    'Wednesday · Varun',
                    style: TextStyle(color: AppPalette.muted, fontSize: 11),
                  ),
                ],
              ),
            ),
            StatusPill(
              label: 'My profile only',
              foreground: AppPalette.green,
              background: Color(0xFFEAF8F3),
              icon: Icons.lock_outline_rounded,
            ),
          ],
        ),
        SizedBox(height: 14),
        _SelfOnlyBanner(),
        SizedBox(height: 16),
        Row(
          children: <Widget>[
            Expanded(
              child: _MemberMetric(
                label: 'Recorded today',
                value: '2',
                caption: 'My doses',
                icon: Icons.fact_check_outlined,
                accent: AppPalette.violet,
              ),
            ),
            SizedBox(width: 10),
            Expanded(
              child: _MemberMetric(
                label: 'Remaining',
                value: '1',
                caption: 'Upcoming dose',
                icon: Icons.schedule_rounded,
                accent: AppPalette.orange,
              ),
            ),
          ],
        ),
        SizedBox(height: 20),
        SectionHeader(title: 'Next reminder'),
        SizedBox(height: 8),
        _MemberReminderCard(),
        SizedBox(height: 20),
        SectionHeader(title: 'My attention'),
        SizedBox(height: 8),
        SoftCard(
          child: Row(
            children: <Widget>[
              CircleAvatar(
                radius: 20,
                backgroundColor: AppPalette.orangeSoft,
                child: Icon(Icons.inventory_2_outlined,
                    color: AppPalette.orange, size: 20),
              ),
              SizedBox(width: 11),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      'Vitamin D3 is running low',
                      style: TextStyle(
                        color: AppPalette.ink,
                        fontSize: 13,
                        fontWeight: FontWeight.w900,
                      ),
                    ),
                    SizedBox(height: 2),
                    Text(
                      '2 capsules left · estimated 2 weeks',
                      style: TextStyle(color: AppPalette.muted, fontSize: 10),
                    ),
                  ],
                ),
              ),
              Icon(Icons.chevron_right_rounded, color: AppPalette.muted),
            ],
          ),
        ),
      ],
    );
  }
}

class _SelfOnlyBanner extends StatelessWidget {
  const _SelfOnlyBanner();

  @override
  Widget build(BuildContext context) {
    return const SoftCard(
      background: const Color(0xFFF2FAF7),
      borderColor: const Color(0xFFCDEBE1),
      child: const Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(Icons.shield_outlined, color: AppPalette.green, size: 22),
          SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  'Private member view',
                  style: TextStyle(
                    color: AppPalette.ink,
                    fontSize: 12,
                    fontWeight: FontWeight.w900,
                  ),
                ),
                SizedBox(height: 3),
                Text(
                  'Other family profiles are not available to this account. Household managers can still manage everyone from their own dashboard.',
                  style: TextStyle(
                    color: AppPalette.muted,
                    fontSize: 10,
                    height: 1.35,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _MemberMetric extends StatelessWidget {
  const _MemberMetric({
    required this.label,
    required this.value,
    required this.caption,
    required this.icon,
    required this.accent,
  });

  final String label;
  final String value;
  final String caption;
  final IconData icon;
  final Color accent;

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(icon, color: accent, size: 20),
          const SizedBox(height: 8),
          Text(
            label,
            style: const TextStyle(
              color: AppPalette.muted,
              fontSize: 10,
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            value,
            style: TextStyle(
              color: accent,
              fontSize: 25,
              fontWeight: FontWeight.w900,
            ),
          ),
          Text(
            caption,
            style: const TextStyle(color: AppPalette.muted, fontSize: 9),
          ),
        ],
      ),
    );
  }
}

class _MemberReminderCard extends StatelessWidget {
  const _MemberReminderCard();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: <Color>[Color(0xFF7759E8), AppPalette.violetDark],
        ),
        borderRadius: BorderRadius.circular(22),
      ),
      child: const Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Icon(Icons.notifications_active_outlined,
                  color: Colors.white70, size: 18),
              SizedBox(width: 7),
              Text(
                'TODAY · 8:00 PM',
                style: TextStyle(
                  color: Colors.white70,
                  fontSize: 10,
                  fontWeight: FontWeight.w800,
                  letterSpacing: .4,
                ),
              ),
            ],
          ),
          SizedBox(height: 11),
          Text(
            'Vitamin D3 60,000 IU',
            style: TextStyle(
              color: Colors.white,
              fontSize: 19,
              fontWeight: FontWeight.w900,
            ),
          ),
          SizedBox(height: 3),
          Text(
            '1 capsule · After food',
            style: TextStyle(color: Colors.white70, fontSize: 11),
          ),
          SizedBox(height: 14),
          Row(
            children: <Widget>[
              Icon(Icons.person_outline_rounded,
                  color: Colors.white70, size: 15),
              SizedBox(width: 5),
              Text(
                'For me',
                style: TextStyle(
                  color: Colors.white,
                  fontSize: 10,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _MemberMedicinesPage extends StatelessWidget {
  const _MemberMedicinesPage();

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 24),
      children: const <Widget>[
        Text(
          'My medicines',
          style: TextStyle(
            color: AppPalette.ink,
            fontSize: 24,
            fontWeight: FontWeight.w900,
          ),
        ),
        SizedBox(height: 3),
        Text(
          'Only medicines assigned to Varun are shown.',
          style: TextStyle(color: AppPalette.muted, fontSize: 11),
        ),
        SizedBox(height: 14),
        _MemberMedicineCard(
          medicine: 'Vitamin D3 60,000 IU',
          regimen: '1 capsule · After food · Once weekly',
          stock: '2 capsules left',
          status: 'Low stock',
          accent: AppPalette.orange,
        ),
        SizedBox(height: 10),
        _MemberMedicineCard(
          medicine: 'Cetirizine 10 mg',
          regimen: '1 tablet · As prescribed',
          stock: '10 tablets left',
          status: 'In stock',
          accent: AppPalette.green,
        ),
        SizedBox(height: 16),
        SoftCard(
          background: Color(0xFFF8F6FF),
          borderColor: Color(0xFFE2DAFF),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Icon(Icons.info_outline_rounded,
                  color: AppPalette.violetDark, size: 20),
              SizedBox(width: 9),
              Expanded(
                child: Text(
                  'Prescription scans and regimen changes are reviewed by the household manager before they become active.',
                  style: TextStyle(
                    color: AppPalette.muted,
                    fontSize: 10,
                    height: 1.35,
                  ),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _MemberMedicineCard extends StatelessWidget {
  const _MemberMedicineCard({
    required this.medicine,
    required this.regimen,
    required this.stock,
    required this.status,
    required this.accent,
  });

  final String medicine;
  final String regimen;
  final String stock;
  final String status;
  final Color accent;

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Container(
                width: 44,
                height: 44,
                decoration: BoxDecoration(
                  color: AppPalette.violetSoft,
                  borderRadius: BorderRadius.circular(14),
                ),
                child: const Icon(
                  Icons.medication_outlined,
                  color: AppPalette.violetDark,
                ),
              ),
              const SizedBox(width: 11),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      medicine,
                      style: const TextStyle(
                        color: AppPalette.ink,
                        fontSize: 15,
                        fontWeight: FontWeight.w900,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      regimen,
                      style: const TextStyle(
                        color: AppPalette.muted,
                        fontSize: 10,
                      ),
                    ),
                  ],
                ),
              ),
              StatusPill(
                label: status,
                foreground: accent,
                background: accent.withValues(alpha: .1),
              ),
            ],
          ),
          const SizedBox(height: 12),
          const Divider(height: 1, color: AppPalette.border),
          const SizedBox(height: 10),
          Row(
            children: <Widget>[
              const Icon(Icons.inventory_2_outlined,
                  color: AppPalette.violet, size: 16),
              const SizedBox(width: 6),
              Text(
                stock,
                style: const TextStyle(
                  color: AppPalette.violetDark,
                  fontSize: 11,
                  fontWeight: FontWeight.w800,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _MemberRecordsPage extends StatelessWidget {
  const _MemberRecordsPage();

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 24),
      children: const <Widget>[
        Text(
          'My records',
          style: TextStyle(
            color: AppPalette.ink,
            fontSize: 24,
            fontWeight: FontWeight.w900,
          ),
        ),
        SizedBox(height: 3),
        Text(
          'Documents and medication history linked to your profile.',
          style: TextStyle(color: AppPalette.muted, fontSize: 11),
        ),
        SizedBox(height: 14),
        _RecordRow(
          icon: Icons.description_outlined,
          title: 'Prescription · July 2026',
          detail: '2 medicines · manager reviewed',
        ),
        SizedBox(height: 9),
        _RecordRow(
          icon: Icons.receipt_long_outlined,
          title: 'Medication history',
          detail: 'Last 30 days · my profile',
        ),
        SizedBox(height: 9),
        _RecordRow(
          icon: Icons.emergency_outlined,
          title: 'Emergency summary',
          detail: 'Offline copy available on this device',
        ),
      ],
    );
  }
}

class _RecordRow extends StatelessWidget {
  const _RecordRow({
    required this.icon,
    required this.title,
    required this.detail,
  });

  final IconData icon;
  final String title;
  final String detail;

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      child: Row(
        children: <Widget>[
          Container(
            width: 42,
            height: 42,
            decoration: BoxDecoration(
              color: AppPalette.violetSoft,
              borderRadius: BorderRadius.circular(13),
            ),
            child: Icon(icon, color: AppPalette.violetDark, size: 21),
          ),
          const SizedBox(width: 11),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  title,
                  style: const TextStyle(
                    color: AppPalette.ink,
                    fontSize: 13,
                    fontWeight: FontWeight.w900,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  detail,
                  style: const TextStyle(
                    color: AppPalette.muted,
                    fontSize: 10,
                  ),
                ),
              ],
            ),
          ),
          const Icon(Icons.chevron_right_rounded, color: AppPalette.muted),
        ],
      ),
    );
  }
}
