import 'package:dosehearth_mobile/src/auth/auth_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_cache.dart';
import 'package:dosehearth_mobile/src/data/mobile_data_controller.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:dosehearth_mobile/src/presentation/home_shell.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _MaskedAuthorizationApi implements DoseHearthDataApi {
  @override
  Future<int> dataRevision(String accessToken) async => 1;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async {
    throw const AuthApiNetworkException('temporary network failure');
  }

  @override
  Future<List<MobileMedication>> medications(String accessToken) async {
    await Future<void>.delayed(const Duration(milliseconds: 20));
    throw const AuthApiHttpException(401, 'authentication required');
  }

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async =>
      const <MobileRegimen>[];

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async =>
      const <MobileScheduledDose>[];

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async =>
      const <MobileDoseRecord>[];

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async =>
      const <MobileStockLot>[];
}

class _LiveDataApi implements DoseHearthDataApi {
  int profileCalls = 0;

  @override
  Future<int> dataRevision(String accessToken) async => 1;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async {
    profileCalls += 1;
    return <MobileProfile>[
      MobileProfile(
        id: 'profile-1',
        displayName: 'Archived member',
        profileType: 'adult',
        archivedAt: DateTime.utc(2026, 8, 1),
      ),
    ];
  }

  @override
  Future<List<MobileMedication>> medications(String accessToken) async =>
      const <MobileMedication>[];

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async =>
      const <MobileRegimen>[];

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async =>
      const <MobileScheduledDose>[];

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async =>
      const <MobileDoseRecord>[];

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async =>
      const <MobileStockLot>[];
}

class _FailingCacheWriteStore extends FakeSecureStore {
  @override
  Future<void> put(String key, String value) async {
    if (key.startsWith('cache.profile:')) {
      throw StateError('secure cache is read-only');
    }
    await super.put(key, value);
  }
}

void main() {
  test('later 401 is observed even when a network failure completes first', () async {
    final session = sessionFor();
    var authorizationCurrent = true;
    var rejectionCalls = 0;
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 3,
      cache: MobileSnapshotCache(FakeSecureStore()),
      apiFactory: (_) => _MaskedAuthorizationApi(),
      authorizationOffline: false,
      authorizationIsCurrent: (_) => authorizationCurrent,
      requestTimeout: const Duration(milliseconds: 100),
      onAuthorizationRejected: () async {
        rejectionCalls += 1;
        authorizationCurrent = false;
      },
    );

    await controller.refresh();
    await Future<void>.delayed(const Duration(milliseconds: 40));

    expect(rejectionCalls, 1);
    expect(controller.snapshot, isNull);
  });

  test('live server snapshot remains visible when encrypted cache write fails', () async {
    final session = sessionFor();
    final _LiveDataApi api = _LiveDataApi();
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 4,
      cache: MobileSnapshotCache(_FailingCacheWriteStore()),
      apiFactory: (_) => api,
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
    );

    await controller.refresh();

    expect(controller.snapshot?.profiles.single.id, 'profile-1');
    expect(controller.snapshot?.profiles.single.isArchived, isTrue);
    expect(controller.usingCachedData, isFalse);
    expect(controller.message, contains('offline cache could not be updated'));
  });

  test('authorized archived profile is persisted for offline scoped access', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    final session = sessionFor();
    final MobileSnapshot snapshot = MobileSnapshot(
      householdId: session.householdId,
      syncedAt: DateTime.utc(2026, 8, 14),
      profiles: <MobileProfile>[
        MobileProfile(
          id: 'profile-1',
          displayName: 'Archived member',
          profileType: 'adult',
          archivedAt: DateTime.utc(2026, 8, 1),
        ),
      ],
      medications: const <MobileMedication>[],
      regimens: const <MobileRegimen>[],
      today: const <MobileScheduledDose>[],
      doseHistory: const <MobileDoseRecord>[],
      stockLots: const <MobileStockLot>[],
    );

    await cache.save(session, snapshot);
    final MobileSnapshot? loaded = await cache.load(session);

    expect(loaded?.profiles.single.id, 'profile-1');
    expect(loaded?.profiles.single.isArchived, isTrue);
  });

  test('authorized history is cached even when profile metadata is omitted', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    final session = sessionFor();
    final MobileSnapshot snapshot = MobileSnapshot(
      householdId: session.householdId,
      syncedAt: DateTime.utc(2026, 8, 14),
      profiles: const <MobileProfile>[],
      medications: const <MobileMedication>[],
      regimens: const <MobileRegimen>[],
      today: const <MobileScheduledDose>[],
      doseHistory: <MobileDoseRecord>[
        MobileDoseRecord(
          id: 'dose-1',
          regimenId: 'regimen-1',
          profileId: 'profile-1',
          occurrenceId: 'occurrence-1',
          action: 'taken',
          occurredAt: DateTime.utc(2026, 8, 13, 8),
          recordedAt: DateTime.utc(2026, 8, 13, 8, 1),
        ),
      ],
      stockLots: const <MobileStockLot>[],
    );

    await cache.save(session, snapshot);
    final MobileSnapshot? loaded = await cache.load(session);

    expect(loaded?.profiles, isEmpty);
    expect(loaded?.doseHistory.single.id, 'dose-1');
  });

  testWidgets(
      'refresh request fetches fresh data without rebuilding authorization',
      (WidgetTester tester) async {
    mockNativeReminderChannels(tester);
    final session = sessionFor();
    final FakeSecureStore store = FakeSecureStore();
    final _LiveDataApi api = _LiveDataApi();

    Widget buildHome(int refreshRequest) => MaterialApp(
          home: ServerDrivenHome(
            session: session,
            authorizationGeneration: 8,
            authorizationIsCurrent: (_) => true,
            secureStore: store,
            dataApiFactory: (_) => api,
            authorizationOffline: false,
            refreshRequest: refreshRequest,
            onAuthorizationRejected: () async {},
          ),
        );

    await tester.pumpWidget(buildHome(0));
    await tester.pumpAndSettle();
    expect(api.profileCalls, 1);

    await tester.pumpWidget(buildHome(1));
    await tester.pumpAndSettle();
    expect(api.profileCalls, 2);
  });
}
