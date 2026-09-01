import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_cache.dart';
import 'package:dosehearth_mobile/src/data/mobile_data_controller.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _EmptyDataApi implements DoseHearthDataApi {
  @override
  Future<int> dataRevision(String accessToken) async => 1;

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

MobileSnapshot _cachedSnapshot(AuthSession session) => MobileSnapshot(
      householdId: session.householdId,
      syncedAt: DateTime.now().toUtc(),
      profiles: <MobileProfile>[
        const MobileProfile(id: 'profile-1', displayName: 'Amma', profileType: 'adult'),
      ],
      medications: const <MobileMedication>[],
      regimens: const <MobileRegimen>[],
      today: <MobileScheduledDose>[
        MobileScheduledDose(
          occurrenceId: '00000000-0000-4000-8000-000000000003',
          regimenId: '00000000-0000-4000-8000-000000000002',
          profileId: 'profile-1',
          profileName: 'Amma',
          medicationId: 'medication-1',
          medicationWording: 'Metformin',
          scheduledAt: DateTime.now().toUtc(),
          doseQuantity: 1,
          doseUnit: 'tablet',
          status: 'upcoming',
        ),
      ],
      doseHistory: const <MobileDoseRecord>[],
      stockLots: const <MobileStockLot>[],
    );

void main() {
  test(
      'an offline device past a delegated capability deadline fails closed instead of showing the stale cache',
      () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    final AuthSession session = sessionFor(
      role: 'caregiver',
      mode: ProfileScopeMode.delegated,
      profileIds: <String>['profile-1'],
      capabilities: <ProfileCapability>[
        ProfileCapability(
          profileId: 'profile-1',
          actions: const <String>['view_schedule'],
          recordCategories: const <String>['medications'],
          // The grant lapsed while the device was offline (or closed); the
          // bearer session itself is still well within its own expiresAt.
          expiresAt: DateTime.now().toUtc().subtract(const Duration(hours: 1)),
        ),
      ],
    );
    await cache.save(session, _cachedSnapshot(session));

    int rejectionCalls = 0;
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 1,
      cache: cache,
      apiFactory: (_) => _EmptyDataApi(),
      authorizationOffline: true,
      authorizationIsCurrent: (_) => true,
      onAuthorizationRejected: () async {
        rejectionCalls += 1;
      },
    );

    await controller.initialize();

    expect(rejectionCalls, 1);
    expect(controller.snapshot, isNull);
    expect(await cache.load(session), isNull);
    controller.dispose();
  });

  test(
      'a delegated capability that has not yet expired loads the cached snapshot normally',
      () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    final AuthSession session = sessionFor(
      role: 'caregiver',
      mode: ProfileScopeMode.delegated,
      profileIds: <String>['profile-1'],
      capabilities: <ProfileCapability>[
        ProfileCapability(
          profileId: 'profile-1',
          actions: const <String>['view_schedule'],
          recordCategories: const <String>['medications'],
          expiresAt: DateTime.now().toUtc().add(const Duration(hours: 1)),
        ),
      ],
    );
    await cache.save(session, _cachedSnapshot(session));

    int rejectionCalls = 0;
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 1,
      cache: cache,
      apiFactory: (_) => _EmptyDataApi(),
      authorizationOffline: true,
      authorizationIsCurrent: (_) => true,
      onAuthorizationRejected: () async {
        rejectionCalls += 1;
      },
    );

    await controller.initialize();

    expect(rejectionCalls, 0);
    expect(controller.snapshot?.today.single.occurrenceId,
        '00000000-0000-4000-8000-000000000003');
    controller.dispose();
  });
}
