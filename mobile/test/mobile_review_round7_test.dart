import 'package:dosehearth_mobile/src/auth/auth_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_cache.dart';
import 'package:dosehearth_mobile/src/data/mobile_data_controller.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:dosehearth_mobile/src/presentation/home_shell.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _TravelLocalApi implements DoseHearthDataApi {
  int todayCalls = 0;

  @override
  Future<int> dataRevision(String accessToken) async => 12;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async =>
      const <MobileProfile>[
        MobileProfile(id: 'profile-1', displayName: 'Traveller', profileType: 'adult'),
      ];

  @override
  Future<List<MobileMedication>> medications(String accessToken) async =>
      const <MobileMedication>[
        MobileMedication(
          id: 'med-1',
          exactWording: 'Travel medicine',
          canonicalUnit: 'tablet',
        ),
      ];

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async => <MobileRegimen>[
        MobileRegimen(
          id: 'regimen-travel',
          profileId: 'profile-1',
          medicationId: 'med-1',
          medicationWording: 'Travel medicine',
          status: 'active',
          scheduleRule: const <String, Object?>{
            'kind': 'fixed',
            'local_times': <String>['08:00'],
            'weekdays': <int>[0, 1, 2, 3, 4, 5, 6],
          },
          doseQuantity: 1,
          doseUnit: 'tablet',
          homeTimezone: 'Asia/Kolkata',
          timezoneBehavior: 'travel_local',
          // The server states this explicitly per regimen. The client must
          // not re-derive it from "this regimen has no occurrence in the
          // horizon", which is equally true of a PRN-only or not-yet-due
          // rule that needs no travel context at all.
          travelContextUnresolved: true,
          startAt: DateTime.utc(2026, 8, 1),
        ),
        MobileRegimen(
          id: 'regimen-home',
          profileId: 'profile-1',
          medicationId: 'med-1',
          medicationWording: 'Travel medicine',
          status: 'active',
          scheduleRule: const <String, Object?>{
            'kind': 'fixed',
            'local_times': <String>['20:00'],
            'weekdays': <int>[0, 1, 2, 3, 4, 5, 6],
          },
          doseQuantity: 1,
          doseUnit: 'tablet',
          homeTimezone: 'Asia/Kolkata',
          timezoneBehavior: 'home',
          startAt: DateTime.utc(2026, 8, 1),
        ),
      ];

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async {
    todayCalls += 1;
    return <MobileScheduledDose>[
      MobileScheduledDose(
        occurrenceId: 'occurrence-home',
        regimenId: 'regimen-home',
        profileId: 'profile-1',
        profileName: 'Traveller',
        medicationId: 'med-1',
        medicationWording: 'Travel medicine',
        // Keep the returned occurrence visible as "Today" regardless of
        // when the suite runs; nominalLocal remains the fixed display value.
        scheduledAt: DateTime.now().toUtc(),
        nominalLocal: '2026-08-14T20:00:00',
        doseQuantity: 1,
        doseUnit: 'tablet',
        status: 'upcoming',
        timezone: 'Asia/Kolkata',
      ),
    ];
  }

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async =>
      const <MobileDoseRecord>[];

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async =>
      const <MobileStockLot>[
        MobileStockLot(
          id: 'lot-1',
          medicationId: 'med-1',
          quantity: 8,
          canonicalUnit: 'tablet',
        ),
      ];
}

class _FailingCacheStore extends FakeSecureStore {
  @override
  Future<void> put(String key, String value) async {
    if (key.startsWith('cache.profile:')) {
      throw StateError('encrypted cache write failed');
    }
    await super.put(key, value);
  }
}

class _ProvenanceApi implements DoseHearthDataApi {
  bool failNetwork = false;

  @override
  Future<int> dataRevision(String accessToken) async {
    if (failNetwork) {
      throw const AuthApiNetworkException('network unavailable');
    }
    return 3;
  }

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async =>
      const <MobileProfile>[
        MobileProfile(id: 'profile-1', displayName: 'Member', profileType: 'adult'),
      ];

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

Widget _travelHome({required _TravelLocalApi api, required FakeSecureStore store}) {
  final session = sessionFor();
  return MaterialApp(
    home: ServerDrivenHome(
      session: session,
      authorizationGeneration: 1,
      authorizationIsCurrent: (_) => true,
      secureStore: store,
      dataApiFactory: (_) => api,
      authorizationOffline: false,
      onAuthorizationRejected: () async {},
    ),
  );
}

/// A travel_local regimen that is PRN-only, with a travel context the server
/// has already verified (travel_context_unresolved: false). It produces no
/// occurrence in the horizon -- as any PRN rule does -- so the old
/// "no occurrence means unresolved" inference flagged it and told the person
/// to add a travel timezone they had already confirmed.
class _VerifiedPrnTravelApi implements DoseHearthDataApi {
  @override
  Future<int> dataRevision(String accessToken) async => 13;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async =>
      const <MobileProfile>[
        MobileProfile(id: 'profile-1', displayName: 'Traveller', profileType: 'adult'),
      ];

  @override
  Future<List<MobileMedication>> medications(String accessToken) async =>
      const <MobileMedication>[
        MobileMedication(
          id: 'med-1',
          exactWording: 'As-needed medicine',
          canonicalUnit: 'tablet',
        ),
      ];

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async => <MobileRegimen>[
        MobileRegimen(
          id: 'regimen-prn-travel',
          profileId: 'profile-1',
          medicationId: 'med-1',
          medicationWording: 'As-needed medicine',
          status: 'active',
          scheduleRule: const <String, Object?>{'kind': 'prn'},
          doseQuantity: 1,
          doseUnit: 'tablet',
          homeTimezone: 'Asia/Kolkata',
          timezoneBehavior: 'travel_local',
          travelContextUnresolved: false,
          startAt: DateTime.utc(2026, 8, 1),
        ),
      ];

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

void main() {
  test(
      'travel-local regimen keeps unaffected Today data and persists unavailable-travel state',
      () async {
    final _TravelLocalApi api = _TravelLocalApi();
    final FakeSecureStore store = FakeSecureStore();
    final session = sessionFor();
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 1,
      cache: MobileSnapshotCache(store),
      apiFactory: (_) => api,
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
    );

    await controller.refresh();

    expect(api.todayCalls, 1);
    expect(controller.snapshot?.profiles.single.displayName, 'Traveller');
    expect(controller.snapshot?.medications.single.exactWording, 'Travel medicine');
    expect(controller.snapshot?.stockLots.single.quantity, 8);
    expect(controller.snapshot?.today.single.regimenId, 'regimen-home');
    expect(
      controller.snapshot?.todayUnavailableReason,
      contains('require a verified travel timezone'),
    );
    expect(controller.message, isNull);
    expect(controller.snapshotPersisted, isTrue);

    final MobileSnapshot? cached = await MobileSnapshotCache(store).load(session);
    expect(cached?.today.single.regimenId, 'regimen-home');
    expect(
      cached?.todayUnavailableReason,
      contains('require a verified travel timezone'),
    );
  });

  testWidgets(
      'travel-local Today renders unaffected doses plus the unavailable-travel reason',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1080, 3000);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final _TravelLocalApi api = _TravelLocalApi();
    await tester.pumpWidget(_travelHome(api: api, store: FakeSecureStore()));
    await tester.pumpAndSettle();

    expect(api.todayCalls, 1);
    expect(find.textContaining('require a verified travel timezone'), findsOneWidget);
    expect(find.textContaining('2026-08-14 20:00 Asia/Kolkata'), findsOneWidget);
    expect(find.text('Traveller'), findsWidgets);
    expect(find.textContaining('8 tablet'), findsOneWidget);
  });

  test('network failure does not relabel an unpersisted live snapshot as cached', () async {
    final _ProvenanceApi api = _ProvenanceApi();
    final MobileDataController controller = MobileDataController(
      session: sessionFor(),
      authorizationGeneration: 1,
      cache: MobileSnapshotCache(_FailingCacheStore()),
      apiFactory: (_) => api,
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
    );

    await controller.refresh();

    expect(controller.snapshot, isNotNull);
    expect(controller.usingCachedData, isFalse);
    expect(controller.snapshotPersisted, isFalse);
    expect(controller.message, contains('offline cache could not be updated'));

    api.failNetwork = true;
    await controller.refresh();

    expect(controller.snapshot, isNotNull);
    expect(controller.usingCachedData, isFalse);
    expect(controller.snapshotPersisted, isFalse);
    expect(controller.message, contains('last live server data loaded in this session'));
    expect(controller.message, contains('was not saved to the encrypted offline cache'));
    expect(controller.message, isNot(contains('last successful encrypted sync')));
  });

  test(
      'a PRN-only travel-local regimen with a verified context is not reported '
      'as needing a travel timezone', () async {
    final FakeSecureStore store = FakeSecureStore();
    final session = sessionFor();
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 1,
      cache: MobileSnapshotCache(store),
      apiFactory: (_) => _VerifiedPrnTravelApi(),
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
    );

    await controller.refresh();

    // Today is legitimately empty: a PRN rule has no scheduled occurrence.
    // That must not be read as a missing travel context.
    expect(controller.snapshot?.today, isEmpty);
    expect(controller.snapshot?.todayUnavailableReason, isNull);
  });
}
