import '../auth/auth_models.dart';
import '../platform/secure_local_store.dart';
import 'mobile_models.dart';

class MobileSnapshotCache {
  MobileSnapshotCache(this._store);

  static const String _prefix = 'cache.profile:';
  static const String _suffix = ':mobile-snapshot.v1';
  static const String _householdProfileId = '__household__';
  static const String _householdKey = '$_prefix$_householdProfileId$_suffix';

  final SecureKeyValueStore _store;

  Future<MobileSnapshot?> load(AuthSession session) async {
    if (session.profileScope.householdWide) {
      // Once a whole-household snapshot exists it is authoritative. Per-profile
      // rows may be leftovers from an interrupted cleanup and must never be
      // merged back into a newer household view.
      final MobileSnapshot? household = await _loadKey(_householdKey, session);
      if (household != null) return household;
    }

    final List<String> keys;
    if (session.profileScope.householdWide) {
      try {
        keys = (await _store.keys(prefix: _prefix))
            .where((String key) => key != _householdKey)
            .toList(growable: false);
      } on Object {
        // Cache enumeration is optional for an online refresh. If secure
        // storage cannot enumerate legacy rows, do not block fresh server data.
        return null;
      }
    } else {
      keys = session.profileScope.profileIds
          .map((String id) => '$_prefix$id$_suffix')
          .toList(growable: false);
    }

    final List<MobileSnapshot> snapshots = <MobileSnapshot>[];
    for (final String key in keys) {
      if (!key.endsWith(_suffix)) continue;
      final MobileSnapshot? snapshot = await _loadKey(key, session);
      if (snapshot != null) snapshots.add(snapshot);
    }
    if (snapshots.isEmpty) return null;
    return MobileSnapshot.merge(snapshots);
  }

  Future<MobileSnapshot?> _loadKey(String key, AuthSession session) async {
    try {
      final String? encoded = await _store.get(key);
      if (encoded == null || encoded.isEmpty) return null;
      final MobileSnapshot snapshot = MobileSnapshot.decode(encoded);
      if (snapshot.householdId == session.householdId) return snapshot;
    } on Object {
      // Treat secure-store decryption failures and malformed JSON identically:
      // discard the unreadable cache row and continue toward a live refresh.
    }
    try {
      await _store.delete(key);
    } on Object {
      // Cache cleanup is best effort. The invalid row is never returned.
    }
    return null;
  }

  Future<void> clear(AuthSession session) async {
    if (session.profileScope.householdWide) {
      for (final String key in await _store.keys(prefix: _prefix)) {
        if (key.endsWith(_suffix)) await _store.delete(key);
      }
      return;
    }
    for (final String profileId in session.profileScope.profileIds) {
      await _store.delete('$_prefix$profileId$_suffix');
    }
  }

  Future<void> save(
    AuthSession session,
    MobileSnapshot snapshot, {
    bool Function()? stillValid,
  }) async {
    bool valid() => stillValid?.call() ?? true;
    if (!valid()) return;

    if (session.profileScope.householdWide) {
      await _store.put(_householdKey, snapshot.encode());
      if (!valid()) {
        await _store.delete(_householdKey);
        return;
      }

      // Keep one authoritative whole-household snapshot. This preserves
      // catalogue medications and stock lots that are not yet attached to a
      // regimen, including a household that currently has no active profiles.
      for (final String key in await _store.keys(prefix: _prefix)) {
        if (!valid()) return;
        if (!key.endsWith(_suffix) || key == _householdKey) continue;
        await _store.delete(key);
      }
      return;
    }

    final Set<String> liveIds = snapshot.profiles.map((MobileProfile item) => item.id).toSet();
    for (final MobileProfile profile in snapshot.profiles) {
      if (!valid()) return;
      final String key = '$_prefix${profile.id}$_suffix';
      await _store.put(key, snapshot.forProfile(profile.id).encode());
      if (!valid()) {
        await _store.delete(key);
        return;
      }
    }
    if (!valid()) return;

    for (final String profileId in session.profileScope.profileIds) {
      if (!liveIds.contains(profileId)) {
        await _store.delete('$_prefix$profileId$_suffix');
      }
    }
  }
}
