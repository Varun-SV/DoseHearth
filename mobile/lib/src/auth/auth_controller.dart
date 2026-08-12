import 'package:flutter/foundation.dart';

import 'auth_api.dart';
import 'auth_models.dart';
import 'auth_storage.dart';

enum AuthPhase { booting, signedOut, passwordChangeRequired, signedIn }

class AuthController extends ChangeNotifier {
  AuthController({
    required AuthSessionPersistence persistence,
    required ProfileCachePruner cachePruner,
    required DoseHearthAuthApiFactory apiFactory,
  })  : _persistence = persistence,
        _cachePruner = cachePruner,
        _apiFactory = apiFactory;

  final AuthSessionPersistence _persistence;
  final ProfileCachePruner _cachePruner;
  final DoseHearthAuthApiFactory _apiFactory;

  AuthPhase _phase = AuthPhase.booting;
  AuthSession? _session;
  String? _serverUrl;
  String? _message;
  bool _busy = false;
  bool _offline = false;
  bool _refreshing = false;

  AuthPhase get phase => _phase;
  AuthSession? get session => _session;
  String? get serverUrl => _serverUrl;
  String? get message => _message;
  bool get busy => _busy;
  bool get offline => _offline;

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

    // Keep the UI at the boot gate until the stored authorization has had one
    // chance to revalidate. A network failure may still fall back to the last
    // non-expired verified session, but a revoked online session never flashes
    // a medication dashboard before the 401/403 is processed.
    await refreshAuthorization();
  }

  Future<void> login({
    required String serverUrl,
    required String loginName,
    required String password,
  }) async {
    if (_busy) {
      return;
    }
    _busy = true;
    _message = null;
    _offline = false;
    notifyListeners();

    try {
      final String normalized = normalizeDoseHearthServerUrl(serverUrl);
      final DoseHearthAuthApi api = _apiFactory(normalized);
      final AuthSession next = await api.login(
        loginName: loginName.trim(),
        password: password,
      );

      // Account switches must never inherit another person's encrypted cache.
      await _cachePruner.clearAll();
      _session = next;
      _serverUrl = normalized;
      await _persistence.saveServerUrl(normalized);
      await _persistence.saveSession(next);
      await _pruneForScope(next.profileScope);
      _setPhaseForSession();
    } on FormatException catch (error) {
      _message = error.message;
      _phase = AuthPhase.signedOut;
    } on AuthApiHttpException catch (error) {
      _message = error.message;
      _phase = AuthPhase.signedOut;
    } on AuthApiNetworkException catch (error) {
      _message = 'Could not reach the DoseHearth server. ${error.message}';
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
    if (current == null || _busy) {
      return;
    }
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
      final PrincipalSnapshot principal = await api.me(current.accessToken);
      await _applyPrincipal(principal);
      _offline = false;
      _setPhaseForSession();
    } on AuthApiHttpException catch (error) {
      if (error.statusCode == 401 ||
          error.statusCode == 403 && error.message.contains('membership')) {
        await _clearLocalSession(
          message: 'Your session is no longer valid. Sign in again.',
        );
      } else {
        _message = error.message;
      }
    } on AuthApiNetworkException catch (error) {
      _message = 'Password change requires the server connection. ${error.message}';
    } finally {
      _busy = false;
      notifyListeners();
    }
  }

  Future<void> refreshAuthorization() async {
    final AuthSession? current = _session;
    if (current == null || _refreshing) {
      return;
    }
    if (current.isExpired) {
      await _clearLocalSession(
        message: 'Your DoseHearth session expired. Sign in again.',
      );
      return;
    }

    _refreshing = true;
    try {
      final DoseHearthAuthApi api = _apiFactory(current.serverUrl);
      final PrincipalSnapshot principal = await api.me(current.accessToken);
      if (principal.accountId != current.accountId ||
          principal.householdId != current.householdId) {
        await _clearLocalSession(
          message: 'The server returned a different account scope. Sign in again.',
        );
        return;
      }
      await _applyPrincipal(principal);
      _offline = false;
      _message = null;
      _setPhaseForSession();
    } on AuthApiHttpException catch (error) {
      if (error.statusCode == 401 || error.statusCode == 403) {
        await _clearLocalSession(
          message: 'Your account access changed or this session was revoked. Sign in again.',
        );
        return;
      }
      // A transient server error should not erase a still-valid offline session.
      _offline = true;
      _message = 'Server validation is temporarily unavailable.';
    } on AuthApiNetworkException {
      // Offline-first: keep a non-expired, previously issued session locally.
      // No new profile data may be fetched until the server validates again.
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
    final AuthSession? current = _session;
    if (current != null) {
      try {
        await _apiFactory(current.serverUrl).logout(current.accessToken);
      } on Object {
        // Local logout must succeed even during an outage. The bearer token is
        // deleted here and the server-side session expires naturally if the
        // explicit revocation could not be delivered.
      }
    }
    await _clearLocalSession();
  }

  Future<void> _applyPrincipal(PrincipalSnapshot principal) async {
    final AuthSession current = _session!;
    final AuthSession next = current.withPrincipal(principal);
    await _pruneForScope(next.profileScope);
    _session = next;
    await _persistence.saveSession(next);
  }

  Future<void> _pruneForScope(ProfileScope scope) {
    return _cachePruner.retainProfiles(
      scope.profileIdSet,
      householdWide: scope.householdWide,
    );
  }

  Future<void> _clearLocalSession({String? message}) async {
    _session = null;
    _offline = false;
    _phase = AuthPhase.signedOut;
    _message = message;
    await _persistence.clearSession();
    await _cachePruner.clearAll();
    notifyListeners();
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
