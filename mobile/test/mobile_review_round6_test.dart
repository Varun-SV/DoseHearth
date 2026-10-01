import 'dart:async';

import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_cache.dart';
import 'package:dosehearth_mobile/src/data/mobile_data_controller.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:dosehearth_mobile/src/data/models/model_parsing.dart';
import 'package:dosehearth_mobile/src/presentation/home_shell.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _RevisionChangingApi implements DoseHearthDataApi {
  int revisionCalls = 0;
  int profileCalls = 0;

  @override
  Future<int> dataRevision(String accessToken) async {
    revisionCalls += 1;
    return switch (revisionCalls) {
      1 => 10,
      2 => 11,
      _ => 11,
    };
  }

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async {
    profileCalls += 1;
    return <MobileProfile>[
      MobileProfile(
        id: 'profile-1',
        displayName: profileCalls == 1 ? 'Mixed pass' : 'Stable pass',
        profileType: 'adult',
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

class _LoadingApi implements DoseHearthDataApi {
  final Completer<int> firstRevision = Completer<int>();
  int revisionCalls = 0;

  @override
  Future<int> dataRevision(String accessToken) async {
    revisionCalls += 1;
    if (revisionCalls == 1) return firstRevision.future;
    return 1;
  }

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async =>
      const <MobileProfile>[];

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

class _PeriodicApi implements DoseHearthDataApi {
  int profileCalls = 0;

  @override
  Future<int> dataRevision(String accessToken) async => 4;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async {
    profileCalls += 1;
    return const <MobileProfile>[
      MobileProfile(id: 'profile-1', displayName: 'Member', profileType: 'adult'),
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

class _PresentationApi implements DoseHearthDataApi {
  @override
  Future<int> dataRevision(String accessToken) async => 7;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async =>
      const <MobileProfile>[
        MobileProfile(id: 'profile-1', displayName: 'Member', profileType: 'adult'),
      ];

  @override
  Future<List<MobileMedication>> medications(String accessToken) async =>
      const <MobileMedication>[
        MobileMedication(
          id: 'med-1',
          exactWording: 'Precision medicine',
          canonicalUnit: 'tablet',
        ),
      ];

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async => <MobileRegimen>[
        MobileRegimen(
          id: 'regimen-1',
          profileId: 'profile-1',
          medicationId: 'med-1',
          medicationWording: 'Precision medicine',
          status: 'active',
          scheduleRule: const <String, Object?>{
            'kind': 'fixed',
            'local_times': <String>['08:00', '20:00'],
            'weekdays': <int>[0, 2],
            'ambiguous_time_policy': 'later',
          },
          doseQuantity: 0.25,
          doseUnit: 'tablet',
          homeTimezone: 'Asia/Kolkata',
          timezoneBehavior: 'home',
          startAt: DateTime.utc(2026, 8, 1),
        ),
      ];

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async =>
      <MobileScheduledDose>[
        MobileScheduledDose(
          occurrenceId: 'occurrence-1',
          regimenId: 'regimen-1',
          profileId: 'profile-1',
          profileName: 'Member',
          medicationId: 'med-1',
          medicationWording: 'Precision medicine',
          // scheduledAt drives Today visibility; nominalLocal below is the
          // intentionally fixed value whose formatting this test verifies.
          scheduledAt: DateTime.now().toUtc(),
          nominalLocal: '2026-08-14T08:00:00',
          doseQuantity: 0.25,
          doseUnit: 'tablet',
          status: 'due',
          timezone: 'Asia/Kolkata',
        ),
      ];

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async =>
      const <MobileDoseRecord>[];

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async => <MobileStockLot>[
        MobileStockLot(
          id: 'lot-1',
          medicationId: 'med-1',
          quantity: 0.04,
          canonicalUnit: 'tablet',
          expiresOn: DateTime.utc(2027, 1, 31),
        ),
      ];
}

Widget _home({
  required DoseHearthDataApi api,
  required FakeSecureStore store,
  Duration autoRefreshInterval = const Duration(minutes: 1),
}) {
  final session = sessionFor();
  return MaterialApp(
    home: ServerDrivenHome(
      session: session,
      authorizationGeneration: 1,
      authorizationIsCurrent: (_) => true,
      secureStore: store,
      dataApiFactory: (_) => api,
      authorizationOffline: false,
      autoRefreshInterval: autoRefreshInterval,
      onAuthorizationRejected: () async {},
    ),
  );
}

void main() {
  test('numeric and calendar formatting preserve stored values', () {
    expect(formatNumber(0.25), '0.25');
    expect(formatNumber(0.04), '0.04');
    expect(formatNumber(1), '1');
    expect(formatUtcCalendarDate(DateTime.utc(2027, 1, 31)), '2027-01-31');
  });

  test('regimen summary includes schedule constraints', () async {
    final MobileRegimen fixed = (await _PresentationApi().regimens('')).single;
    expect(fixed.scheduleSummary, contains('Mon, Wed'));
    expect(fixed.scheduleSummary, contains('08:00, 20:00'));
    expect(fixed.scheduleSummary, contains('Asia/Kolkata'));
    expect(fixed.scheduleSummary, contains('DST overlap: later'));

    final MobileRegimen prn = MobileRegimen(
      id: 'prn',
      profileId: 'profile-1',
      medicationId: 'med-1',
      medicationWording: 'PRN medicine',
      status: 'active',
      scheduleRule: const <String, Object?>{
        'kind': 'prn',
        'max_doses': 3,
        'rolling_window_hours': 24,
        'minimum_interval_hours': 6,
      },
      doseQuantity: 1,
      doseUnit: 'tablet',
      homeTimezone: 'Asia/Kolkata',
      timezoneBehavior: 'home',
      startAt: DateTime.utc(2026, 8, 1),
    );
    expect(prn.scheduleSummary, contains('max 3 doses per 24 hours'));
    expect(prn.scheduleSummary, contains('minimum interval 6 hours'));

    final MobileRegimen alternateDays = MobileRegimen(
      id: 'alternate-days',
      profileId: 'profile-1',
      medicationId: 'med-1',
      medicationWording: 'Alternate-day medicine',
      status: 'active',
      scheduleRule: const <String, Object?>{
        'kind': 'calendar',
        'local_times': <Object?>['08:00'],
        'recurrence': <String, Object?>{
          'kind': 'daily',
          'anchor_date': '2026-08-21',
          'interval': 2,
        },
      },
      schedule: const <String, Object?>{
        'version': 2,
        'rules': <Object?>[
          <String, Object?>{
            'kind': 'calendar',
            'local_times': <Object?>['08:00'],
            'recurrence': <String, Object?>{
              'kind': 'daily',
              'anchor_date': '2026-08-21',
              'interval': 2,
            },
          },
        ],
      },
      doseQuantity: 1,
      doseUnit: 'tablet',
      homeTimezone: 'Europe/London',
      timezoneBehavior: 'home',
      startAt: DateTime.utc(2026, 8, 21),
    );
    expect(alternateDays.scheduleSummary, contains('Every 2 calendar days'));
    expect(alternateDays.scheduleSummary, contains('08:00'));
  });

  test('controller retries when household revision changes during fan-out', () async {
    final _RevisionChangingApi api = _RevisionChangingApi();
    final MobileDataController controller = MobileDataController(
      session: sessionFor(),
      authorizationGeneration: 1,
      cache: MobileSnapshotCache(FakeSecureStore()),
      apiFactory: (_) => api,
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
    );

    await controller.refresh();

    expect(api.revisionCalls, 4);
    expect(api.profileCalls, 2);
    expect(controller.snapshot?.profiles.single.displayName, 'Stable pass');
  });

  testWidgets('uncached home shows loading instead of false empty records',
      (WidgetTester tester) async {
    final _LoadingApi api = _LoadingApi();
    await tester.pumpWidget(_home(api: api, store: FakeSecureStore()));
    await tester.pump();

    expect(find.byKey(const Key('server-data-loading')), findsOneWidget);
    expect(find.byKey(const Key('server-record-count')), findsNothing);
    expect(find.text('No scheduled doses were returned for today.'), findsNothing);

    api.firstRevision.complete(1);
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('server-data-loading')), findsNothing);
    expect(find.byKey(const Key('server-record-count')), findsOneWidget);
  });

  testWidgets('scheduled wall time, exact quantities, and expiry date are preserved',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1080, 5000);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(_home(api: _PresentationApi(), store: FakeSecureStore()));
    await tester.pumpAndSettle();

    expect(find.textContaining('2026-08-14 08:00 Asia/Kolkata'), findsOneWidget);
    expect(find.textContaining('0.25 tablet'), findsWidgets);
    expect(find.textContaining('0.04 tablet'), findsOneWidget);
    expect(find.textContaining('expires 2027-01-31'), findsOneWidget);
    expect(find.textContaining('Mon, Wed at 08:00, 20:00'), findsOneWidget);
  });

  testWidgets('signed-in home refreshes server data periodically',
      (WidgetTester tester) async {
    mockNativeReminderChannels(tester);
    final _PeriodicApi api = _PeriodicApi();
    await tester.pumpWidget(
      _home(
        api: api,
        store: FakeSecureStore(),
        autoRefreshInterval: const Duration(milliseconds: 20),
      ),
    );
    await tester.pump(const Duration(milliseconds: 5));
    await tester.pump();
    final int afterInitialSync = api.profileCalls;
    expect(afterInitialSync, greaterThanOrEqualTo(1));

    await tester.pump(const Duration(milliseconds: 25));
    await tester.pump();
    expect(api.profileCalls, greaterThan(afterInitialSync));
  });
}
