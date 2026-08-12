import 'package:flutter/material.dart';

import 'ui.dart';

class RecordsPage extends StatelessWidget {
  const RecordsPage({super.key});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 24),
      children: <Widget>[
        Text(
          'Records',
          style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                fontWeight: FontWeight.w900,
                color: AppPalette.ink,
              ),
        ),
        const SizedBox(height: 6),
        const Text(
          'Prescription scans, discharge instructions, labels, and household medication records.',
          style: TextStyle(color: AppPalette.muted, fontSize: 11),
        ),
        const SizedBox(height: 18),
        const _RecordTile(
          icon: Icons.document_scanner_outlined,
          title: 'Prescription scan · Amma',
          subtitle: '3 extracted fields need confirmation',
          status: 'Review',
          accent: AppPalette.orange,
        ),
        const SizedBox(height: 10),
        const _RecordTile(
          icon: Icons.description_outlined,
          title: 'Discharge instructions · Achan',
          subtitle: 'Imported 4 days ago · original wording preserved',
          status: 'Filed',
          accent: AppPalette.green,
        ),
        const SizedBox(height: 10),
        const _RecordTile(
          icon: Icons.qr_code_2_rounded,
          title: 'Medicine label · Varun',
          subtitle: 'Barcode and packaging details captured',
          status: 'Filed',
          accent: AppPalette.green,
        ),
        const SizedBox(height: 18),
        const SoftCard(
          background: Color(0xFFF7F4FF),
          borderColor: Color(0xFFE1D9FF),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Icon(Icons.privacy_tip_outlined, color: AppPalette.violetDark),
              SizedBox(width: 10),
              Expanded(
                child: Text(
                  'DoseHearth keeps the source document and any normalized fields separate so uncertain OCR never silently changes medication instructions.',
                  style: TextStyle(color: AppPalette.muted, fontSize: 10),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class FamilyPage extends StatelessWidget {
  const FamilyPage({super.key});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 24),
      children: <Widget>[
        Text(
          'Family',
          style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                fontWeight: FontWeight.w900,
                color: AppPalette.ink,
              ),
        ),
        const SizedBox(height: 6),
        const Text(
          'Manage adults, dependents, pets, and caregiver access for this household.',
          style: TextStyle(color: AppPalette.muted, fontSize: 11),
        ),
        const SizedBox(height: 16),
        ...demoMembers.map<Widget>(
          (DemoMember member) => Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: _FamilyMemberCard(member: member),
          ),
        ),
        const SizedBox(height: 6),
        OutlinedButton.icon(
          onPressed: () {},
          icon: const Icon(Icons.person_add_alt_1_rounded),
          label: const Text('Add household profile'),
        ),
        const SizedBox(height: 18),
        const SectionHeader(title: 'Care access'),
        const SizedBox(height: 8),
        const SoftCard(
          child: Column(
            children: <Widget>[
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: CircleAvatar(
                  backgroundColor: AppPalette.greenSoft,
                  child: Icon(Icons.admin_panel_settings_outlined,
                      color: AppPalette.green),
                ),
                title: Text(
                  'Household manager',
                  style: TextStyle(fontSize: 13, fontWeight: FontWeight.w900),
                ),
                subtitle: Text(
                  'Full household access · resolves conflicts and escalation',
                  style: TextStyle(fontSize: 10),
                ),
              ),
              Divider(height: 1, color: AppPalette.border),
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: CircleAvatar(
                  backgroundColor: AppPalette.violetSoft,
                  child: Icon(Icons.badge_outlined, color: AppPalette.violet),
                ),
                title: Text(
                  'Temporary caregiver',
                  style: TextStyle(fontSize: 13, fontWeight: FontWeight.w900),
                ),
                subtitle: Text(
                  'Time-limited access will be configured from the server',
                  style: TextStyle(fontSize: 10),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _RecordTile extends StatelessWidget {
  const _RecordTile({
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.status,
    required this.accent,
  });

  final IconData icon;
  final String title;
  final String subtitle;
  final String status;
  final Color accent;

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      padding: EdgeInsets.zero,
      child: ListTile(
        contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
        leading: CircleAvatar(
          backgroundColor: accent.withValues(alpha: .1),
          child: Icon(icon, color: accent),
        ),
        title: Text(
          title,
          style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w800),
        ),
        subtitle: Text(subtitle, style: const TextStyle(fontSize: 10)),
        trailing: StatusPill(
          label: status,
          foreground: accent,
          background: accent.withValues(alpha: .1),
        ),
      ),
    );
  }
}

class _FamilyMemberCard extends StatelessWidget {
  const _FamilyMemberCard({required this.member});

  final DemoMember member;

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      child: Row(
        children: <Widget>[
          CircleAvatar(
            radius: 24,
            backgroundColor: member.color,
            child: Icon(
              member.isPet ? Icons.pets_rounded : Icons.person_rounded,
              color: Colors.white,
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Row(
                  children: <Widget>[
                    Text(
                      member.name,
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w900,
                      ),
                    ),
                    if (member.isPet) ...<Widget>[
                      const SizedBox(width: 5),
                      const StatusPill(
                        label: 'Pet',
                        foreground: AppPalette.violetDark,
                        background: AppPalette.violetSoft,
                      ),
                    ],
                  ],
                ),
                const SizedBox(height: 3),
                Text(
                  member.isPet
                      ? 'Medication profile · manager administered'
                      : 'Medication profile · household member',
                  style: const TextStyle(color: AppPalette.muted, fontSize: 10),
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
