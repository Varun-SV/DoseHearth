import 'package:dosehearth_mobile/src/app.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Future<void> _openManagerDashboard(WidgetTester tester) async {
  final Finder scrollable = find.byType(Scrollable).first;
  final Finder manager = find.text('Manager');
  await tester.scrollUntilVisible(manager, 240, scrollable: scrollable);
  await tester.tap(manager);
  await tester.pump();

  final Finder signIn = find.text('Sign in');
  await tester.scrollUntilVisible(signIn, -240, scrollable: scrollable);
  await tester.tap(signIn);
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('app starts at the role-aware household login mockup',
      (WidgetTester tester) async {
    await tester.pumpWidget(const DoseHearthApp());

    expect(find.text('DoseHearth'), findsOneWidget);
    expect(find.text('Sign in to your household'), findsOneWidget);
    expect(find.textContaining('Connected securely'), findsOneWidget);
    expect(find.textContaining('Profile access is enforced'), findsOneWidget);
  });

  testWidgets('member preview contains only self-scoped navigation and data',
      (WidgetTester tester) async {
    await tester.pumpWidget(const DoseHearthApp());

    // Family member is the default design-preview role.
    await tester.tap(find.text('Sign in'));
    await tester.pumpAndSettle();

    expect(find.text('Varun · Member · self profile only'), findsOneWidget);
    expect(find.text('Private member view'), findsOneWidget);
    expect(find.text('My profile only'), findsOneWidget);
    expect(find.text('Family'), findsNothing);
    expect(find.text('Amma'), findsNothing);
    expect(find.text('Achan'), findsNothing);

    await tester.tap(find.text('Medicines'));
    await tester.pump();
    expect(find.text('My medicines'), findsOneWidget);
    expect(find.textContaining('Only medicines assigned to Varun'),
        findsOneWidget);
  });

  testWidgets('manager preview keeps the household-wide dashboard',
      (WidgetTester tester) async {
    await tester.pumpWidget(const DoseHearthApp());
    await _openManagerDashboard(tester);

    expect(find.text('Household manager · all profiles'), findsOneWidget);
    expect(find.text('Family'), findsOneWidget);
    expect(find.text('Amma'), findsWidgets);
    expect(find.text('Add'), findsOneWidget);
  });

  testWidgets('server connection foundation is reachable from login',
      (WidgetTester tester) async {
    await tester.pumpWidget(const DoseHearthApp());

    await tester.tap(find.text('Change'));
    await tester.pumpAndSettle();

    expect(find.text('Welcome to DoseHearth'), findsOneWidget);
    expect(find.text('Connect securely'), findsOneWidget);
    expect(find.text('Scan QR instead'), findsOneWidget);
  });

  testWidgets('manager dose reminder still exposes resolution actions',
      (WidgetTester tester) async {
    await tester.pumpWidget(const DoseHearthApp());
    await _openManagerDashboard(tester);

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
