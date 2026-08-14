import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/data/mobile_cache.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _ThrowingReadStore extends FakeSecureStore {
  String? failingKey;

  @override
  Future<String?> get(String key) async {
    if (key == failingKey) throw StateError('encrypted cache row is unreadable');
    final String? value = await super.get(key);
    return value;
  }
}

class _CleanupFailingStore extends FakeSecureStore {
  bool failEnumeration = false;

  @override
  Future<List<String>> keys({String prefix = ''}) async {
    if (failEnumeration) throw StateError('cache cleanup interrupted');
    return super.keys(prefix: prefix);
  }
}

MobileSnapshot _snapshot({
  required DateTime syncedAt,
  required List<String> profileIds,
  required String wording,
  required List<MobileStockLot> stockLots,
}) =>
    MobileSnapshot(
      householdId: 'household-1',
      syncedAt: syncedAt,
      profiles: <MobileProfile>[
        for (final String profileId in profileIds)
          MobileProfile(id: profileId, displayName: profileId, profileType: 'adult'),
      ],
      medications: <MobileMedication>[
        MobileMedication(
          id: 'medication-1',
          exactWording: wording,
          canonicalUnit: 'tablet',
        ),
      ],
      regimens: <MobileRegimen>[
        for (final String profileId in profileIds)
          MobileRegimen(
            id: 'regimen-$profileId',
            profileId: profileId,
            medicationId: 'medication-1',
            medicationWording: wording,
            status: 'active',
            scheduleRule: const <String, Object?>{
              'kind': 'fixed',
              'local_times': <String>['08:00'],
            },
            doseQuantity: 1,
            doseUnit: 'tablet',
            homeTimezone: 'Asia/Kolkata',
            timezoneBehavior: 'home',
            startAt: syncedAt,
          ),
      ],
      today: const <MobileScheduledDose>[],
      doseHistory: const <MobileDoseRecord>[],
      stockLots: stockLots,
    );

void main() {
  test('unreadable encrypted single-profile legacy row is discarded', () async {
    final _ThrowingReadStore store = _ThrowingReadStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    const String key = 'cache.profile:profile-1:mobile-snapshot.v1';
    store.values[key] = 'encrypted-row';
    store.failingKey = key;

    expect(await cache.load(sessionFor()), isNull);
    expect(store.values.containsKey(key), isFalse);
  });

  test('authoritative household snapshot suppresses stale profile rows', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    final MobileSnapshot authoritative = _snapshot(
      syncedAt: DateTime.utc(2026, 8, 13, 19),
      profileIds: const <String>['profile-1'],
      wording: 'authoritative copy',
      stockLots: const <MobileStockLot>[],
    );
    final MobileSnapshot stale = _snapshot(
      syncedAt: DateTime.utc(2026, 8, 13, 18),
      profileIds: const <String>['profile-2'],
      wording: 'stale copy',
      stockLots: const <MobileStockLot>[
        MobileStockLot(
          id: 'deleted-lot',
          medicationId: 'medication-1',
          quantity: 4,
          canonicalUnit: 'tablet',
        ),
      ],
    );
    await store.put(
      'cache.profile:__household__:mobile-snapshot.v1',
      authoritative.encode(),
    );
    await store.put(
      'cache.profile:profile-2:mobile-snapshot.v1',
      stale.encode(),
    );

    final MobileSnapshot? loaded = await cache.load(
      sessionFor(
        role: 'manager',
        mode: ProfileScopeMode.household,
        profileIds: const <String>[],
      ),
    );

    expect(loaded?.profiles.map((MobileProfile item) => item.id), <String>['profile-1']);
    expect(loaded?.stockLots, isEmpty);
  });

  test('unreadable authoritative household row blocks stale fallback', () async {
    final _ThrowingReadStore store = _ThrowingReadStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    const String householdKey = 'cache.profile:__household__:mobile-snapshot.v1';
    const String staleKey = 'cache.profile:profile-2:mobile-snapshot.v1';
    store.values[householdKey] = 'encrypted-household-row';
    store.failingKey = householdKey;
    store.values[staleKey] = _snapshot(
      syncedAt: DateTime.utc(2026, 8, 13, 18),
      profileIds: const <String>['profile-2'],
      wording: 'stale copy',
      stockLots: const <MobileStockLot>[],
    ).encode();

    final MobileSnapshot? loaded = await cache.load(
      sessionFor(
        role: 'manager',
        mode: ProfileScopeMode.household,
        profileIds: const <String>[],
      ),
    );

    expect(loaded, isNull);
    expect(store.values.containsKey(householdKey), isTrue);
    expect(store.values.containsKey(staleKey), isTrue);
  });

  test('scoped authoritative snapshot ignores stale rows after interrupted cleanup', () async {
    final _CleanupFailingStore store = _CleanupFailingStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    final AuthSession session = sessionFor(
      role: 'caregiver',
      mode: ProfileScopeMode.delegated,
      profileIds: const <String>['profile-1', 'profile-2'],
    );
    const String staleKey = 'cache.profile:profile-2:mobile-snapshot.v1';
    store.values[staleKey] = _snapshot(
      syncedAt: DateTime.utc(2026, 8, 13, 18),
      profileIds: const <String>['profile-2'],
      wording: 'stale copy',
      stockLots: const <MobileStockLot>[
        MobileStockLot(
          id: 'deleted-lot',
          medicationId: 'medication-1',
          quantity: 4,
          canonicalUnit: 'tablet',
        ),
      ],
    ).encode();

    final MobileSnapshot authoritative = _snapshot(
      syncedAt: DateTime.utc(2026, 8, 13, 19),
      profileIds: const <String>['profile-1', 'profile-2'],
      wording: 'current copy',
      stockLots: const <MobileStockLot>[],
    );
    store.failEnumeration = true;
    await cache.save(session, authoritative);
    store.failEnumeration = false;

    expect(store.values.containsKey(staleKey), isTrue);
    final MobileSnapshot? loaded = await cache.load(session);
    expect(loaded?.profiles.length, 2);
    expect(loaded?.stockLots, isEmpty);
  });

  test('scoped envelope is rejected when authorization profile set differs', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    final AuthSession original = sessionFor(
      role: 'caregiver',
      mode: ProfileScopeMode.delegated,
      profileIds: const <String>['profile-1', 'profile-2'],
    );
    await cache.save(
      original,
      _snapshot(
        syncedAt: DateTime.utc(2026, 8, 13, 19),
        profileIds: const <String>['profile-1', 'profile-2'],
        wording: 'scoped copy',
        stockLots: const <MobileStockLot>[],
      ),
    );

    final AuthSession narrowed = sessionFor(
      role: 'caregiver',
      mode: ProfileScopeMode.delegated,
      profileIds: const <String>['profile-1'],
    );
    expect(await cache.load(narrowed), isNull);
  });
}
