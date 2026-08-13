import '../auth/auth_models.dart';
import '../platform/secure_local_store.dart';
import 'mobile_models.dart';

class MobileSnapshotCache {
  MobileSnapshotCache(this._store);

  static const String _prefix = 'cache.profile:';
  static const String _suffix = ':mobile-snapshot.v1';
  static const String _householdProfileId = '__household__';

  final SecureKeyValueStore _store;

  Future<MobileSnapshot?> load(AuthSession session) async {
    final List<String> keys;
    if (session.profileScope.householdWide) {
      keys = await _store.keys(prefix: _prefix);
    } else {
      keys = session.profileScope.profileIds
          .map((String id) => '$_prefix$id$_suffix')
          .toList(growable: false);
    }

    final List<MobileSnapshot> snapshots = <MobileSnapshot>[];
    for (final String key in keys) {
      if (!key.endsWith(_suffix)) continue;
      try {
        // Secure storage may fail before it returns ciphertext/plaintext (for
        // example an Android AES-GCM authentication failure). Treat a broken
        // cache row like malformed JSON: discard that row and keep loading so
        // the controller can fall through to a live server refresh.
        final String? encoded = await _store.get(key);
        if (encoded == null || encoded.isEmpty) continue;
        final MobileSnapshot snapshot = MobileSnapshot.decode(encoded);
        if (snapshot.householdId == session.householdId) snapshots.add(snapshot);
      } on Object {
        try {
          await _store.delete(key);
        } on Object {
          // Cache cleanup is best effort. A live refresh can still proceed.
        }
      }
    }
    if (snapshots.isEmpty) return null;
    return MobileSnapshot.merge(snapshots);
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
      const String householdKey = '$_prefix$_householdProfileId$_suffix';
      await _store.put(householdKey, snapshot.encode());
      if (!valid()) {
        await _store.delete(householdKey);
        return;
      }

      // Keep one authoritative whole-household snapshot. This preserves
      // catalogue medications and stock lots that are not yet attached to a
      // regimen, including a household that currently has no active profiles.
      for (final String key in await _store.keys(prefix: _prefix)) {
        if (!valid()) return;
        if (!key.endsWith(_suffix) || key == householdKey) continue;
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
