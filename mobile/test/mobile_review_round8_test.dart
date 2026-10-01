import 'dart:async';

import 'package:dosehearth_mobile/src/auth/auth_api.dart';
import 'package:dosehearth_mobile/src/auth/auth_controller.dart';
import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/auth/auth_storage.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _BlockingPruner implements ProfileCachePruner {
  final Completer<void> clearGate = Completer<void>();

  @override
  Future<void> clearAll() => clearGate.future;

  @override
  Future<void> retainProfiles(
    Set<String> profileIds, {
    required bool householdWide,
    bool preserveAuthorizedCommands = false,
  }) async {}
}

class _FailingLoginPersistence implements AuthSessionPersistence {
  int clearCalls = 0;

  @override
  Future<void> clearSession() async {
    clearCalls += 1;
  }

  @override
  Future<AuthSession?> loadSession() async => null;

  @override
  Future<String?> loadServerUrl() async => null;

  @override
  Future<void> saveServerUrl(String serverUrl) async {}

  @override
  Future<void> saveSession(AuthSession session) async {
    throw StateError('secure session write failed');
  }
}

class _NoopPruner implements ProfileCachePruner {
  @override
  Future<void> clearAll() async {}

  @override
  Future<void> retainProfiles(
    Set<String> profileIds, {
    required bool householdWide,
    bool preserveAuthorizedCommands = false,
  }) async {}
}

void main() {
  test('login remains gated until rejection cleanup finishes', () async {
    final FakeSecureStore store = FakeSecureStore();
    final AuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    final AuthSession stored = sessionFor();
    await persistence.saveServerUrl(stored.serverUrl);
    await persistence.saveSession(stored);

    final ScriptedAuthApi api = ScriptedAuthApi(stored.serverUrl)
      ..principal = const PrincipalSnapshot(
        accountId: 'account-1',
        householdId: 'household-1',
        loginName: 'member',
        displayName: 'Member',
        role: 'member',
        passwordResetRequired: false,
        profileScope: ProfileScope(
          mode: ProfileScopeMode.self,
          profileIds: <String>['profile-1'],
        ),
      );
    final _BlockingPruner pruner = _BlockingPruner();
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: pruner,
      apiFactory: (_) => api,
    );

    await controller.initialize();
    api.meError = const AuthApiHttpException(401, 'authentication required');

    final Future<void> refresh = controller.refreshAuthorization();
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);

    expect(controller.phase, AuthPhase.signedOut);
    expect(controller.busy, isTrue);

    await controller.login(
      serverUrl: stored.serverUrl,
      loginName: 'member',
      password: 'password',
    );
    expect(api.loginCalls, 0);

    pruner.clearGate.complete();
    await refresh;

    expect(controller.busy, isFalse);
    expect(controller.phase, AuthPhase.signedOut);
  });

  test('local persistence failure after server login fails closed', () async {
    final _FailingLoginPersistence persistence = _FailingLoginPersistence();
    final ScriptedAuthApi api = ScriptedAuthApi('https://dosehearth.test');
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: _NoopPruner(),
      apiFactory: (_) => api,
    );
    await controller.initialize();

    await controller.login(
      serverUrl: 'https://dosehearth.test',
      loginName: 'member',
      password: 'password',
    );

    expect(api.loginCalls, 1);
    expect(controller.phase, AuthPhase.signedOut);
    expect(controller.session, isNull);
    expect(controller.busy, isFalse);
    expect(controller.message, contains('Secure local storage could not complete sign-in'));
    expect(persistence.clearCalls, 1);
  });
}
