import 'package:flutter/material.dart';

import 'reminder_page.dart';
import 'ui.dart';

class TodayPage extends StatelessWidget {
  const TodayPage({super.key});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 24),
      children: <Widget>[
        const _FamilyStrip(),
        const SizedBox(height: 18),
        const Row(
          children: <Widget>[
            Expanded(
              child: _SummaryTile(
                icon: Icons.fact_check_outlined,
                label: 'Recorded today',
                value: '5',
                caption: 'Doses recorded',
                accent: AppPalette.violet,
                tint: AppPalette.violetSoft,
              ),
            ),
            SizedBox(width: 10),
            Expanded(
              child: _SummaryTile(
                icon: Icons.warning_amber_rounded,
                label: 'Needs attention',
                value: '2',
                caption: 'Items to review',
                accent: AppPalette.orange,
                tint: AppPalette.orangeSoft,
              ),
            ),
          ],
        ),
        const SizedBox(height: 20),
        const SectionHeader(title: 'Next reminder'),
        const SizedBox(height: 8),
        _NextReminderCard(
          onOpen: () {
            Navigator.of(context).push<void>(
              MaterialPageRoute<void>(builder: (_) => const DoseReminderPage()),
            );
          },
        ),
        const SizedBox(height: 20),
        const SectionHeader(title: 'Attention', action: 'Review all'),
        const SizedBox(height: 8),
        const SoftCard(
          padding: EdgeInsets.zero,
          child: Column(
            children: <Widget>[
              _AttentionRow(
                icon: Icons.priority_high_rounded,
                title: 'Unresolved dose',
                detail: 'Varun · Atorvastatin 10 mg',
                meta: 'Yesterday, 9:00 PM',
                accent: AppPalette.orange,
              ),
              Divider(height: 1, indent: 64, color: AppPalette.border),
              _AttentionRow(
                icon: Icons.document_scanner_outlined,
                title: 'Scan needs review',
                detail: 'Amma · Calcium + Vit D3',
                meta: '3 uncertain fields need confirmation',
                accent: Color(0xFFF0A020),
              ),
            ],
          ),
        ),
        const SizedBox(height: 20),
        const SectionHeader(title: 'Inventory forecast', action: 'View all'),
        const SizedBox(height: 8),
        const SoftCard(
          child: Row(
            children: <Widget>[
              Expanded(
                child: _InventoryMetric(
                  icon: Icons.inventory_2_outlined,
                  label: 'Low stock',
                  value: '3 medicines',
                  caption: 'Refill soon',
                  accent: AppPalette.orange,
                  tint: AppPalette.orangeSoft,
                ),
              ),
              SizedBox(height: 70, child: VerticalDivider(color: AppPalette.border)),
              Expanded(
                child: _InventoryMetric(
                  icon: Icons.event_outlined,
                  label: 'Expiring soon',
                  value: '2 medicines',
                  caption: 'Within 30 days',
                  accent: AppPalette.violet,
                  tint: AppPalette.violetSoft,
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _FamilyStrip extends StatelessWidget {
  const _FamilyStrip();

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 82,
      child: ListView.separated(
        scrollDirection: Axis.horizontal,
        itemCount: demoMembers.length + 1,
        separatorBuilder: (BuildContext context, int index) =>
            const SizedBox(width: 14),
        itemBuilder: (BuildContext context, int index) {
          if (index == demoMembers.length) {
            return Column(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                Container(
                  width: 58,
                  height: 58,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    border: Border.all(color: AppPalette.border),
                    color: Colors.white,
                  ),
                  child: const Icon(Icons.add_rounded, color: AppPalette.muted),
                ),
                const SizedBox(height: 6),
                const Text(
                  'Add',
                  style: TextStyle(
                    color: AppPalette.muted,
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            );
          }
          return MemberAvatar(
            member: demoMembers[index],
            selected: index == 0,
          );
        },
      ),
    );
  }
}

class _SummaryTile extends StatelessWidget {
  const _SummaryTile({
    required this.icon,
    required this.label,
    required this.value,
    required this.caption,
    required this.accent,
    required this.tint,
  });

  final IconData icon;
  final String label;
  final String value;
  final String caption;
  final Color accent;
  final Color tint;

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      background: tint,
      borderColor: tint,
      padding: const EdgeInsets.all(14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Container(
            width: 36,
            height: 36,
            decoration: BoxDecoration(
              color: Colors.white.withValues(alpha: .72),
              borderRadius: BorderRadius.circular(12),
            ),
            child: Icon(icon, color: accent, size: 20),
          ),
          const SizedBox(height: 10),
          Text(
            label,
            style: TextStyle(
              color: accent,
              fontSize: 11,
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
            style: const TextStyle(color: AppPalette.muted, fontSize: 10),
          ),
        ],
      ),
    );
  }
}

class _NextReminderCard extends StatelessWidget {
  const _NextReminderCard({required this.onOpen});

  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.transparent,
      child: InkWell(
        borderRadius: BorderRadius.circular(24),
        onTap: onOpen,
        child: Ink(
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
              colors: <Color>[Color(0xFF7759E8), AppPalette.violetDark],
            ),
            borderRadius: BorderRadius.circular(24),
          ),
          child: Padding(
            padding: const EdgeInsets.all(18),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                const Row(
                  children: <Widget>[
                    Icon(Icons.notifications_active_outlined,
                        size: 17, color: Colors.white70),
                    SizedBox(width: 7),
                    Text(
                      'NEXT REMINDER',
                      style: TextStyle(
                        color: Colors.white70,
                        fontSize: 11,
                        fontWeight: FontWeight.w800,
                        letterSpacing: .4,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 14),
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    const CircleAvatar(
                      radius: 25,
                      backgroundColor: Color(0xFFE37B3D),
                      child: Icon(Icons.person_rounded, color: Colors.white),
                    ),
                    const SizedBox(width: 12),
                    const Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: <Widget>[
                          Text(
                            'Amma',
                            style: TextStyle(
                              color: Colors.white,
                              fontSize: 17,
                              fontWeight: FontWeight.w800,
                            ),
                          ),
                          SizedBox(height: 2),
                          Text(
                            'Telmisartan 40 mg',
                            style: TextStyle(
                              color: Colors.white,
                              fontSize: 21,
                              fontWeight: FontWeight.w900,
                            ),
                          ),
                          SizedBox(height: 6),
                          Text(
                            '1 tablet  ·  After food',
                            style: TextStyle(color: Colors.white70, fontSize: 12),
                          ),
                        ],
                      ),
                    ),
                    const Icon(Icons.water_drop_outlined,
                        color: Colors.white38, size: 42),
                  ],
                ),
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 14),
                  child: Divider(color: Colors.white24, height: 1),
                ),
                Row(
                  children: <Widget>[
                    const Icon(Icons.schedule_rounded, color: Colors.white70),
                    const SizedBox(width: 8),
                    const Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text('Today',
                            style: TextStyle(color: Colors.white60, fontSize: 10)),
                        Text(
                          '10:00 AM',
                          style: TextStyle(
                            color: Colors.white,
                            fontSize: 24,
                            fontWeight: FontWeight.w900,
                          ),
                        ),
                      ],
                    ),
                    const Spacer(),
                    FilledButton.icon(
                      onPressed: onOpen,
                      style: FilledButton.styleFrom(
                        backgroundColor: AppPalette.orange,
                        minimumSize: const Size(0, 46),
                      ),
                      icon: const Icon(Icons.check_circle_outline_rounded, size: 18),
                      label: const Text('Open reminder'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _AttentionRow extends StatelessWidget {
  const _AttentionRow({
    required this.icon,
    required this.title,
    required this.detail,
    required this.meta,
    required this.accent,
  });

  final IconData icon;
  final String title;
  final String detail;
  final String meta;
  final Color accent;

  @override
  Widget build(BuildContext context) {
    return ListTile(
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 4),
      leading: CircleAvatar(
        backgroundColor: accent.withValues(alpha: .12),
        child: Icon(icon, color: accent, size: 20),
      ),
      title: Text(
        title,
        style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w800),
      ),
      subtitle: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            detail,
            style: TextStyle(
              color: accent,
              fontSize: 11,
              fontWeight: FontWeight.w700,
            ),
          ),
          Text(meta, style: const TextStyle(fontSize: 10)),
        ],
      ),
      trailing: const Icon(Icons.chevron_right_rounded, color: AppPalette.muted),
    );
  }
}

class _InventoryMetric extends StatelessWidget {
  const _InventoryMetric({
    required this.icon,
    required this.label,
    required this.value,
    required this.caption,
    required this.accent,
    required this.tint,
  });

  final IconData icon;
  final String label;
  final String value;
  final String caption;
  final Color accent;
  final Color tint;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Container(
          width: 34,
          height: 34,
          decoration: BoxDecoration(
            color: tint,
            borderRadius: BorderRadius.circular(11),
          ),
          child: Icon(icon, size: 18, color: accent),
        ),
        const SizedBox(width: 8),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(label, style: TextStyle(color: accent, fontSize: 10)),
              Text(
                value,
                style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w800),
              ),
              Text(caption,
                  style: const TextStyle(color: AppPalette.muted, fontSize: 9)),
            ],
          ),
        ),
      ],
    );
  }
}
