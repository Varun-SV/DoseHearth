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
      child: onTap == null ? content : InkWell(onTap: onTap, child: content),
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
          TextButton(onPressed: onAction, child: Text(action!)),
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
