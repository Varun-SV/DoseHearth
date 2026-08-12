import 'package:dosehearth_mobile/src/app.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

Future<(FakeSecureStore, ScriptedAuthApi)> _pumpAuthApp(WidgetTester tester) async {
  final FakeSecureStore store = FakeSecureStore();
  final ScriptedAuthApi api = ScriptedAuthApi('https://dosehearth.test');
  await tester.pumpWidget(
    DoseHearthApp(
      secureStore: store,
      apiFactory: (_) => api,
    ),
  );
  await tester.pumpAndSettle();
  return (store, api);
}

Future<void> _signIn(WidgetTester tester, String loginName) async {
  await tester.enterText(find.byKey(const Key('server-url')), 'https://dosehearth.test');
  await tester.enterText(find.byKey(const Key('login-name')), loginName);
  await tester.enterText(find.byKey(const Key('login-password')), 'password');
  final Finder signIn = find.byKey(const Key('sign-in'));
  await tester.ensureVisible(signIn);
  await tester.pumpAndSettle();
  await tester.tap(signIn);
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('app starts at real server-backed login with no role selector',
      (WidgetTester tester) async {
    await _pumpAuthApp(tester);

    expect(find.text('DoseHearth'), findsOneWidget);
    expect(find.text('Sign in to your household'), findsOneWidget);
    expect(find.byKey(const Key('server-url')), findsOneWidget);
    expect(find.textContaining('no client-side role selector'), findsOneWidget);
    expect(find.text('Mockup role preview'), findsNothing);
    expect(find.byKey(const Key('preview-data-warning')), findsNothing);
  });

  testWidgets('member login routes to self-scoped member dashboard',
      (WidgetTester tester) async {
    await _pumpAuthApp(tester);
    await _signIn(tester, 'member');

    expect(find.textContaining('Authenticated as Member · member'), findsOneWidget);
    expect(find.text('Private member view'), findsOneWidget);
    expect(find.text('My profile only'), findsOneWidget);
    expect(find.text('Family'), findsNothing);
    expect(find.byKey(const Key('preview-data-warning')), findsOneWidget);
    expect(find.textContaining('not records from your DoseHearth server'), findsOneWidget);
  });

  testWidgets('manager login routes to household-wide dashboard',
      (WidgetTester tester) async {
    await _pumpAuthApp(tester);
    await _signIn(tester, 'manager');

    expect(find.textContaining('Authenticated as Manager · manager'), findsOneWidget);
    expect(find.text('Household manager · all profiles'), findsOneWidget);
    expect(find.text('Family'), findsOneWidget);
    expect(find.text('Amma'), findsWidgets);
    expect(find.byKey(const Key('preview-data-warning')), findsOneWidget);
    expect(find.textContaining('not records from your DoseHearth server'), findsOneWidget);
  });

  testWidgets('caregiver login never receives the household-wide family shell',
      (WidgetTester tester) async {
    await _pumpAuthApp(tester);
    await _signIn(tester, 'caregiver');

    expect(find.text('Caregiver access'), findsOneWidget);
    expect(find.textContaining('1 profile delegated'), findsOneWidget);
    expect(find.text('Family'), findsNothing);
    expect(find.text('Amma'), findsNothing);
    expect(find.byKey(const Key('preview-data-warning')), findsNothing);
  });

  testWidgets('unlinked member fails closed after authentication',
      (WidgetTester tester) async {
    await _pumpAuthApp(tester);
    await _signIn(tester, 'unlinked');

    expect(find.text('No medication profile is assigned'), findsOneWidget);
    expect(find.text('Family'), findsNothing);
    expect(find.text('Amma'), findsNothing);
    expect(find.byKey(const Key('preview-data-warning')), findsNothing);
  });

  testWidgets('manager-issued password forces password replacement',
      (WidgetTester tester) async {
    await _pumpAuthApp(tester);
    await _signIn(tester, 'reset-member');

    expect(find.text('Choose your own password'), findsOneWidget);
    expect(find.byKey(const Key('change-password')), findsOneWidget);
    expect(find.byKey(const Key('preview-data-warning')), findsNothing);
  });

  testWidgets('sign out returns to login and clears the active session UI',
      (WidgetTester tester) async {
    final (FakeSecureStore store, _) = await _pumpAuthApp(tester);
    await _signIn(tester, 'member');

    await tester.tap(find.byTooltip('Session'));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('sign-out')));
    await tester.pumpAndSettle();

    expect(find.text('Sign in to your household'), findsOneWidget);
    expect(store.values.containsKey('auth.session.v1'), isFalse);
  });

  testWidgets('manager reminder flow remains reachable after real login',
      (WidgetTester tester) async {
    await _pumpAuthApp(tester);
    await _signIn(tester, 'manager');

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
