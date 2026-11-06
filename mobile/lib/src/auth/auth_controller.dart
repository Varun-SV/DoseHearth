import 'dart:async';

import 'package:flutter/foundation.dart';

import 'auth_api.dart';
import 'auth_models.dart';
import 'auth_storage.dart';

enum AuthPhase { booting, signedOut, passwordChangeRequired, signedIn }

/// User-facing sign-in message for a server that could not be reached. The
/// technical detail from the transport layer is kept at the end when present.
String unreachableDoseHearthServerMessage(String technicalDetail) {
  const String guidance =
      'Could not reach the DoseHearth server. Check that the phone is on the same Wi-Fi (or Tailscale is connected), the address and port are right, and the server PC is on.';
  final String detail = technicalDetail.trim();
  return detail.isEmpty ? guidance : '$guidance Technical detail: $detail';
}

class AuthController extends ChangeNotifier {
  AuthController({
    required AuthSessionPersistence persistence,
    required ProfileCachePruner cachePruner,
    required DoseHearthAuthApiFactory apiFactory,
    this.beforeSessionCleared,
  })  : _persistence = persistence,
        _cachePruner = cachePruner,
        _apiFactory = apiFactory;

  final AuthSessionPersistence _persistence;
  final ProfileCachePruner _cachePruner;
  final DoseHearthAuthApiFactory _apiFactory;
  final Future<void> Function(AuthSession session)? beforeSessionCleared;

  AuthPhase _phase = AuthPhase.booting;
  AuthSession? _session;
  String? _serverUrl;
  String? _message;
  bool _busy = false;
  bool _offline = false;
  bool _refreshing = false;
  bool _localTransitionInProgress = false;
  int _authorizationGeneration = 0;
  Timer? _expiryTimer;

  AuthPhase get phase => _phase;
  AuthSession? get session => _session;
  String? get serverUrl => _serverUrl;
  String? get message => _message;
  bool get busy => _busy || _refreshing || _localTransitionInProgress;
  bool get offline => _offline;
  int get authorizationGeneration => _authorizationGeneration;

  bool isAuthorizationGenerationCurrent(int generation) {
    final AuthSession? current = _session;
    return generation == _authorizationGeneration &&
        _phase == AuthPhase.signedIn &&
        current != null &&
        !current.isExpired;
  }

  @override
  void dispose() {
    _expiryTimer?.cancel();
    super.dispose();
  }

  Future<void> initialize() async {
    try {
      _serverUrl = await _persistence.loadServerUrl();
      _session = await _persistence.loadSession();
    } on Object {
      _session = null;
      _phase = AuthPhase.signedOut;
      _message = 'Secure session storage is unavailable on this device.';
      notifyListeners();
      return;
    }

    if (_session == null) {
      _phase = AuthPhase.signedOut;
      notifyListeners();
      return;
    }
    if (_session!.isExpired) {
      await _clearLocalSession(
        message: 'Your DoseHearth session expired. Sign in again.',
      );
      return;
    }

    _scheduleExpiry(_session!);
    await refreshAuthorization();
  }

  Future<void> login({
    required String serverUrl,
    required String loginName,
    required String password,
    String? householdSlug,
    bool allowInsecureHttp = false,
  }) async {
    if (_busy || _refreshing || _localTransitionInProgress) return;
    _busy = true;
    _message = null;
    _offline = false;
    notifyListeners();

    try {
      final String normalized = normalizeDoseHearthServerUrl(
        serverUrl,
        allowInsecureHttp: allowInsecureHttp,
      );
      final DoseHearthAuthApi api = _apiFactory(normalized);
      final AuthSession next = await api.login(
        loginName: loginName.trim(),
        password: password,
        householdSlug: householdSlug,
      );

      _beginAuthorizationTransition();
      try {
        // Account switches and partially completed prior logins must never
        // inherit another authorization's encrypted data. Do not publish the
        // new in-memory session until every durable local operation succeeds.
        await _cachePruner.clearAll();
        await _persistence.saveServerUrl(normalized);
        await _persistence.saveSession(next);
        await _pruneForScope(next.profileScope);
      } on Object {
        _session = null;
        _offline = false;
        _phase = AuthPhase.signedOut;
        _message =
            'Secure local storage could not complete sign-in. Sign in again after storage is available.';
        try {
          await _persistence.clearSession();
        } on Object {
          // The in-memory authorization remains absent even if cleanup fails.
        }
        try {
          await _cachePruner.clearAll();
        } on Object {
          // No cached data is reachable without an installed session.
        }
        return;
      }

      _session = next;
      _serverUrl = normalized;
      _scheduleExpiry(next);
      _setPhaseForSession();
    } on FormatException catch (error) {
      _message = error.message;
      _phase = AuthPhase.signedOut;
    } on AuthApiHttpException catch (error) {
      _message = error.message;
      _phase = AuthPhase.signedOut;
    } on AuthApiNetworkException catch (error) {
      _message = unreachableDoseHearthServerMessage(error.message);
      _phase = AuthPhase.signedOut;
    } finally {
      _busy = false;
      notifyListeners();
    }
  }

  Future<void> changePassword({
    required String currentPassword,
    required String newPassword,
  }) async {
    final AuthSession? current = _session;
    if (current == null || _busy || _refreshing || _localTransitionInProgress) return;
    final int operationGeneration = _authorizationGeneration;
    _busy = true;
    _message = null;
    notifyListeners();

    try {
      final DoseHearthAuthApi api = _apiFactory(current.serverUrl);
      await api.changePassword(
        accessToken: current.accessToken,
        currentPassword: currentPassword,
        newPassword: newPassword,
      );
      if (!_operationIsCurrent(current, operationGeneration)) return;
      final PrincipalSnapshot principal = await api.me(current.accessToken);
      if (!_operationIsCurrent(current, operationGeneration)) return;
      final bool applied = await _applyPrincipal(
        current,
        operationGeneration,
        principal,
      );
      if (!applied) return;
      _offline = false;
      _setPhaseForSession();
    } on AuthApiHttpException catch (error) {
      if (!_operationIsCurrent(current, operationGeneration)) return;
      if (error.statusCode == 401 ||
          error.statusCode == 403 && error.message.contains('membership')) {
        await _clearLocalSession(
          message: 'Your session is no longer valid. Sign in again.',
        );
      } else {
        _message = error.message;
      }
    } on AuthApiNetworkException catch (error) {
      if (!_operationIsCurrent(current, operationGeneration)) return;
      _message = 'Password change requires the server connection. ${error.message}';
    } finally {
      _busy = false;
      notifyListeners();
    }
  }

  Future<void> refreshAuthorization() async {
    final AuthSession? current = _session;
    if (current == null || _refreshing || _busy || _localTransitionInProgress) return;
    if (current.isExpired) {
      await _clearLocalSession(
        message: 'Your DoseHearth session expired. Sign in again.',
      );
      return;
    }

    final int operationGeneration = _authorizationGeneration;
    _refreshing = true;
    notifyListeners();
    try {
      final DoseHearthAuthApi api = _apiFactory(current.serverUrl);
      final PrincipalSnapshot principal = await api.me(current.accessToken);
      if (!_operationIsCurrent(current, operationGeneration)) return;
      if (principal.accountId != current.accountId ||
          principal.householdId != current.householdId) {
        await _clearLocalSession(
          message: 'The server returned a different account scope. Sign in again.',
        );
        return;
      }
      final bool applied = await _applyPrincipal(
        current,
        operationGeneration,
        principal,
      );
      if (!applied) return;
      _offline = false;
      _message = null;
      _setPhaseForSession();
    } on AuthApiHttpException catch (error) {
      if (!_operationIsCurrent(current, operationGeneration)) return;
      if (error.statusCode == 401 || error.statusCode == 403) {
        await _clearLocalSession(
          message: 'Your account access changed or this session was revoked. Sign in again.',
        );
        return;
      }
      _offline = true;
      _message = 'Server validation is temporarily unavailable.';
    } on AuthApiNetworkException {
      if (!_operationIsCurrent(current, operationGeneration)) return;
      _offline = true;
      _message = null;
    } finally {
      if (_phase == AuthPhase.booting && _session != null) {
        _setPhaseForSession();
      }
      _refreshing = false;
      notifyListeners();
    }
  }

  Future<void> logout() async {
    if (_busy || _localTransitionInProgress) return;
    final AuthSession? current = _session;
    _busy = true;
    try {
      await _clearLocalSession();
    } finally {
      // Remote revocation must not depend on successful local secure-storage
      // cleanup. The local UI boundary is already signed out at this point.
      if (current != null) {
        unawaited(_revokeRemoteSession(current));
      }
      _busy = false;
      notifyListeners();
    }
  }

  Future<void> _revokeRemoteSession(AuthSession session) async {
    try {
      await _apiFactory(session.serverUrl)
          .logout(session.accessToken)
          .timeout(const Duration(seconds: 10));
    } on Object {
      // Local logout already succeeded. Server-side expiry is the fallback.
    }
  }

  Future<bool> _applyPrincipal(
    AuthSession current,
    int operationGeneration,
    PrincipalSnapshot principal,
  ) async {
    if (!_operationIsCurrent(current, operationGeneration)) return false;
    final AuthSession next = current.withPrincipal(principal);
    final bool capabilityChanged = current.profileScope.capabilityFingerprint !=
        next.profileScope.capabilityFingerprint;
    final bool scopeKeepsAllExistingProfiles =
        next.profileScope.householdWide ||
        (!current.profileScope.householdWide &&
            next.profileScope.profileIdSet.containsAll(
              current.profileScope.profileIdSet,
            ));
    final bool preserveAuthorizedCommands =
        current.role == next.role &&
        current.passwordResetRequired == next.passwordResetRequired &&
        scopeKeepsAllExistingProfiles;
    final bool authorizationChanged =
        current.role != next.role ||
        current.passwordResetRequired != next.passwordResetRequired ||
        !next.profileScope.includesScope(current.profileScope);

    if (!authorizationChanged) {
      try {
        await _persistence.saveSession(next);
      } on Object {
        await _failClosedAfterStorageFailure(
          message: 'Secure session storage could not refresh your access. Sign in again.',
        );
        return false;
      }

      if (!_operationIsCurrent(current, operationGeneration)) {
        try {
          await _persistence.clearSession();
        } on Object {
          // The newer authorization transition owns fail-closed state.
        }
        return false;
      }

      _session = next;
      _scheduleExpiry(next);
      return true;
    }

    final int transitionGeneration = _beginAuthorizationTransition();
    _session = null;
    _phase = AuthPhase.booting;
    notifyListeners();

    _localTransitionInProgress = true;
    notifyListeners();
    try {
      if (beforeSessionCleared != null) {
        try {
          await beforeSessionCleared!(current);
        } on Object {
          // The new server-verified scope still takes effect. Its replacement
          // schedule is authoritative and clears stale native reminders on
          // the next successful mobile sync.
        }
      }
      await _persistence.clearSession();
      if (capabilityChanged) {
        // Capability removal can make only one resource category inaccessible
        // while the profile remains in scope. Existing cache keys are not yet
        // category-aware, so discard them all instead of retaining data the
        // refreshed grant no longer authorizes.
        await _cachePruner.clearAll();
      } else {
        await _pruneForScope(
          next.profileScope,
          preserveAuthorizedCommands: preserveAuthorizedCommands,
        );
      }
    } on Object {
      await _failClosedAfterStorageFailure(
        message: 'Secure local authorization data could not be updated. Sign in again.',
      );
      return false;
    } finally {
      _localTransitionInProgress = false;
      notifyListeners();
    }

    if (_authorizationGeneration != transitionGeneration || _session != null) {
      return false;
    }

    try {
      await _persistence.saveSession(next);
    } on Object {
      await _failClosedAfterStorageFailure(
        message: 'Secure session storage could not save the updated access. Sign in again.',
      );
      return false;
    }
    if (_authorizationGeneration != transitionGeneration || _session != null) {
      try {
        await _persistence.clearSession();
      } on Object {
        // A newer transition owns the fail-closed state.
      }
      return false;
    }
    _session = next;
    _scheduleExpiry(next);
    return true;
  }

  Future<void> _pruneForScope(
    ProfileScope scope, {
    bool preserveAuthorizedCommands = false,
  }) {
    return _cachePruner.retainProfiles(
      scope.profileIdSet,
      householdWide: scope.householdWide,
      preserveAuthorizedCommands: preserveAuthorizedCommands,
    );
  }

  Future<void> _failClosedAfterStorageFailure({required String message}) async {
    final AuthSession? previous = _session;
    _beginAuthorizationTransition();
    _localTransitionInProgress = true;
    _session = null;
    _offline = false;
    _phase = AuthPhase.signedOut;
    _message = message;
    notifyListeners();
    try {
      if (previous != null && beforeSessionCleared != null) {
        try {
          await beforeSessionCleared!(previous);
        } on Object {
          // Secure cache deletion below remains the fail-closed boundary.
        }
      }
      try {
        await _persistence.clearSession();
      } on Object {
        // Keep the UI signed out even when secure storage is unavailable.
      }
      try {
        await _cachePruner.clearAll();
      } on Object {
        // No cached medical data is reachable without a verified session.
      }
    } finally {
      _localTransitionInProgress = false;
      notifyListeners();
    }
  }

  Future<void> _clearLocalSession({String? message}) async {
    final AuthSession? previous = _session;
    _beginAuthorizationTransition();
    _localTransitionInProgress = true;
    _session = null;
    _offline = false;
    _phase = AuthPhase.signedOut;
    _message = message;
    notifyListeners();

    bool cleanupFailed = false;
    try {
      if (previous != null && beforeSessionCleared != null) {
        try {
          await beforeSessionCleared!(previous);
        } on Object {
          cleanupFailed = true;
        }
      }
      try {
        await _persistence.clearSession();
      } on Object {
        cleanupFailed = true;
      }
      try {
        await _cachePruner.clearAll();
      } on Object {
        cleanupFailed = true;
      }

      if (cleanupFailed && message == null) {
        _message =
            'Signed out locally, but secure local cleanup could not complete. Remote session revocation is being attempted.';
      }
    } finally {
      _localTransitionInProgress = false;
      notifyListeners();
    }
  }

  int _beginAuthorizationTransition() {
    _expiryTimer?.cancel();
    _expiryTimer = null;
    _authorizationGeneration += 1;
    return _authorizationGeneration;
  }

  bool _operationIsCurrent(AuthSession session, int generation) {
    return _session == session &&
        _authorizationGeneration == generation &&
        !session.isExpired;
  }

  void _scheduleExpiry(AuthSession session) {
    _expiryTimer?.cancel();
    final Duration delay = session.expiresAt.toUtc().difference(DateTime.now().toUtc());
    if (delay <= Duration.zero) {
      unawaited(_expireSession(session));
      return;
    }
    _expiryTimer = Timer(delay, () => unawaited(_expireSession(session)));
  }

  Future<void> _expireSession(AuthSession expected) async {
    if (_session != expected || !expected.isExpired) return;
    await _clearLocalSession(
      message: 'Your DoseHearth session expired. Sign in again.',
    );
  }

  void _setPhaseForSession() {
    final AuthSession? current = _session;
    if (current == null) {
      _phase = AuthPhase.signedOut;
    } else if (current.passwordResetRequired) {
      _phase = AuthPhase.passwordChangeRequired;
    } else {
      _phase = AuthPhase.signedIn;
    }
  }
}
