import 'package:flutter/material.dart';

import '../domain/dose_event.dart';
import 'ui.dart';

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
      SnackBar(
        content: Text('${resolution.name} recorded locally and queued for sync.'),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final bool resolved = _resolution != null;
    return PopScope(
      canPop: resolved,
      child: Scaffold(
        appBar: AppBar(
          automaticallyImplyLeading: resolved,
          title: const DoseHearthLogo(compact: true),
          actions: const <Widget>[
            Padding(
              padding: EdgeInsets.only(right: 16),
              child: Badge(
                label: Text('3'),
                backgroundColor: AppPalette.orange,
                child: Icon(Icons.notifications_none_rounded),
              ),
            ),
          ],
        ),
        body: SafeArea(
          child: ListView(
            padding: const EdgeInsets.fromLTRB(18, 18, 18, 28),
            children: <Widget>[
              const Icon(
                Icons.notifications_active_rounded,
                color: AppPalette.orange,
                size: 38,
              ),
              const SizedBox(height: 10),
              const Text(
                'Time to take\nyour medicine',
                textAlign: TextAlign.center,
                style: TextStyle(
                  color: AppPalette.violetDark,
                  fontSize: 32,
                  height: 1.08,
                  fontWeight: FontWeight.w900,
                ),
              ),
              const SizedBox(height: 6),
              const Text(
                'Please take your medicine as scheduled.',
                textAlign: TextAlign.center,
                style: TextStyle(color: AppPalette.muted, fontSize: 13),
              ),
              const SizedBox(height: 20),
              const _DoseDetailsCard(),
              const SizedBox(height: 14),
              SizedBox(
                height: 58,
                child: FilledButton.icon(
                  onPressed: () => _record(DoseResolution.taken),
                  style: FilledButton.styleFrom(
                    backgroundColor: AppPalette.orange,
                  ),
                  icon: const Icon(Icons.check_circle_rounded),
                  label: const Text(
                    'Mark as taken',
                    style: TextStyle(fontSize: 17, fontWeight: FontWeight.w900),
                  ),
                ),
              ),
              const SizedBox(height: 10),
              Row(
                children: <Widget>[
                  Expanded(
                    child: OutlinedButton.icon(
                      onPressed: () => _record(DoseResolution.snoozed),
                      icon: const Icon(Icons.snooze_rounded),
                      label: const Text('Snooze 10 min'),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: OutlinedButton.icon(
                      onPressed: () => _record(DoseResolution.held),
                      icon: const Icon(Icons.block_rounded),
                      label: const Text('I cannot take this'),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 14),
              const SoftCard(
                background: AppPalette.orangeSoft,
                borderColor: Color(0xFFFFD7C2),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Icon(Icons.warning_amber_rounded,
                        color: AppPalette.orange, size: 28),
                    SizedBox(width: 10),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: <Widget>[
                          Text(
                            'Unresolved doses will re-alert',
                            style: TextStyle(
                              color: AppPalette.orange,
                              fontSize: 13,
                              fontWeight: FontWeight.w900,
                            ),
                          ),
                          SizedBox(height: 3),
                          Text(
                            'If not taken, DoseHearth can remind you again and may notify the household manager according to the regimen policy.',
                            style: TextStyle(color: AppPalette.muted, fontSize: 10),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 12),
              const _ManagerCard(),
              const SizedBox(height: 20),
              const SectionHeader(title: 'About this dose'),
              const SizedBox(height: 8),
              const SoftCard(
                padding: EdgeInsets.zero,
                child: Column(
                  children: <Widget>[
                    ListTile(
                      leading: Icon(Icons.history_rounded, color: AppPalette.violet),
                      title: Text('Last taken', style: TextStyle(fontSize: 11)),
                      subtitle: Text(
                        'Yesterday, 10:00 AM',
                        style: TextStyle(fontWeight: FontWeight.w800),
                      ),
                      trailing: StatusPill(
                        label: 'On time',
                        foreground: AppPalette.green,
                        background: AppPalette.greenSoft,
                        icon: Icons.check_circle_rounded,
                      ),
                    ),
                    Divider(height: 1, indent: 58, color: AppPalette.border),
                    ListTile(
                      leading: Icon(Icons.description_outlined,
                          color: AppPalette.violet),
                      title: Text('Special instructions', style: TextStyle(fontSize: 11)),
                      subtitle: Text(
                        'Take after a meal. Follow the reviewed prescription instructions.',
                        style: TextStyle(fontWeight: FontWeight.w700),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 12),
              Text(
                resolved
                    ? 'Recorded locally. You may return to the household dashboard.'
                    : 'Resolve or snooze this reminder before leaving this screen.',
                textAlign: TextAlign.center,
                style: const TextStyle(color: AppPalette.muted, fontSize: 10),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _DoseDetailsCard extends StatelessWidget {
  const _DoseDetailsCard();

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      background: const Color(0xFFF3F0FF),
      borderColor: const Color(0xFFE4DEFF),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Row(
            children: <Widget>[
              CircleAvatar(
                radius: 25,
                backgroundColor: Color(0xFFE37B3D),
                child: Icon(Icons.person_rounded, color: Colors.white),
              ),
              SizedBox(width: 12),
              Expanded(
                child: Text(
                  'Amma',
                  style: TextStyle(
                    color: AppPalette.ink,
                    fontSize: 21,
                    fontWeight: FontWeight.w900,
                  ),
                ),
              ),
              Icon(Icons.water_drop_outlined,
                  color: Color(0xFF9E8CF0), size: 36),
            ],
          ),
          const SizedBox(height: 14),
          const Text(
            'Telmisartan 40 mg',
            style: TextStyle(
              color: AppPalette.violetDark,
              fontSize: 25,
              fontWeight: FontWeight.w900,
            ),
          ),
          const SizedBox(height: 6),
          const Row(
            children: <Widget>[
              Icon(Icons.medication_outlined, size: 16, color: AppPalette.violet),
              SizedBox(width: 5),
              Text('1 tablet', style: TextStyle(color: AppPalette.muted, fontSize: 11)),
              Padding(
                padding: EdgeInsets.symmetric(horizontal: 8),
                child: Text('·', style: TextStyle(color: AppPalette.muted)),
              ),
              Icon(Icons.restaurant_outlined, size: 15, color: AppPalette.violet),
              SizedBox(width: 5),
              Text('After food', style: TextStyle(color: AppPalette.muted, fontSize: 11)),
            ],
          ),
          const SizedBox(height: 16),
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(16),
            ),
            child: const Row(
              children: <Widget>[
                Icon(Icons.schedule_rounded, color: AppPalette.violet),
                SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text('Due time',
                          style: TextStyle(color: AppPalette.muted, fontSize: 10)),
                      Text(
                        '10:00 AM',
                        style: TextStyle(
                          color: AppPalette.violetDark,
                          fontSize: 21,
                          fontWeight: FontWeight.w900,
                        ),
                      ),
                    ],
                  ),
                ),
                SizedBox(height: 44, child: VerticalDivider(color: AppPalette.border)),
                SizedBox(width: 10),
                Icon(Icons.circle, color: AppPalette.orange, size: 15),
                SizedBox(width: 8),
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text('Status',
                        style: TextStyle(color: AppPalette.muted, fontSize: 10)),
                    Text(
                      'Due now',
                      style: TextStyle(
                        color: AppPalette.orange,
                        fontSize: 18,
                        fontWeight: FontWeight.w900,
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _ManagerCard extends StatelessWidget {
  const _ManagerCard();

  @override
  Widget build(BuildContext context) {
    return SoftCard(
      child: Row(
        children: <Widget>[
          const CircleAvatar(
            radius: 22,
            backgroundColor: Color(0xFF2D9A7A),
            child: Icon(Icons.person_rounded, color: Colors.white),
          ),
          const SizedBox(width: 10),
          const Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  'Household manager',
                  style: TextStyle(
                    color: AppPalette.green,
                    fontSize: 10,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                Text(
                  'Achan',
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.w900),
                ),
                Text(
                  'Contact details are only shown after enrollment.',
                  style: TextStyle(color: AppPalette.muted, fontSize: 9),
                ),
              ],
            ),
          ),
          OutlinedButton.icon(
            onPressed: null,
            icon: const Icon(Icons.call_outlined, size: 16),
            label: const Text('Call'),
          ),
        ],
      ),
    );
  }
}
