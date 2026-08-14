import 'dart:convert';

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

class _ScopedSnapshotEnvelope {
  const _ScopedSnapshotEnvelope({
    required this.profileIds,
    required this.snapshot,
  });

  factory _ScopedSnapshotEnvelope.decode(String value) {
    final Object? decoded = jsonDecode(value);
    if (decoded is! Map<Object?, Object?>) {
      throw const FormatException('Invalid scoped mobile snapshot.');
    }
    final Object? rawProfileIds = decoded['profile_ids'];
    final Object? rawSnapshot = decoded['snapshot'];
    if (rawProfileIds is! List<Object?> || rawSnapshot is! Map<Object?, Object?>) {
      throw const FormatException('Invalid scoped mobile snapshot.');
    }
    return _ScopedSnapshotEnvelope(
      profileIds: List<String>.unmodifiable(
        rawProfileIds.map((Object? item) => item.toString()),
      ),
      snapshot: MobileSnapshot.fromJson(Map<String, Object?>.from(rawSnapshot)),
    );
  }

  final List<String> profileIds;
  final MobileSnapshot snapshot;

  bool matchesScope(Set<String> expected) {
    final Set<String> stored = profileIds.toSet();
    return stored.length == profileIds.length &&
        stored.length == expected.length &&
        stored.containsAll(expected);
  }

  String encode() => jsonEncode(<String, Object?>{
        'profile_ids': profileIds,
        'snapshot': snapshot.toJson(),
      });
}

class _ScopedSnapshotRead {
  const _ScopedSnapshotRead.absent()
      : present = false,
        envelope = null;

  const _ScopedSnapshotRead.invalid()
      : present = true,
        envelope = null;

  const _ScopedSnapshotRead.valid(this.envelope) : present = true;

  final bool present;
  final _ScopedSnapshotEnvelope? envelope;
}

class MobileSnapshotCache {
  MobileSnapshotCache(this._store);

  static const String _prefix = 'cache.profile:';
  static const String _legacySuffix = ':mobile-snapshot.v1';
  static const String _householdProfileId = '__household__';
  static const String _householdKey = '$_prefix$_householdProfileId$_legacySuffix';
  static const String _scopedKey = '${_prefix}__scope__:mobile-snapshot.v2';

  final SecureKeyValueStore _store;

  Future<MobileSnapshot?> load(AuthSession session) async {
    if (session.profileScope.householdWide) {
      // A whole-household row is the only authoritative manager cache. Legacy
      // multi-profile rows are deliberately not merged: an interrupted old
      // generation can otherwise resurrect records deleted by a newer write.
      final _SnapshotRead household = await _readSnapshotKey(
        _householdKey,
        session,
        deleteInvalid: false,
      );
      return household.snapshot;
    }

    // Scoped sessions commit one encrypted envelope for the entire verified
    // authorization scope. The single key is the generation commit point, so
    // stale per-profile rows left by cleanup can never participate in a load.
    final _ScopedSnapshotRead scoped = await _readScopedKey(session);
    if (scoped.envelope != null) {
      final _ScopedSnapshotEnvelope envelope = scoped.envelope!;
      if (envelope.matchesScope(session.profileScope.profileIdSet)) {
        return envelope.snapshot;
      }
      return null;
    }
    if (scoped.present) {
      // A present but unreadable or mismatched authoritative envelope is a
      // fail-closed barrier until a live sync overwrites it.
      return null;
    }

    // Safe migration path for the old format: a single authorized profile has
    // exactly one row, so there is no partial multi-key generation to merge.
    if (session.profileScope.profileIds.length != 1) return null;
    final String profileId = session.profileScope.profileIds.single;
    final _SnapshotRead legacy = await _readSnapshotKey(
      '$_prefix$profileId$_legacySuffix',
      session,
    );
    return legacy.snapshot?.forProfile(profileId);
  }

  Future<_SnapshotRead> _readSnapshotKey(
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

  Future<_ScopedSnapshotRead> _readScopedKey(AuthSession session) async {
    final String? encoded;
    try {
      encoded = await _store.get(_scopedKey);
    } on Object {
      return const _ScopedSnapshotRead.invalid();
    }
    if (encoded == null) return const _ScopedSnapshotRead.absent();
    if (encoded.isEmpty) return const _ScopedSnapshotRead.invalid();

    try {
      final _ScopedSnapshotEnvelope envelope = _ScopedSnapshotEnvelope.decode(encoded);
      if (envelope.snapshot.householdId == session.householdId) {
        return _ScopedSnapshotRead.valid(envelope);
      }
    } on Object {
      // Keep an invalid authoritative row as a fail-closed barrier. A live
      // server sync can safely overwrite the whole envelope later.
    }
    return const _ScopedSnapshotRead.invalid();
  }

  Future<void> _deleteBestEffort(String key) async {
    try {
      await _store.delete(key);
    } on Object {
      // Cache cleanup is best effort. Invalid data is never returned.
    }
  }

  bool _isMobileSnapshotKey(String key) {
    return key == _scopedKey || key.endsWith(_legacySuffix);
  }

  Future<void> _cleanupSupersededKeys(String authoritativeKey) async {
    final List<String> keys;
    try {
      keys = await _store.keys(prefix: _prefix);
    } on Object {
      // The authoritative single-key write already committed. Leftovers are
      // ignored by load(), so enumeration cleanup is optional.
      return;
    }
    for (final String key in keys) {
      if (key == authoritativeKey || !_isMobileSnapshotKey(key)) continue;
      await _deleteBestEffort(key);
    }
  }

  Future<void> clear(AuthSession session) async {
    if (session.profileScope.householdWide) {
      for (final String key in await _store.keys(prefix: _prefix)) {
        if (_isMobileSnapshotKey(key)) await _store.delete(key);
      }
      return;
    }

    await _store.delete(_scopedKey);
    for (final String profileId in session.profileScope.profileIds) {
      await _store.delete('$_prefix$profileId$_legacySuffix');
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

      // One whole-household key is the commit point. Catalogue medications and
      // stock not attached to a regimen are retained, and stale scoped/legacy
      // rows are irrelevant even if best-effort cleanup is interrupted.
      await _cleanupSupersededKeys(_householdKey);
      return;
    }

    final List<String> profileIds = session.profileScope.profileIdSet.toList()..sort();
    final MobileSnapshot scoped = snapshot.forProfiles(profileIds.toSet());
    final _ScopedSnapshotEnvelope envelope = _ScopedSnapshotEnvelope(
      profileIds: List<String>.unmodifiable(profileIds),
      snapshot: scoped,
    );
    await _store.put(_scopedKey, envelope.encode());
    if (!valid()) {
      await _store.delete(_scopedKey);
      return;
    }

    // The authoritative envelope committed atomically as one secure-store row.
    // Cleanup may fail or the process may stop here without affecting loads.
    await _cleanupSupersededKeys(_scopedKey);
  }
}
