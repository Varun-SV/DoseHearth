import '../auth/auth_models.dart';
import '../platform/secure_local_store.dart';
import 'mobile_models.dart';

class MobileSnapshotCache {
  MobileSnapshotCache(this._store);

  static const String _prefix = 'cache.profile:';
  static const String _suffix = ':mobile-snapshot.v1';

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
      final String? encoded = await _store.get(key);
      if (encoded == null || encoded.isEmpty) continue;
      try {
        final MobileSnapshot snapshot = MobileSnapshot.decode(encoded);
        if (snapshot.householdId == session.householdId) snapshots.add(snapshot);
      } on Object {
        await _store.delete(key);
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

    final Set<String> liveIds = snapshot.profiles.map((MobileProfile item) => item.id).toSet();
    for (final MobileProfile profile in snapshot.profiles) {
      if (!valid()) return;
      final String key = '$_prefix${profile.id}$_suffix';
      await _store.put(key, snapshot.forProfile(profile.id).encode());
      // Scope changes dispose the old data controller synchronously. If that
      // happened while secure storage was writing, remove the just-written
      // snapshot so a revoked profile cannot be repopulated after auth pruning.
      if (!valid()) {
        await _store.delete(key);
        return;
      }
    }
    if (!valid()) return;

    // Household-wide cache may contain profiles archived or removed since the
    // previous successful sync. Drop only this snapshot resource; other future
    // profile-scoped caches remain owned by their subsystems.
    if (session.profileScope.householdWide) {
      for (final String key in await _store.keys(prefix: _prefix)) {
        if (!key.endsWith(_suffix)) continue;
        final String remainder = key.substring(_prefix.length);
        final String profileId = remainder.split(':').first;
        if (profileId.isNotEmpty && !liveIds.contains(profileId)) {
          await _store.delete(key);
        }
      }
    } else {
      // A successful scoped sync is authoritative too. If a formerly visible
      // profile is archived or otherwise omitted while its id remains in the
      // account scope, do not preserve an older mobile snapshot indefinitely.
      for (final String profileId in session.profileScope.profileIds) {
        if (!liveIds.contains(profileId)) {
          await _store.delete('$_prefix$profileId$_suffix');
        }
      }
    }
  }
}
