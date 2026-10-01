import 'package:dosehearth_mobile/src/auth/auth_controller.dart';
import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/auth/auth_storage.dart';
import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:dosehearth_mobile/src/presentation/home_shell.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _FailingRefreshPersistence implements AuthSessionPersistence {
  _FailingRefreshPersistence(this.stored);

  AuthSession? stored;

  @override
  Future<void> clearSession() async {
    stored = null;
  }

  @override
  Future<AuthSession?> loadSession() async => stored;

  @override
  Future<String?> loadServerUrl() async => stored?.serverUrl;

  @override
  Future<void> saveServerUrl(String serverUrl) async {}

  @override
  Future<void> saveSession(AuthSession session) async {
    throw StateError('secure session persistence failed');
  }
}

class _RecordDataApi implements DoseHearthDataApi {
  // Keep server-returned "today" data inside the UI's rolling visibility
  // window. The nominalLocal value below stays fixed because this test does
  // not assert wall-clock formatting.
  final DateTime now = DateTime.now().toUtc();

  @override
  Future<int> dataRevision(String accessToken) async => 1;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async => <MobileProfile>[
        const MobileProfile(
          id: 'profile-1',
          displayName: 'Member',
          profileType: 'adult',
        ),
      ];

  @override
  Future<List<MobileMedication>> medications(String accessToken) async => <MobileMedication>[
        const MobileMedication(
          id: 'med-1',
          exactWording: 'Medication Alpha',
          canonicalUnit: 'tablet',
          activeIngredient: 'Ingredient A',
          strengthValue: 10,
          strengthUnit: 'mg',
          doseForm: 'tablet',
        ),
      ];

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async => <MobileRegimen>[
        MobileRegimen(
          id: 'regimen-1',
          profileId: 'profile-1',
          medicationId: 'med-1',
          medicationWording: 'Medication Alpha',
          status: 'active',
          scheduleRule: const <String, Object?>{
            'kind': 'fixed',
            'local_times': <String>['08:00'],
          },
          doseQuantity: 1,
          doseUnit: 'tablet',
          homeTimezone: 'Asia/Kolkata',
          timezoneBehavior: 'home',
          startAt: now,
        ),
      ];

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async => <MobileScheduledDose>[
        MobileScheduledDose(
          occurrenceId: 'occurrence-1',
          regimenId: 'regimen-1',
          profileId: 'profile-1',
          profileName: 'Member',
          medicationId: 'med-1',
          medicationWording: 'Medication Alpha',
          scheduledAt: now,
          nominalLocal: '2026-08-14T09:30:00',
          doseQuantity: 1,
          doseUnit: 'tablet',
          status: 'due',
          timezone: 'Asia/Kolkata',
        ),
      ];

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async => <MobileDoseRecord>[
        MobileDoseRecord(
          id: 'record-1',
          regimenId: 'regimen-1',
          profileId: 'profile-1',
          occurrenceId: 'occurrence-0',
          action: 'taken',
          occurredAt: now.subtract(const Duration(hours: 8)),
          recordedAt: now.subtract(const Duration(hours: 8)),
        ),
      ];

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async => <MobileStockLot>[
        MobileStockLot(
          id: 'lot-1',
          medicationId: 'med-1',
          quantity: 18,
          canonicalUnit: 'tablet',
          batchNumber: 'BATCH-1',
          expiresOn: DateTime.utc(2027, 1, 31),
          location: 'Medicine cabinet',
        ),
      ];
}

PrincipalSnapshot _samePrincipal(AuthSession session) => PrincipalSnapshot(
      accountId: session.accountId,
      householdId: session.householdId,
      loginName: session.loginName,
      displayName: session.displayName,
      role: session.role,
      passwordResetRequired: session.passwordResetRequired,
      profileScope: session.profileScope,
    );

void main() {
  test('unchanged authorization persistence failure signs out fail closed', () async {
    final AuthSession stored = sessionFor();
    final _FailingRefreshPersistence persistence = _FailingRefreshPersistence(stored);
    final ScriptedAuthApi api = ScriptedAuthApi(stored.serverUrl)
      ..principal = _samePrincipal(stored);
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: SecureProfileCachePruner(FakeSecureStore()),
      apiFactory: (_) => api,
    );

    await controller.initialize();

    expect(controller.phase, AuthPhase.signedOut);
    expect(controller.session, isNull);
    expect(persistence.stored, isNull);
    expect(controller.message, contains('Secure session storage'));
  });

  testWidgets('server home renders every fetched record collection', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1080, 5000);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final AuthSession session = sessionFor();
    final _RecordDataApi api = _RecordDataApi();

    await tester.pumpWidget(
      MaterialApp(
        home: ServerDrivenHome(
          session: session,
          authorizationGeneration: 1,
          authorizationIsCurrent: (_) => true,
          secureStore: FakeSecureStore(),
          dataApiFactory: (_) => api,
          authorizationOffline: false,
          onAuthorizationRejected: () async {},
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('authorized-profile-profile-1')), findsOneWidget);
    expect(find.byKey(const Key('today-dose-occurrence-1')), findsOneWidget);
    expect(find.byKey(const Key('medication-med-1')), findsOneWidget);
    expect(find.byKey(const Key('regimen-regimen-1')), findsOneWidget);
    expect(find.byKey(const Key('dose-history-record-1')), findsOneWidget);
    expect(find.byKey(const Key('stock-lot-lot-1')), findsOneWidget);
    // Section headers render their title upper-cased (see SectionHeader).
    expect(find.text('TODAY'), findsOneWidget);
    expect(find.text('MEDICATIONS'), findsOneWidget);
    expect(find.text('REGIMENS'), findsOneWidget);
    expect(find.text('DOSE HISTORY'), findsOneWidget);
    expect(find.text('INVENTORY'), findsOneWidget);
  });
}
