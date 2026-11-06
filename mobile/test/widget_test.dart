import 'package:dosehearth_mobile/src/app.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

Future<(FakeSecureStore, ScriptedAuthApi)> _pumpAuthApp(WidgetTester tester) async {
  final FakeSecureStore store = FakeSecureStore();
  final ScriptedAuthApi api = ScriptedAuthApi('https://dosehearth.test');
  await tester.pumpWidget(DoseHearthApp(secureStore: store, apiFactory: (_) => api));
  await tester.pumpAndSettle();
  return (store, api);
}

Future<void> _signIn(WidgetTester tester, String loginName) async {
  await tester.enterText(find.byKey(const Key('server-url')), 'https://dosehearth.test');
  await tester.enterText(find.byKey(const Key('login-name')), loginName);
  await tester.enterText(find.byKey(const Key('login-password')), 'password');
  await tester.tap(find.byKey(const Key('sign-in')));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('app starts at server-backed login with no preview role selector', (WidgetTester tester) async {
    await _pumpAuthApp(tester);

    expect(find.text('DoseHearth'), findsOneWidget);
    expect(find.text('Sign in to your household'), findsOneWidget);
    expect(find.byKey(const Key('server-url')), findsOneWidget);
    expect(find.textContaining('no client-side role selector'), findsOneWidget);
    expect(find.text('Mockup role preview'), findsNothing);
    expect(find.byKey(const Key('preview-data-warning')), findsNothing);
  });

  testWidgets('server URL starts empty with an HTTP example and setup help', (WidgetTester tester) async {
    await _pumpAuthApp(tester);

    final TextField serverField = tester.widget<TextField>(find.byKey(const Key('server-url')));
    expect(serverField.controller!.text, isEmpty);
    expect(serverField.decoration!.hintText, 'http://192.168.1.20:8765');
    expect(
      serverField.decoration!.helperText,
      'The address shown in the DoseHearth tray menu on the server PC. Away from home, use its Tailscale address.',
    );
  });

  testWidgets('scheme-less server address hits the HTTP consent gate before login', (WidgetTester tester) async {
    final (_, ScriptedAuthApi api) = await _pumpAuthApp(tester);

    await tester.enterText(find.byKey(const Key('server-url')), '192.168.1.20:8765');
    await tester.enterText(find.byKey(const Key('login-name')), 'member');
    await tester.enterText(find.byKey(const Key('login-password')), 'password');
    await tester.tap(find.byKey(const Key('sign-in')));
    await tester.pumpAndSettle();

    expect(find.text('Unencrypted connection'), findsOneWidget);
    expect(api.loginCalls, 0);

    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();

    expect(find.text('Unencrypted connection'), findsNothing);
    expect(api.loginCalls, 0);
  });

  testWidgets('unlinked member fails closed without opening a data surface', (WidgetTester tester) async {
    await _pumpAuthApp(tester);
    await _signIn(tester, 'unlinked');

    expect(find.text('No medication profile is assigned'), findsOneWidget);
    expect(find.byKey(const Key('server-record-count')), findsNothing);
    expect(find.byKey(const Key('preview-data-warning')), findsNothing);
  });
}
