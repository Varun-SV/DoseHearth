import '../platform/secure_local_store.dart';
import 'auth_models.dart';

abstract interface class AuthSessionPersistence {
  Future<String?> loadServerUrl();

  Future<void> saveServerUrl(String serverUrl);

  Future<AuthSession?> loadSession();

  Future<void> saveSession(AuthSession session);

  Future<void> clearSession();
}

class SecureAuthSessionPersistence implements AuthSessionPersistence {
  SecureAuthSessionPersistence(this._store);

  static const String _serverUrlKey = 'auth.server_url.v1';
  static const String _sessionKey = 'auth.session.v1';
  static const String _clearedSessionMarker = 'dosehearth.session.invalidated.v1';

  final SecureKeyValueStore _store;

  @override
  Future<String?> loadServerUrl() => _store.get(_serverUrlKey);

  @override
  Future<void> saveServerUrl(String serverUrl) => _store.put(_serverUrlKey, serverUrl);

  @override
  Future<AuthSession?> loadSession() async {
    final String? encoded = await _store.get(_sessionKey);
    if (encoded == null || encoded.isEmpty || encoded == _clearedSessionMarker) {
      return null;
    }
    try {
      return AuthSession.decode(encoded);
    } on Object {
      // Corrupt or old session material is treated as unauthenticated rather
      // than risking a partially decoded security context.
      await _store.delete(_sessionKey);
      return null;
    }
  }

  @override
  Future<void> saveSession(AuthSession session) => _store.put(_sessionKey, session.encode());

  @override
  Future<void> clearSession() async {
    Object? overwriteError;
    try {
      // Overwrite the bearer before deleting the key. The Android secure-store
      // bridge rejects blank strings, so the tombstone must be a non-empty
      // value that loadSession recognizes as explicitly unauthenticated.
      await _store.put(_sessionKey, _clearedSessionMarker);
    } on Object catch (error) {
      overwriteError = error;
    }

    try {
      await _store.delete(_sessionKey);
      return;
    } on Object catch (deleteError) {
      if (overwriteError != null) {
        // Neither invalidation path succeeded, so callers must treat secure
        // session cleanup as failed and remain signed out in memory.
        throw deleteError;
      }
      // The non-empty invalid-session marker is already durable, so the bearer
      // cannot be restored even though physical key deletion failed.
    }
  }
}

abstract interface class ProfileCachePruner {
  Future<void> clearAll();

  Future<void> retainProfiles(
    Set<String> profileIds, {
    required bool householdWide,
    bool preserveAuthorizedCommands = false,
  });
}

class SecureProfileCachePruner implements ProfileCachePruner {
  SecureProfileCachePruner(this._store);

  /// Future profile-scoped caches must use
  /// `cache.profile:<profile-id>:<resource-key>` so authorization refresh can
  /// delete a revoked profile without understanding each resource format.
  static const String profilePrefix = 'cache.profile:';

  /// Dose actions are sensitive user-scoped data too. The encrypted offline
  /// outbox predates profile-scoped cache namespaces, so account switches and
  /// logout must explicitly purge it to prevent one account's pending action
  /// from being replayed after another account signs in on the same device.
  static const String outboxPrefix = 'outbox/';
  static const String reminderOutboxPrefix = 'reminder-outbox/';
  static const String reminderSchedulePrefix = 'reminder/';
  static const String nativeReminderActionPrefix = 'native-reminder-action/';
  static const String deliveredReminderMarkerPrefix = 'delivered-reminder/';

  final SecureKeyValueStore _store;

  @override
  Future<void> clearAll() async {
    for (final String prefix in <String>[
      profilePrefix,
      outboxPrefix,
      reminderOutboxPrefix,
      reminderSchedulePrefix,
      nativeReminderActionPrefix,
      deliveredReminderMarkerPrefix,
    ]) {
      final List<String> keys = await _store.keys(prefix: prefix);
      for (final String key in keys) {
        await _store.delete(key);
      }
    }
  }

  @override
  Future<void> retainProfiles(
    Set<String> profileIds, {
    required bool householdWide,
    bool preserveAuthorizedCommands = false,
  }) async {
    // Pending commands are safe to retain only when the server has verified
    // that every previously authorized profile remains in scope. Any role
    // change or access reduction leaves this false and deletes all
    // non-profile-keyed records fail-closed.
    if (!preserveAuthorizedCommands) {
      for (final String prefix in <String>[
        outboxPrefix,
        reminderOutboxPrefix,
        reminderSchedulePrefix,
        nativeReminderActionPrefix,
        deliveredReminderMarkerPrefix,
      ]) {
        final List<String> keys = await _store.keys(prefix: prefix);
        for (final String key in keys) {
          await _store.delete(key);
        }
      }
    }

    if (householdWide) {
      return;
    }
    final List<String> keys = await _store.keys(prefix: profilePrefix);
    for (final String key in keys) {
      final String remainder = key.substring(profilePrefix.length);
      final String profileId = remainder.split(':').first;
      if (profileId.isEmpty || !profileIds.contains(profileId)) {
        await _store.delete(key);
      }
    }
  }
}
