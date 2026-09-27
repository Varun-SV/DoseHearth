import 'dart:async';

import 'package:dosehearth_mobile/src/auth/auth_api.dart';
import 'package:dosehearth_mobile/src/auth/auth_controller.dart';
import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/auth/auth_storage.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _FailingScopePruner implements ProfileCachePruner {
  int clearCalls = 0;

  @override
  Future<void> clearAll() async {
    clearCalls += 1;
  }

  @override
  Future<void> retainProfiles(
    Set<String> profileIds, {
    required bool householdWide,
    bool preserveAuthorizedCommands = false,
  }) async {
    throw StateError('secure cache pruning failed');
  }
}

void main() {
  test('profile capability contract round-trips and fails closed', () {
    final ProfileScope scope = ProfileScope.fromJson(<String, Object?>{
      'mode': 'delegated',
      'profile_ids': <Object?>['profile-1'],
      'capabilities': <Object?>[
        <String, Object?>{
          'profile_id': 'profile-1',
          'actions': <Object?>['view_schedule', 'log_dose'],
          'record_categories': <Object?>['medications', 'doses'],
          'expires_at': DateTime.now().toUtc().add(const Duration(hours: 1)).toIso8601String(),
        },
      ],
    });

    expect(scope.allows('profile-1', 'log_dose', 'doses'), isTrue);
    expect(scope.allowsAny('log_dose', 'doses'), isTrue);
    expect(scope.allows('profile-1', 'view_documents', 'documents'), isFalse);
    expect(scope.allowsAny('view_attention', 'doses'), isFalse);
    expect(ProfileScope.fromJson(scope.toJson()).capabilityFingerprint,
        scope.capabilityFingerprint);
  });

  test('revoked persisted session fails closed and clears scoped cache', () async {
    final FakeSecureStore store = FakeSecureStore();
    final AuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    final AuthSession stored = sessionFor();
    await persistence.saveServerUrl(stored.serverUrl);
    await persistence.saveSession(stored);
    store.values['cache.profile:profile-1:medications'] = 'sensitive-cache';
    store.values['outbox/device-1:1'] = 'sensitive-dose-event';

    final ScriptedAuthApi api = ScriptedAuthApi(stored.serverUrl)
      ..meError = const AuthApiHttpException(401, 'authentication required');
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: SecureProfileCachePruner(store),
      apiFactory: (_) => api,
    );

    await controller.initialize();

    expect(controller.phase, AuthPhase.signedOut);
    expect(controller.session, isNull);
    expect(store.values.containsKey('auth.session.v1'), isFalse);
    expect(store.values.containsKey('cache.profile:profile-1:medications'), isFalse);
    expect(store.values.containsKey('outbox/device-1:1'), isFalse);
  });

  test('persisted session stays booting until online validation resolves', () async {
    final FakeSecureStore store = FakeSecureStore();
    final AuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    final AuthSession stored = sessionFor();
    await persistence.saveServerUrl(stored.serverUrl);
    await persistence.saveSession(stored);

    final Completer<PrincipalSnapshot> validation = Completer<PrincipalSnapshot>();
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
      )
      ..meFuture = validation.future;
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: SecureProfileCachePruner(store),
      apiFactory: (_) => api,
    );

    final Future<void> initialization = controller.initialize();
    await Future<void>.delayed(Duration.zero);

    expect(controller.phase, AuthPhase.booting);

    validation.complete(api.principal!);
    await initialization;

    expect(controller.phase, AuthPhase.signedIn);
    expect(controller.offline, isFalse);
  });

  test('network outage keeps a non-expired verified session for offline use', () async {
    final FakeSecureStore store = FakeSecureStore();
    final AuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    final AuthSession stored = sessionFor();
    await persistence.saveServerUrl(stored.serverUrl);
    await persistence.saveSession(stored);

    final ScriptedAuthApi api = ScriptedAuthApi(stored.serverUrl)
      ..meError = const AuthApiNetworkException('offline');
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: SecureProfileCachePruner(store),
      apiFactory: (_) => api,
    );

    await controller.initialize();

    expect(controller.phase, AuthPhase.signedIn);
    expect(controller.offline, isTrue);
    expect(controller.session?.accessToken, stored.accessToken);
  });

  test('authorization refresh purges cache for revoked delegated profiles', () async {
    final FakeSecureStore store = FakeSecureStore();
    final AuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    final AuthSession stored = sessionFor(
      role: 'caregiver',
      mode: ProfileScopeMode.delegated,
      profileIds: const <String>['profile-1', 'profile-2'],
    );
    await persistence.saveServerUrl(stored.serverUrl);
    await persistence.saveSession(stored);
    store.values['cache.profile:profile-1:today'] = 'keep';
    store.values['cache.profile:profile-2:today'] = 'delete';
    store.values['outbox/device-1:1'] = 'pending-dose';
    store.values['reminder-outbox/device-1:2'] = 'pending-reminder';
    store.values['reminder/occurrence-2'] = 'native-schedule';
    store.values['native-reminder-action/action-2'] = 'native-action';
    store.values['delivered-reminder/request-2'] = 'delivery-marker';

    final ScriptedAuthApi api = ScriptedAuthApi(stored.serverUrl)
      ..principal = const PrincipalSnapshot(
        accountId: 'account-1',
        householdId: 'household-1',
        loginName: 'member',
        displayName: 'Member',
        role: 'caregiver',
        passwordResetRequired: false,
        profileScope: ProfileScope(
          mode: ProfileScopeMode.delegated,
          profileIds: <String>['profile-1'],
        ),
      );
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: SecureProfileCachePruner(store),
      apiFactory: (_) => api,
    );

    await controller.initialize();

    expect(store.values['cache.profile:profile-1:today'], 'keep');
    expect(store.values.containsKey('cache.profile:profile-2:today'), isFalse);
    expect(store.values.containsKey('outbox/device-1:1'), isFalse);
    expect(store.values.containsKey('reminder-outbox/device-1:2'), isFalse);
    expect(store.values.containsKey('reminder/occurrence-2'), isFalse);
    expect(store.values.containsKey('native-reminder-action/action-2'), isFalse);
    expect(store.values.containsKey('delivered-reminder/request-2'), isFalse);
    expect(controller.session?.profileScope.profileIds, <String>['profile-1']);
  });

  test('capability-only revocation clears all cached medical data', () async {
    final FakeSecureStore store = FakeSecureStore();
    final AuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    const ProfileCapability broad = ProfileCapability(
      profileId: 'profile-1',
      actions: <String>['view_schedule', 'log_dose'],
      recordCategories: <String>['medications', 'doses'],
    );
    const ProfileCapability reduced = ProfileCapability(
      profileId: 'profile-1',
      actions: <String>['view_schedule'],
      recordCategories: <String>['medications'],
    );
    final AuthSession stored = sessionFor(
      role: 'caregiver',
      mode: ProfileScopeMode.delegated,
      capabilities: const <ProfileCapability>[broad],
    );
    await persistence.saveServerUrl(stored.serverUrl);
    await persistence.saveSession(stored);
    store.values['cache.profile:profile-1:today'] = 'sensitive-cache';
    store.values['outbox/device-1:1'] = 'pending-dose';

    final ScriptedAuthApi api = ScriptedAuthApi(stored.serverUrl)
      ..principal = const PrincipalSnapshot(
        accountId: 'account-1',
        householdId: 'household-1',
        loginName: 'caregiver',
        displayName: 'Caregiver',
        role: 'caregiver',
        passwordResetRequired: false,
        profileScope: ProfileScope(
          mode: ProfileScopeMode.delegated,
          profileIds: <String>['profile-1'],
          capabilities: <ProfileCapability>[reduced],
        ),
      );
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: SecureProfileCachePruner(store),
      apiFactory: (_) => api,
    );

    await controller.initialize();

    expect(controller.phase, AuthPhase.signedIn);
    expect(store.values.containsKey('cache.profile:profile-1:today'), isFalse);
    expect(store.values.containsKey('outbox/device-1:1'), isFalse);
    expect(
      controller.session!.profileScope.allows('profile-1', 'log_dose', 'doses'),
      isFalse,
    );
  });

  test('authorization expansion preserves unsynchronized dose and reminder commands', () async {
    final FakeSecureStore store = FakeSecureStore();
    final AuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    final AuthSession stored = sessionFor(
      role: 'caregiver',
      mode: ProfileScopeMode.delegated,
      profileIds: const <String>['profile-1', 'profile-2'],
    );
    await persistence.saveServerUrl(stored.serverUrl);
    await persistence.saveSession(stored);
    store.values['cache.profile:profile-1:today'] = 'keep';
    store.values['cache.profile:profile-2:today'] = 'delete';
    store.values['outbox/device-1:1'] = 'pending-dose';
    store.values['reminder-outbox/device-1:2'] = 'pending-reminder';
    store.values['reminder/occurrence-2'] = 'native-schedule';
    store.values['native-reminder-action/action-2'] = 'native-action';
    store.values['delivered-reminder/request-2'] = 'delivery-marker';

    final ScriptedAuthApi api = ScriptedAuthApi(stored.serverUrl)
      ..principal = const PrincipalSnapshot(
        accountId: 'account-1',
        householdId: 'household-1',
        loginName: 'member',
        displayName: 'Member',
        role: 'caregiver',
        passwordResetRequired: false,
        profileScope: ProfileScope(
          mode: ProfileScopeMode.delegated,
          profileIds: <String>['profile-1', 'profile-2', 'profile-3'],
        ),
      );
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: SecureProfileCachePruner(store),
      apiFactory: (_) => api,
    );

    await controller.initialize();

    expect(store.values['cache.profile:profile-1:today'], 'keep');
    expect(store.values.containsKey('cache.profile:profile-2:today'), isTrue);
    expect(store.values.containsKey('outbox/device-1:1'), isTrue);
    expect(store.values.containsKey('reminder-outbox/device-1:2'), isTrue);
    expect(store.values.containsKey('reminder/occurrence-2'), isTrue);
    expect(store.values.containsKey('native-reminder-action/action-2'), isTrue);
    expect(store.values.containsKey('delivered-reminder/request-2'), isTrue);
    expect(controller.session?.profileScope.profileIds, <String>['profile-1', 'profile-2', 'profile-3']);
  });

  test('scope-pruning failure signs out instead of restoring broader access', () async {
    final FakeSecureStore store = FakeSecureStore();
    final AuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    final AuthSession stored = sessionFor(
      role: 'caregiver',
      mode: ProfileScopeMode.delegated,
      profileIds: const <String>['profile-1', 'profile-2'],
    );
    await persistence.saveServerUrl(stored.serverUrl);
    await persistence.saveSession(stored);
    final _FailingScopePruner pruner = _FailingScopePruner();
    final ScriptedAuthApi api = ScriptedAuthApi(stored.serverUrl)
      ..principal = const PrincipalSnapshot(
        accountId: 'account-1',
        householdId: 'household-1',
        loginName: 'member',
        displayName: 'Member',
        role: 'caregiver',
        passwordResetRequired: false,
        profileScope: ProfileScope(
          mode: ProfileScopeMode.delegated,
          profileIds: <String>['profile-1'],
        ),
      );
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: pruner,
      apiFactory: (_) => api,
    );

    await controller.initialize();

    expect(controller.phase, AuthPhase.signedOut);
    expect(controller.session, isNull);
    expect(store.values.containsKey('auth.session.v1'), isFalse);
    expect(pruner.clearCalls, 1);
  });

  test('manager-issued password forces replacement before signed-in state', () async {
    final FakeSecureStore store = FakeSecureStore();
    final ScriptedAuthApi api = ScriptedAuthApi('https://dosehearth.test');
    final AuthController controller = AuthController(
      persistence: SecureAuthSessionPersistence(store),
      cachePruner: SecureProfileCachePruner(store),
      apiFactory: (_) => api,
    );
    await controller.initialize();

    await controller.login(
      serverUrl: 'https://dosehearth.test',
      loginName: 'reset-member',
      password: 'temporary-password',
    );
    expect(controller.phase, AuthPhase.passwordChangeRequired);

    await controller.changePassword(
      currentPassword: 'temporary-password',
      newPassword: 'a-new-long-password',
    );
    expect(controller.phase, AuthPhase.signedIn);
    expect(controller.session?.passwordResetRequired, isFalse);
    expect(api.passwordCalls, 1);
  });

  test('logout clears bearer and pending offline actions during an outage', () async {
    final FakeSecureStore store = FakeSecureStore();
    final AuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    final AuthSession stored = sessionFor();
    await persistence.saveServerUrl(stored.serverUrl);
    await persistence.saveSession(stored);
    store.values['outbox/device-1:1'] = 'pending-dose-event';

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
      )
      ..logoutError = const AuthApiNetworkException('offline');
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: SecureProfileCachePruner(store),
      apiFactory: (_) => api,
    );
    await controller.initialize();

    await controller.logout();

    expect(controller.phase, AuthPhase.signedOut);
    expect(store.values.containsKey('auth.session.v1'), isFalse);
    expect(store.values.containsKey('outbox/device-1:1'), isFalse);
    expect(controller.session, isNull);
  });
}
