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

MobileSnapshot _snapshot({
  required DateTime syncedAt,
  required String profileId,
  required String wording,
  required double quantity,
}) =>
    MobileSnapshot(
      householdId: 'household-1',
      syncedAt: syncedAt,
      profiles: <MobileProfile>[
        MobileProfile(id: profileId, displayName: profileId, profileType: 'adult'),
      ],
      medications: <MobileMedication>[
        MobileMedication(
          id: 'medication-1',
          exactWording: wording,
          canonicalUnit: 'tablet',
        ),
      ],
      regimens: const <MobileRegimen>[],
      today: const <MobileScheduledDose>[],
      doseHistory: const <MobileDoseRecord>[],
      stockLots: <MobileStockLot>[
        MobileStockLot(
          id: 'lot-1',
          medicationId: 'medication-1',
          quantity: quantity,
          canonicalUnit: 'tablet',
        ),
      ],
    );

void main() {
  test('newest snapshot wins duplicate records regardless of input order', () {
    final MobileSnapshot newer = _snapshot(
      syncedAt: DateTime.utc(2026, 8, 13, 18),
      profileId: 'profile-1',
      wording: 'newer copy',
      quantity: 9,
    );
    final MobileSnapshot older = _snapshot(
      syncedAt: DateTime.utc(2026, 8, 13, 17),
      profileId: 'profile-2',
      wording: 'older copy',
      quantity: 3,
    );

    final MobileSnapshot merged = MobileSnapshot.merge(<MobileSnapshot>[newer, older]);

    expect(merged.syncedAt, newer.syncedAt);
    expect(merged.medications.single.exactWording, 'newer copy');
    expect(merged.stockLots.single.quantity, 9);
  });

  test('unreadable encrypted cache row is discarded without escaping load', () async {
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
      profileId: 'profile-1',
      wording: 'authoritative copy',
      quantity: 12,
    );
    final MobileSnapshot stale = _snapshot(
      syncedAt: DateTime.utc(2026, 8, 13, 18),
      profileId: 'profile-2',
      wording: 'stale copy',
      quantity: 4,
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
    expect(loaded?.medications.single.exactWording, 'authoritative copy');
    expect(loaded?.stockLots.single.quantity, 12);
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
      profileId: 'profile-2',
      wording: 'stale copy',
      quantity: 4,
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
}
