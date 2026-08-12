import 'package:flutter/material.dart';

import 'ui.dart';

class MedicinesPage extends StatelessWidget {
  const MedicinesPage({super.key});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 24),
      children: <Widget>[
        const _MedicinesHeader(),
        const SizedBox(height: 14),
        const SectionHeader(title: 'My medicines'),
        const SizedBox(height: 8),
        const _MedicineCard(
          owner: 'Amma',
          medicine: 'Telmisartan 40 mg',
          regimen: '1 tablet · After food · Once daily',
          stock: '12 tablets left',
          expiry: 'Expires in 45 days',
          badge: 'Low stock',
          badgeColor: AppPalette.orange,
          avatarColor: Color(0xFFE37B3D),
        ),
        const SizedBox(height: 10),
        const _MedicineCard(
          owner: 'Achan',
          medicine: 'Atorvastatin 10 mg',
          regimen: '1 tablet · After food · Once daily',
          stock: '28 tablets left',
          expiry: 'Expires in 120 days',
          badge: 'In stock',
          badgeColor: AppPalette.green,
          avatarColor: Color(0xFF2D9A7A),
        ),
        const SizedBox(height: 10),
        const _MedicineCard(
          owner: 'Varun',
          medicine: 'Vitamin D3 60,000 IU',
          regimen: '1 capsule · After food · Once weekly',
          stock: '2 capsules left',
          expiry: 'Expires in 12 days',
          badge: 'Expiring soon',
          badgeColor: AppPalette.orange,
          avatarColor: AppPalette.violet,
        ),
        const SizedBox(height: 16),
        FilledButton.icon(
          onPressed: () {},
          icon: const Icon(Icons.document_scanner_outlined),
          label: const Text('Add / Scan prescription'),
        ),
        const SizedBox(height: 20),
        const SectionHeader(title: 'Prescription OCR review'),
        const SizedBox(height: 8),
        const _OcrReviewCard(),
      ],
    );
  }
}

class _MedicinesHeader extends StatelessWidget {
  const _MedicinesHeader();

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        Expanded(
          child: Text(
            'Medicines',
            style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                  color: AppPalette.ink,
                  fontWeight: FontWeight.w900,
                ),
          ),
        ),
        const StatusPill(
          label: 'Sort A–Z',
          foreground: AppPalette.violetDark,
          background: AppPalette.violetSoft,
          icon: Icons.sort_by_alpha_rounded,
        ),
      ],
    );
  }
}

class _MedicineCard extends StatelessWidget {
  const _MedicineCard({
    required this.owner,
    required this.medicine,
    required this.regimen,
    required this.stock,
    required this.expiry,
    required this.badge,
    required this.badgeColor,
    required this.avatarColor,
  });

  final String owner;
  final String medicine;
  final String regimen;
  final String stock;
  final String expiry;
  final String badge;
  final Color badgeColor;
  final Color avatarColor;

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      child: Column(
        children: <Widget>[
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              CircleAvatar(
                radius: 24,
                backgroundColor: avatarColor,
                child: const Icon(Icons.person_rounded, color: Colors.white),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      medicine,
                      style: const TextStyle(
                        color: AppPalette.ink,
                        fontSize: 16,
                        fontWeight: FontWeight.w900,
                      ),
                    ),
                    Text(
                      owner,
                      style: const TextStyle(
                        color: AppPalette.muted,
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(height: 5),
                    Text(
                      regimen,
                      style: const TextStyle(color: AppPalette.muted, fontSize: 10),
                    ),
                  ],
                ),
              ),
              StatusPill(
                label: badge,
                foreground: badgeColor,
                background: badgeColor.withValues(alpha: .1),
                icon: badgeColor == AppPalette.green
                    ? Icons.check_circle_rounded
                    : Icons.priority_high_rounded,
              ),
            ],
          ),
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 12),
            child: Divider(height: 1, color: AppPalette.border),
          ),
          Row(
            children: <Widget>[
              const Icon(Icons.inventory_2_outlined,
                  color: AppPalette.violet, size: 16),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  stock,
                  style: const TextStyle(
                    color: AppPalette.violetDark,
                    fontSize: 11,
                    fontWeight: FontWeight.w800,
                  ),
                ),
              ),
              Text(
                expiry,
                style: TextStyle(
                  color: badgeColor == AppPalette.orange
                      ? AppPalette.orange
                      : AppPalette.muted,
                  fontSize: 10,
                  fontWeight: badgeColor == AppPalette.orange
                      ? FontWeight.w700
                      : FontWeight.w500,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _OcrReviewCard extends StatelessWidget {
  const _OcrReviewCard();

  @override
  Widget build(BuildContext context) {
    const List<(String, String, IconData)> fields = <(String, String, IconData)>[
      ('Medicine', 'Azithromycin', Icons.medication_outlined),
      ('Strength', '500 mg', Icons.straighten_rounded),
      ('Frequency', '1 tablet · Once daily', Icons.repeat_rounded),
      ('Duration', '5 days', Icons.timelapse_rounded),
    ];

    return SoftCard(
      background: const Color(0xFFF7F3FF),
      borderColor: const Color(0xFFE2D9FF),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Row(
            children: <Widget>[
              Icon(Icons.document_scanner_outlined,
                  color: AppPalette.violetDark, size: 20),
              SizedBox(width: 8),
              Expanded(
                child: Text(
                  'Extracted prescription',
                  style: TextStyle(
                    color: AppPalette.violetDark,
                    fontSize: 15,
                    fontWeight: FontWeight.w900,
                  ),
                ),
              ),
              StatusPill(
                label: 'Needs confirmation',
                foreground: AppPalette.violetDark,
                background: Colors.white,
              ),
            ],
          ),
          const SizedBox(height: 6),
          const Text(
            'No regimen is activated until a household manager reviews every uncertain field.',
            style: TextStyle(color: AppPalette.muted, fontSize: 10),
          ),
          const SizedBox(height: 12),
          ...fields.map<Widget>(
            ((String, String, IconData) field) => Padding(
              padding: const EdgeInsets.symmetric(vertical: 7),
              child: Row(
                children: <Widget>[
                  Icon(field.$3, color: AppPalette.muted, size: 17),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      field.$1,
                      style: const TextStyle(color: AppPalette.muted, fontSize: 11),
                    ),
                  ),
                  Text(
                    field.$2,
                    style: const TextStyle(
                      color: AppPalette.ink,
                      fontSize: 11,
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 10),
          Row(
            children: <Widget>[
              Expanded(
                child: OutlinedButton(
                  onPressed: () {},
                  child: const Text('Review fields'),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: FilledButton(
                  onPressed: () {},
                  child: const Text('Activate regimen'),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
