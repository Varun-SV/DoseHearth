import 'package:flutter/material.dart';

abstract final class AppPalette {
  static const Color violet = Color(0xFF5E3FD3);
  static const Color violetDark = Color(0xFF4327B6);
  static const Color violetSoft = Color(0xFFF0ECFF);
  static const Color orange = Color(0xFFFF5A18);
  static const Color orangeSoft = Color(0xFFFFEEE5);
  static const Color green = Color(0xFF24A868);
  static const Color greenSoft = Color(0xFFE8F7EF);
  static const Color ink = Color(0xFF181526);
  static const Color muted = Color(0xFF696778);
  static const Color border = Color(0xFFE8E5EF);
  static const Color canvas = Color(0xFFF8F7FB);
}

class DemoMember {
  const DemoMember({
    required this.initials,
    required this.name,
    required this.color,
    this.isPet = false,
  });

  final String initials;
  final String name;
  final Color color;
  final bool isPet;
}

const List<DemoMember> demoMembers = <DemoMember>[
  DemoMember(initials: 'VS', name: 'Varun', color: AppPalette.violet),
  DemoMember(initials: 'AM', name: 'Amma', color: Color(0xFFE37B3D)),
  DemoMember(initials: 'AC', name: 'Achan', color: Color(0xFF2D9A7A)),
  DemoMember(initials: 'MI', name: 'Milo', color: Color(0xFF3977BD), isPet: true),
];

class DoseHearthLogo extends StatelessWidget {
  const DoseHearthLogo({this.compact = false, super.key});

  final bool compact;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Container(
          width: compact ? 34 : 42,
          height: compact ? 34 : 42,
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
              colors: <Color>[Color(0xFF765DE5), AppPalette.violetDark],
            ),
            borderRadius: BorderRadius.circular(compact ? 11 : 14),
          ),
          child: Icon(
            Icons.favorite_rounded,
            color: Colors.white,
            size: compact ? 20 : 26,
          ),
        ),
        const SizedBox(width: 10),
        Text(
          'DoseHearth',
          style: TextStyle(
            color: AppPalette.violetDark,
            fontSize: compact ? 20 : 24,
            fontWeight: FontWeight.w900,
            letterSpacing: -.4,
          ),
        ),
      ],
    );
  }
}

class SoftCard extends StatelessWidget {
  const SoftCard({
    required this.child,
    this.padding = const EdgeInsets.all(16),
    this.background = Colors.white,
    this.borderColor = AppPalette.border,
    this.onTap,
    super.key,
  });

  final Widget child;
  final EdgeInsetsGeometry padding;
  final Color background;
  final Color borderColor;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final Widget content = Padding(padding: padding, child: child);
    return Material(
      color: background,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(20),
        side: BorderSide(color: borderColor),
      ),
      clipBehavior: Clip.antiAlias,
      child: onTap == null
          ? content
          : InkWell(
              onTap: onTap,
              child: content,
            ),
    );
  }
}

class SectionHeader extends StatelessWidget {
  const SectionHeader({
    required this.title,
    this.action,
    this.onAction,
    super.key,
  });

  final String title;
  final String? action;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        Expanded(
          child: Text(
            title.toUpperCase(),
            style: const TextStyle(
              color: AppPalette.violetDark,
              fontSize: 12,
              fontWeight: FontWeight.w900,
              letterSpacing: .5,
            ),
          ),
        ),
        if (action != null)
          TextButton(
            onPressed: onAction,
            child: Text(action!),
          ),
      ],
    );
  }
}

class MemberAvatar extends StatelessWidget {
  const MemberAvatar({
    required this.member,
    this.selected = false,
    this.radius = 24,
    super.key,
  });

  final DemoMember member;
  final bool selected;
  final double radius;

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        AnimatedContainer(
          duration: const Duration(milliseconds: 180),
          padding: const EdgeInsets.all(3),
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            border: Border.all(
              color: selected ? AppPalette.violet : AppPalette.border,
              width: selected ? 2 : 1,
            ),
          ),
          child: CircleAvatar(
            radius: radius,
            backgroundColor: member.color,
            child: Icon(
              member.isPet ? Icons.pets_rounded : Icons.person_rounded,
              color: Colors.white,
              size: radius,
            ),
          ),
        ),
        const SizedBox(height: 6),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Text(
              member.name,
              style: TextStyle(
                color: selected ? AppPalette.violetDark : AppPalette.ink,
                fontSize: 12,
                fontWeight: selected ? FontWeight.w800 : FontWeight.w600,
              ),
            ),
            if (member.isPet) ...<Widget>[
              const SizedBox(width: 3),
              const Icon(Icons.pets_rounded, size: 11, color: AppPalette.violet),
            ],
          ],
        ),
      ],
    );
  }
}

class StatusPill extends StatelessWidget {
  const StatusPill({
    required this.label,
    required this.foreground,
    required this.background,
    this.icon,
    super.key,
  });

  final String label;
  final Color foreground;
  final Color background;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          if (icon != null) ...<Widget>[
            Icon(icon, size: 15, color: foreground),
            const SizedBox(width: 5),
          ],
          Text(
            label,
            style: TextStyle(
              color: foreground,
              fontSize: 11,
              fontWeight: FontWeight.w800,
            ),
          ),
        ],
      ),
    );
  }
}

class OfflinePrivacyBar extends StatelessWidget {
  const OfflinePrivacyBar({super.key});

  @override
  Widget build(BuildContext context) {
    return Container(
      key: const Key('preview-data-warning'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 9),
      decoration: const BoxDecoration(
        color: AppPalette.orangeSoft,
        border: Border(top: BorderSide(color: AppPalette.orange)),
      ),
      child: const Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Icon(Icons.warning_amber_rounded, size: 17, color: AppPalette.orange),
              SizedBox(width: 7),
              Expanded(
                child: Text(
                  'PREVIEW DATA ONLY · Medication cards above are synthetic UI examples — not records from your DoseHearth server.',
                  style: TextStyle(
                    color: AppPalette.ink,
                    fontSize: 10,
                    fontWeight: FontWeight.w900,
                    height: 1.25,
                  ),
                ),
              ),
            ],
          ),
          SizedBox(height: 5),
          Row(
            children: <Widget>[
              Icon(Icons.lock_outline_rounded, size: 13, color: AppPalette.muted),
              SizedBox(width: 5),
              Expanded(
                child: Text(
                  'Real medication sync is not connected yet · Private · Pre-alpha',
                  style: TextStyle(color: AppPalette.muted, fontSize: 9),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
