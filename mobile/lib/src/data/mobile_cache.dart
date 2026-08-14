import '../auth/auth_models.dart';
import '../platform/secure_local_store.dart';
import 'mobile_models.dart';

class _SnapshotRead {
  const _SnapshotRead.absent()
      : present = false,
        snapshot = null;

  const _SnapshotRead.invalid()
      : present = true,
        snapshot = null;

  const _SnapshotRead.valid(this.snapshot) : present = true;

  final bool present;
  final MobileSnapshot? snapshot;
}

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
      final _SnapshotRead household = await _readKey(
        _householdKey,
        session,
        deleteInvalid: false,
      );
      if (household.snapshot != null) return household.snapshot;
      if (household.present) {
        // A present but unreadable/invalid authoritative row is a fail-closed
        // barrier. Do not delete it and then resurrect stale legacy rows on a
        // later offline launch; the next live sync will overwrite it.
        return null;
      }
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
      final _SnapshotRead read = await _readKey(key, session);
      if (read.snapshot != null) snapshots.add(read.snapshot!);
    }
    if (snapshots.isEmpty) return null;
    return MobileSnapshot.merge(snapshots);
  }

  Future<_SnapshotRead> _readKey(
    String key,
    AuthSession session, {
    bool deleteInvalid = true,
  }) async {
    final String? encoded;
    try {
      encoded = await _store.get(key);
    } on Object {
      if (deleteInvalid) await _deleteBestEffort(key);
      return const _SnapshotRead.invalid();
    }

    if (encoded == null) return const _SnapshotRead.absent();
    if (encoded.isEmpty) {
      if (deleteInvalid) await _deleteBestEffort(key);
      return const _SnapshotRead.invalid();
    }

    try {
      final MobileSnapshot snapshot = MobileSnapshot.decode(encoded);
      if (snapshot.householdId == session.householdId) {
        return _SnapshotRead.valid(snapshot);
      }
    } on Object {
      // Malformed/decryption-invalid cache material is handled below.
    }

    if (deleteInvalid) await _deleteBestEffort(key);
    return const _SnapshotRead.invalid();
  }

  Future<void> _deleteBestEffort(String key) async {
    try {
      await _store.delete(key);
    } on Object {
      // Cache cleanup is best effort. Invalid data is never returned.
    }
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
