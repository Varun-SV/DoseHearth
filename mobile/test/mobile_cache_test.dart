import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/data/mobile_cache.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

MobileSnapshot snapshotFor(List<MobileProfile> profiles) => MobileSnapshot(
      householdId: 'household-1',
      syncedAt: DateTime.utc(2026, 8, 13),
      profiles: profiles,
      medications: const <MobileMedication>[],
      regimens: const <MobileRegimen>[],
      today: const <MobileScheduledDose>[],
      doseHistory: const <MobileDoseRecord>[],
      stockLots: const <MobileStockLot>[],
    );

void main() {
  test('single-profile session can safely migrate its legacy snapshot', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    await store.put(
      'cache.profile:profile-1:mobile-snapshot.v1',
      snapshotFor(
        const <MobileProfile>[
          MobileProfile(id: 'profile-1', displayName: 'One', profileType: 'adult'),
        ],
      ).encode(),
    );
    await store.put(
      'cache.profile:profile-2:mobile-snapshot.v1',
      snapshotFor(
        const <MobileProfile>[
          MobileProfile(id: 'profile-2', displayName: 'Two', profileType: 'adult'),
        ],
      ).encode(),
    );

    final MobileSnapshot? loaded = await cache.load(sessionFor());

    expect(loaded?.profiles.map((MobileProfile p) => p.id), <String>['profile-1']);
  });

  test('household scope ignores legacy multi-profile snapshots', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    await store.put(
      'cache.profile:profile-1:mobile-snapshot.v1',
      snapshotFor(
        const <MobileProfile>[
          MobileProfile(id: 'profile-1', displayName: 'One', profileType: 'adult'),
        ],
      ).encode(),
    );
    await store.put(
      'cache.profile:profile-2:mobile-snapshot.v1',
      snapshotFor(
        const <MobileProfile>[
          MobileProfile(id: 'profile-2', displayName: 'Two', profileType: 'adult'),
        ],
      ).encode(),
    );

    final MobileSnapshot? loaded = await cache.load(
      sessionFor(
        role: 'manager',
        mode: ProfileScopeMode.household,
        profileIds: const <String>[],
      ),
    );

    expect(loaded, isNull);
  });

  test('delegated multi-profile scope ignores legacy partial generations', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    await store.put(
      'cache.profile:profile-1:mobile-snapshot.v1',
      snapshotFor(
        const <MobileProfile>[
          MobileProfile(id: 'profile-1', displayName: 'One', profileType: 'adult'),
        ],
      ).encode(),
    );
    await store.put(
      'cache.profile:profile-2:mobile-snapshot.v1',
      snapshotFor(
        const <MobileProfile>[
          MobileProfile(id: 'profile-2', displayName: 'Two', profileType: 'adult'),
        ],
      ).encode(),
    );

    final MobileSnapshot? loaded = await cache.load(
      sessionFor(
        role: 'caregiver',
        mode: ProfileScopeMode.delegated,
        profileIds: const <String>['profile-1', 'profile-2'],
      ),
    );

    expect(loaded, isNull);
  });

  test('corrupt single-profile legacy snapshot is deleted instead of displayed', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    const String key = 'cache.profile:profile-1:mobile-snapshot.v1';
    await store.put(key, 'not-json');

    expect(await cache.load(sessionFor()), isNull);
    expect(store.values.containsKey(key), isFalse);
  });
}
