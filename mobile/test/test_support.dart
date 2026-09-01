import 'package:dosehearth_mobile/src/auth/auth_api.dart';
import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/platform/secure_local_store.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

class FakeSecureStore implements SecureKeyValueStore {
  final Map<String, String> values = <String, String>{};

  @override
  Future<void> delete(String key) async {
    values.remove(key);
  }

  @override
  Future<String?> get(String key) async => values[key];

  @override
  Future<List<String>> keys({String prefix = ''}) async {
    return values.keys.where((String key) => key.startsWith(prefix)).toList()..sort();
  }

  @override
  Future<void> put(String key, String value) async {
    values[key] = value;
  }

  @override
  Future<bool> putIfAbsent(String key, String value) async {
    if (values.containsKey(key)) {
      return false;
    }
    values[key] = value;
    return true;
  }
}

class ScriptedAuthApi implements DoseHearthAuthApi {
  ScriptedAuthApi(this.serverUrl);

  final String serverUrl;
  Object? loginError;
  Object? meError;
  Object? passwordError;
  Object? logoutError;
  PrincipalSnapshot? principal;
  Future<PrincipalSnapshot>? meFuture;
  int loginCalls = 0;
  int meCalls = 0;
  int logoutCalls = 0;
  int passwordCalls = 0;

  ProfileScope scopeForRole(String role) => switch (role) {
        'manager' => const ProfileScope(
            mode: ProfileScopeMode.household,
            profileIds: <String>[],
          ),
        'caregiver' || 'guest' => const ProfileScope(
            mode: ProfileScopeMode.delegated,
            profileIds: <String>['profile-1'],
          ),
        'unlinked' => const ProfileScope(
            mode: ProfileScopeMode.none,
            profileIds: <String>[],
          ),
        _ => const ProfileScope(
            mode: ProfileScopeMode.self,
            profileIds: <String>['profile-1'],
          ),
      };

  @override
  Future<AuthSession> login({
    required String loginName,
    required String password,
    String? householdSlug,
  }) async {
    loginCalls += 1;
    if (loginError case final Object error) {
      throw error;
    }
    final String role = switch (loginName) {
      'manager' => 'manager',
      'caregiver' => 'caregiver',
      'guest' => 'guest',
      'unlinked' => 'member',
      _ => 'member',
    };
    final ProfileScope scope = scopeForRole(loginName == 'unlinked' ? 'unlinked' : role);
    final AuthSession session = AuthSession(
      serverUrl: serverUrl,
      accessToken: 'token-$loginName',
      expiresAt: DateTime.now().toUtc().add(const Duration(hours: 12)),
      accountId: 'account-$loginName',
      householdId: 'household-1',
      loginName: loginName,
      displayName: loginName == 'manager' ? 'Manager' : 'Member',
      role: role,
      passwordResetRequired: loginName == 'reset-member',
      profileScope: scope,
    );
    principal ??= PrincipalSnapshot(
      accountId: session.accountId,
      householdId: session.householdId,
      loginName: session.loginName,
      displayName: session.displayName,
      role: session.role,
      passwordResetRequired: session.passwordResetRequired,
      profileScope: session.profileScope,
    );
    return session;
  }

  @override
  Future<PrincipalSnapshot> me(String accessToken) async {
    meCalls += 1;
    if (meError case final Object error) {
      throw error;
    }
    if (meFuture case final Future<PrincipalSnapshot> pending) {
      return pending;
    }
    final PrincipalSnapshot? value = principal;
    if (value == null) {
      throw StateError('principal was not scripted');
    }
    return value;
  }

  @override
  Future<void> changePassword({
    required String accessToken,
    required String currentPassword,
    required String newPassword,
  }) async {
    passwordCalls += 1;
    if (passwordError case final Object error) {
      throw error;
    }
    final PrincipalSnapshot? current = principal;
    if (current != null) {
      principal = PrincipalSnapshot(
        accountId: current.accountId,
        householdId: current.householdId,
        loginName: current.loginName,
        displayName: current.displayName,
        role: current.role,
        passwordResetRequired: false,
        profileScope: current.profileScope,
      );
    }
  }

  @override
  Future<void> logout(String accessToken) async {
    logoutCalls += 1;
    if (logoutError case final Object error) {
      throw error;
    }
  }
}

AuthSession sessionFor({
  String role = 'member',
  ProfileScopeMode mode = ProfileScopeMode.self,
  List<String> profileIds = const <String>['profile-1'],
  List<ProfileCapability> capabilities = const <ProfileCapability>[],
  bool passwordResetRequired = false,
}) {
  return AuthSession(
    serverUrl: 'https://dosehearth.test',
    accessToken: 'stored-token',
    expiresAt: DateTime.now().toUtc().add(const Duration(hours: 12)),
    accountId: 'account-1',
    householdId: 'household-1',
    loginName: 'member',
    displayName: 'Member',
    role: role,
    passwordResetRequired: passwordResetRequired,
    profileScope: ProfileScope(
      mode: mode,
      profileIds: profileIds,
      capabilities: capabilities,
    ),
  );
}

/// Widget tests that mount [ServerDrivenHome]/[HomeShell] talk to the native
/// reminder scheduler and action inbox through real platform channels
/// (AndroidReminderGateway, AndroidReminderActionGateway) with no test
/// injection point. Without a mock handler those calls never resolve in a
/// widget test host, since there is no real platform underneath to answer
/// them -- which permanently strands the controller's `_syncing` flag at
/// true after the first refresh, since the awaited call never returns to
/// let the `finally` block reset it. Call this before pumping such a
/// widget in any test that needs a second refresh or reminder sync to
/// actually run. Responds to every call with a benign default, mirroring
/// what each gateway method already falls back to itself.
void mockNativeReminderChannels(WidgetTester tester) {
  const List<String> channels = <String>[
    'in.varunsv.dosehearth/reminders',
    'in.varunsv.dosehearth/reminder_actions',
  ];
  for (final String channel in channels) {
    tester.binding.defaultBinaryMessenger
        .setMockMethodCallHandler(MethodChannel(channel), (_) async => null);
  }
  addTearDown(() {
    for (final String channel in channels) {
      tester.binding.defaultBinaryMessenger
          .setMockMethodCallHandler(MethodChannel(channel), null);
    }
  });
}
