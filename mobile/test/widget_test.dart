import 'package:dosehearth_mobile/src/app.dart';
import 'package:dosehearth_mobile/src/presentation/today_page.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('dashboard reflects the approved mobile foundation',
      (WidgetTester tester) async {
    await tester.pumpWidget(const DoseHearthApp());

    expect(find.text('DoseHearth'), findsOneWidget);
    expect(find.textContaining('Household connected'), findsOneWidget);
    // HouseholdHomeShell keeps every tab mounted in an IndexedStack, so both
    // of these strings also appear, offstage, inside MedicinesPage (its own
    // "Telmisartan 40 mg" list item, and its "Medicines" header echoing the
    // bottom-nav label) — scope to the visible TodayPage and the nav bar.
    expect(
      find.descendant(
        of: find.byType(TodayPage),
        matching: find.text('Telmisartan 40 mg'),
      ),
      findsOneWidget,
    );
    expect(
      find.descendant(
        of: find.byType(NavigationBar),
        matching: find.text('Medicines'),
      ),
      findsOneWidget,
    );
    expect(find.byIcon(Icons.home_rounded), findsOneWidget);
  });

  testWidgets('connection foundation is reachable from household status',
      (WidgetTester tester) async {
    await tester.pumpWidget(const DoseHearthApp());

    await tester.tap(find.textContaining('Household connected'));
    await tester.pumpAndSettle();

    expect(find.text('Welcome to DoseHearth'), findsOneWidget);
    expect(find.text('Connect securely'), findsOneWidget);
    expect(find.text('Scan QR instead'), findsOneWidget);
  });

  testWidgets('dose reminder exposes required resolution actions',
      (WidgetTester tester) async {
    await tester.pumpWidget(const DoseHearthApp());

    final Finder openReminder = find.text('Open reminder');
    await tester.ensureVisible(openReminder);
    await tester.pumpAndSettle();
    await tester.tap(openReminder);
    await tester.pumpAndSettle();

    expect(find.text('Mark as taken'), findsOneWidget);
    expect(find.text('Snooze 10 min'), findsOneWidget);
    expect(find.text('I cannot take this'), findsOneWidget);
  });
}
