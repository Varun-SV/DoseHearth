import 'package:flutter/material.dart';

import 'connection_page.dart';
import 'medicines_page.dart';
import 'support_pages.dart';
import 'today_page.dart';
import 'ui.dart';

class HouseholdHomeShell extends StatefulWidget {
  const HouseholdHomeShell({super.key});

  @override
  State<HouseholdHomeShell> createState() => _HouseholdHomeShellState();
}

class _HouseholdHomeShellState extends State<HouseholdHomeShell> {
  int _selectedIndex = 0;

  void _openConnection() {
    Navigator.of(context).push<void>(
      MaterialPageRoute<void>(builder: (_) => const ConnectionPage()),
    );
  }

  @override
  Widget build(BuildContext context) {
    const List<Widget> pages = <Widget>[
      TodayPage(),
      MedicinesPage(),
      RecordsPage(),
      FamilyPage(),
    ];

    return Scaffold(
      appBar: AppBar(
        toolbarHeight: 82,
        titleSpacing: 18,
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            const DoseHearthLogo(compact: true),
            const SizedBox(height: 3),
            InkWell(
              borderRadius: BorderRadius.circular(999),
              onTap: _openConnection,
              child: const Padding(
                padding: EdgeInsets.symmetric(horizontal: 1, vertical: 3),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    Icon(Icons.admin_panel_settings_outlined,
                        color: AppPalette.violet, size: 13),
                    SizedBox(width: 5),
                    Text(
                      'Household manager · all profiles',
                      style: TextStyle(
                        color: AppPalette.muted,
                        fontSize: 10,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    SizedBox(width: 3),
                    Icon(Icons.chevron_right, size: 14, color: AppPalette.muted),
                  ],
                ),
              ),
            ),
          ],
        ),
        actions: <Widget>[
          IconButton(
            tooltip: 'Notifications',
            onPressed: () {},
            icon: const Badge(
              label: Text('3'),
              backgroundColor: AppPalette.orange,
              child: Icon(Icons.notifications_none_rounded),
            ),
          ),
          const SizedBox(width: 8),
        ],
      ),
      body: Column(
        children: <Widget>[
          Expanded(
            child: IndexedStack(
              index: _selectedIndex,
              children: pages,
            ),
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
          NavigationDestination(
            icon: Icon(Icons.people_outline_rounded),
            selectedIcon: Icon(Icons.people_rounded),
            label: 'Family',
          ),
        ],
      ),
    );
  }
}
