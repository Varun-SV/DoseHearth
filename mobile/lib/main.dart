import 'package:flutter/material.dart';

import 'src/domain/dose_event.dart';

void main() {
  runApp(const DoseHearthApp());
}

class DoseHearthApp extends StatelessWidget {
  const DoseHearthApp({super.key});

  @override
  Widget build(BuildContext context) {
    final ColorScheme colors = ColorScheme.fromSeed(
      seedColor: const Color(0xFF6B55D9),
      brightness: Brightness.light,
    );
    return MaterialApp(
      title: 'DoseHearth',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: colors,
        useMaterial3: true,
        scaffoldBackgroundColor: const Color(0xFFF6F5F8),
        cardTheme: const CardThemeData(
          color: Colors.white,
          elevation: 0,
          margin: EdgeInsets.zero,
        ),
      ),
      home: const HouseholdHome(),
    );
  }
}

class HouseholdHome extends StatefulWidget {
  const HouseholdHome({super.key});

  @override
  State<HouseholdHome> createState() => _HouseholdHomeState();
}

class _HouseholdHomeState extends State<HouseholdHome> {
  int _selectedIndex = 0;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.transparent,
        titleSpacing: 20,
        title: const Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text('DoseHearth', style: TextStyle(fontWeight: FontWeight.w800)),
            Text(
              'Household connected · demo data',
              style: TextStyle(fontSize: 11, fontWeight: FontWeight.w400),
            ),
          ],
        ),
        actions: <Widget>[
          IconButton(
            onPressed: () {},
            tooltip: 'Notifications',
            icon: const Badge(label: Text('2'), child: Icon(Icons.notifications_outlined)),
          ),
          const SizedBox(width: 8),
        ],
      ),
      body: SafeArea(
        child: IndexedStack(
          index: _selectedIndex,
          children: const <Widget>[
            OverviewPage(),
            Center(child: Text('Medication workspace — foundation')),
            Center(child: Text('Documents and review — foundation')),
            Center(child: Text('Household settings — foundation')),
          ],
        ),
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _selectedIndex,
        onDestinationSelected: (int index) => setState(() => _selectedIndex = index),
        destinations: const <NavigationDestination>[
          NavigationDestination(icon: Icon(Icons.home_outlined), selectedIcon: Icon(Icons.home), label: 'Today'),
          NavigationDestination(icon: Icon(Icons.medication_outlined), label: 'Medicines'),
          NavigationDestination(icon: Icon(Icons.description_outlined), label: 'Records'),
          NavigationDestination(icon: Icon(Icons.people_outline), label: 'Family'),
        ],
      ),
    );
  }
}

class OverviewPage extends StatelessWidget {
  const OverviewPage({super.key});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 28),
      children: <Widget>[
        const PreAlphaNotice(),
        const SizedBox(height: 16),
        const Text('Family', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 18)),
        const SizedBox(height: 10),
        const ProfileSelector(),
        const SizedBox(height: 18),
        Row(
          children: <Widget>[
            Expanded(
              child: SummaryCard(
                label: 'Recorded today',
                value: '5 / 7',
                icon: Icons.check_circle_outline,
                color: Theme.of(context).colorScheme.primary,
              ),
            ),
            const SizedBox(width: 10),
            const Expanded(
              child: SummaryCard(
                label: 'Needs attention',
                value: '2 items',
                icon: Icons.error_outline,
                color: Color(0xFFE37B3D),
              ),
            ),
          ],
        ),
        const SizedBox(height: 18),
        const SectionHeading(title: 'Next reminder', action: 'Full schedule'),
        const SizedBox(height: 10),
        NextDoseCard(
          onOpen: () {
            Navigator.of(context).push<void>(
              MaterialPageRoute<void>(builder: (_) => const DoseReminderPage()),
            );
          },
        ),
        const SizedBox(height: 18),
        const SectionHeading(title: 'Attention', action: 'Review all'),
        const SizedBox(height: 10),
        const AttentionTile(
          icon: Icons.notification_important_outlined,
          title: 'Dose remains unresolved',
          detail: 'Amma · due 45 minutes ago · re-alerted',
          urgent: true,
        ),
        const SizedBox(height: 8),
        const AttentionTile(
          icon: Icons.document_scanner_outlined,
          title: '3 uncertain fields need review',
          detail: 'No regimen has been activated from the scan',
        ),
        const SizedBox(height: 18),
        const SectionHeading(title: 'Inventory forecast', action: 'View stock'),
        const SizedBox(height: 10),
        const InventoryTile(),
      ],
    );
  }
}

class PreAlphaNotice extends StatelessWidget {
  const PreAlphaNotice({super.key});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: const Color(0xFF272238),
        borderRadius: BorderRadius.circular(12),
      ),
      child: const Row(
        children: <Widget>[
          Icon(Icons.science_outlined, color: Color(0xFFBBAFFF), size: 20),
          SizedBox(width: 10),
          Expanded(
            child: Text(
              'Private pre-alpha · synthetic records only',
              style: TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.w600),
            ),
          ),
        ],
      ),
    );
  }
}

class ProfileSelector extends StatelessWidget {
  const ProfileSelector({super.key});

  @override
  Widget build(BuildContext context) {
    const List<(String, String, Color)> profiles = <(String, String, Color)>[
      ('VS', 'Varun', Color(0xFF6B55D9)),
      ('AM', 'Amma', Color(0xFFE37B3D)),
      ('AC', 'Achan', Color(0xFF2D9A7A)),
      ('MI', 'Milo', Color(0xFF3977BD)),
    ];
    return SizedBox(
      height: 76,
      child: ListView.separated(
        scrollDirection: Axis.horizontal,
        itemCount: profiles.length,
        separatorBuilder: (_, __) => const SizedBox(width: 10),
        itemBuilder: (BuildContext context, int index) {
          final (String initials, String name, Color color) = profiles[index];
          return Container(
            width: 78,
            padding: const EdgeInsets.all(8),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(
                color: index == 0 ? Theme.of(context).colorScheme.primary : const Color(0xFFE8E6ED),
              ),
            ),
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: <Widget>[
                CircleAvatar(
                  radius: 18,
                  backgroundColor: color,
                  child: Text(initials, style: const TextStyle(color: Colors.white, fontSize: 10, fontWeight: FontWeight.w800)),
                ),
                const SizedBox(height: 4),
                Text(name, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700)),
              ],
            ),
          );
        },
      ),
    );
  }
}

class SummaryCard extends StatelessWidget {
  const SummaryCard({
    required this.label,
    required this.value,
    required this.icon,
    required this.color,
    super.key,
  });

  final String label;
  final String value;
  final IconData icon;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: Color(0xFFE8E6ED)),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Row(
          children: <Widget>[
            CircleAvatar(backgroundColor: color.withValues(alpha: .12), child: Icon(icon, color: color)),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(label, style: const TextStyle(fontSize: 10, color: Color(0xFF777684))),
                  Text(value, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800)),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class SectionHeading extends StatelessWidget {
  const SectionHeading({required this.title, required this.action, super.key});

  final String title;
  final String action;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: <Widget>[
        Text(title, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 17)),
        TextButton(onPressed: () {}, child: Text(action)),
      ],
    );
  }
}

class NextDoseCard extends StatelessWidget {
  const NextDoseCard({required this.onOpen, super.key});

  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: const BorderSide(color: Color(0xFFDCD6F7)),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(16),
        onTap: onOpen,
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Row(
            children: <Widget>[
              Container(
                width: 52,
                height: 58,
                decoration: BoxDecoration(color: const Color(0xFFEEEAFD), borderRadius: BorderRadius.circular(13)),
                child: const Icon(Icons.medication_outlined, color: Color(0xFF6B55D9), size: 28),
              ),
              const SizedBox(width: 14),
              const Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text('20:00 · in 2 hours', style: TextStyle(color: Color(0xFF6B55D9), fontSize: 11, fontWeight: FontWeight.w800)),
                    SizedBox(height: 3),
                    Text('Example tablet', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w800)),
                    Text('Amma · 1 tablet', style: TextStyle(color: Color(0xFF777684), fontSize: 11)),
                  ],
                ),
              ),
              const Icon(Icons.chevron_right),
            ],
          ),
        ),
      ),
    );
  }
}

class AttentionTile extends StatelessWidget {
  const AttentionTile({
    required this.icon,
    required this.title,
    required this.detail,
    this.urgent = false,
    super.key,
  });

  final IconData icon;
  final String title;
  final String detail;
  final bool urgent;

  @override
  Widget build(BuildContext context) {
    final Color color = urgent ? const Color(0xFFD76539) : const Color(0xFF6B55D9);
    return Card(
      color: urgent ? const Color(0xFFFFFAF7) : Colors.white,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: urgent ? const Color(0xFFF1D4C3) : const Color(0xFFE8E6ED)),
      ),
      child: ListTile(
        leading: CircleAvatar(backgroundColor: color.withValues(alpha: .12), child: Icon(icon, color: color)),
        title: Text(title, style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w800)),
        subtitle: Text(detail, style: const TextStyle(fontSize: 10)),
        trailing: const Icon(Icons.chevron_right),
      ),
    );
  }
}

class InventoryTile extends StatelessWidget {
  const InventoryTile({super.key});

  @override
  Widget build(BuildContext context) {
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: Color(0xFFE8E6ED)),
      ),
      child: const ListTile(
        leading: CircleAvatar(backgroundColor: Color(0xFFFFEEE4), child: Icon(Icons.inventory_2_outlined, color: Color(0xFFE37B3D))),
        title: Text('Example tablet · 12 left', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w800)),
        subtitle: Text('Projected run-out in 6 days at the recorded regimen', style: TextStyle(fontSize: 10)),
        trailing: Chip(label: Text('Low', style: TextStyle(fontSize: 10))),
      ),
    );
  }
}

class DoseReminderPage extends StatefulWidget {
  const DoseReminderPage({super.key});

  @override
  State<DoseReminderPage> createState() => _DoseReminderPageState();
}

class _DoseReminderPageState extends State<DoseReminderPage> {
  DoseResolution? _resolution;

  void _record(DoseResolution resolution) {
    setState(() => _resolution = resolution);
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('${resolution.name} recorded locally and queued for sync.')),
    );
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: _resolution != null,
      child: Scaffold(
        backgroundColor: const Color(0xFF211D31),
        body: SafeArea(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              children: <Widget>[
                const Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: <Widget>[
                    Text('DOSE REMINDER', style: TextStyle(color: Color(0xFFC4B8FF), fontSize: 11, fontWeight: FontWeight.w800, letterSpacing: 1.4)),
                    Text('20:00', style: TextStyle(color: Colors.white70, fontWeight: FontWeight.w700)),
                  ],
                ),
                const Spacer(),
                const CircleAvatar(
                  radius: 42,
                  backgroundColor: Color(0xFF6B55D9),
                  child: Icon(Icons.medication, color: Colors.white, size: 42),
                ),
                const SizedBox(height: 24),
                const Text('Example tablet', textAlign: TextAlign.center, style: TextStyle(color: Colors.white, fontSize: 28, fontWeight: FontWeight.w900)),
                const SizedBox(height: 8),
                const Text('Amma · 1 tablet · as reviewed', style: TextStyle(color: Colors.white70, fontSize: 14)),
                const SizedBox(height: 10),
                const Text('This reminder does not tell you whether the medicine is medically appropriate.', textAlign: TextAlign.center, style: TextStyle(color: Colors.white54, fontSize: 11)),
                const Spacer(),
                SizedBox(
                  width: double.infinity,
                  height: 56,
                  child: FilledButton.icon(
                    onPressed: () => _record(DoseResolution.taken),
                    icon: const Icon(Icons.check),
                    label: const Text('Taken', style: TextStyle(fontWeight: FontWeight.w800)),
                  ),
                ),
                const SizedBox(height: 10),
                Row(
                  children: <Widget>[
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: () => _record(DoseResolution.snoozed),
                        style: OutlinedButton.styleFrom(foregroundColor: Colors.white, side: const BorderSide(color: Colors.white38), minimumSize: const Size.fromHeight(50)),
                        icon: const Icon(Icons.snooze),
                        label: const Text('Snooze'),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () => _record(DoseResolution.skipped),
                        style: OutlinedButton.styleFrom(foregroundColor: Colors.white, side: const BorderSide(color: Colors.white38), minimumSize: const Size.fromHeight(50)),
                        child: const Text('Other action'),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                Text(
                  _resolution == null ? 'Resolve or snooze this reminder to return.' : 'Recorded locally. You may return.',
                  style: const TextStyle(color: Colors.white54, fontSize: 10),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
