import 'dart:async';

import 'package:dosehearth_mobile/src/auth/auth_api.dart';
import 'package:dosehearth_mobile/src/auth/auth_controller.dart';
import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/auth/auth_storage.dart';
import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_cache.dart';
import 'package:dosehearth_mobile/src/data/mobile_data_controller.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _FailingClearPersistence implements AuthSessionPersistence {
  _FailingClearPersistence(this.stored);

  AuthSession? stored;
  String? storedServerUrl;

  @override
  Future<void> clearSession() async {
    throw StateError('secure session deletion failed');
  }

  @override
  Future<AuthSession?> loadSession() async => stored;

  @override
  Future<String?> loadServerUrl() async => storedServerUrl ?? stored?.serverUrl;

  @override
  Future<void> saveServerUrl(String serverUrl) async {
    storedServerUrl = serverUrl;
  }

  @override
  Future<void> saveSession(AuthSession session) async {
    stored = session;
  }
}

class _ThrowingDeleteStore extends FakeSecureStore {
  @override
  Future<void> delete(String key) async {
    throw StateError('secure cache deletion failed');
  }
}

class _RejectingDataApi implements DoseHearthDataApi {
  @override
  Future<int> dataRevision(String accessToken) async => 1;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async {
    throw const AuthApiHttpException(401, 'authentication required');
  }

  @override
  Future<List<MobileMedication>> medications(String accessToken) async => const <MobileMedication>[];

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async => const <MobileRegimen>[];

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async => const <MobileScheduledDose>[];

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async => const <MobileDoseRecord>[];

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async => const <MobileStockLot>[];
}

class _StallingDataApi implements DoseHearthDataApi {
  final Completer<List<MobileProfile>> stalled = Completer<List<MobileProfile>>();

  @override
  Future<int> dataRevision(String accessToken) async => 1;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) => stalled.future;

  @override
  Future<List<MobileMedication>> medications(String accessToken) async => const <MobileMedication>[];

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async => const <MobileRegimen>[];

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async => const <MobileScheduledDose>[];

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async => const <MobileDoseRecord>[];

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async => const <MobileStockLot>[];
}

PrincipalSnapshot _principalFor(AuthSession session) => PrincipalSnapshot(
      accountId: session.accountId,
      householdId: session.householdId,
      loginName: session.loginName,
      displayName: session.displayName,
      role: session.role,
      passwordResetRequired: session.passwordResetRequired,
      profileScope: session.profileScope,
    );

void main() {
  test('logout attempts remote revocation even when local session deletion fails', () async {
    final AuthSession stored = sessionFor();
    final _FailingClearPersistence persistence = _FailingClearPersistence(stored);
    final ScriptedAuthApi api = ScriptedAuthApi(stored.serverUrl)
      ..principal = _principalFor(stored);
    final AuthController controller = AuthController(
      persistence: persistence,
      cachePruner: SecureProfileCachePruner(FakeSecureStore()),
      apiFactory: (_) => api,
    );

    await controller.initialize();
    expect(controller.phase, AuthPhase.signedIn);

    await controller.logout();
    await Future<void>.delayed(Duration.zero);

    expect(controller.phase, AuthPhase.signedOut);
    expect(controller.session, isNull);
    expect(api.logoutCalls, 1);
  });

  test('401 starts authorization rejection even when cache deletion fails', () async {
    final AuthSession session = sessionFor();
    final _ThrowingDeleteStore store = _ThrowingDeleteStore();
    var authorizationCurrent = true;
    var rejectionCalls = 0;
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 7,
      cache: MobileSnapshotCache(store),
      apiFactory: (_) => _RejectingDataApi(),
      authorizationOffline: false,
      authorizationIsCurrent: (_) => authorizationCurrent,
      onAuthorizationRejected: () async {
        rejectionCalls += 1;
        authorizationCurrent = false;
      },
    );

    await controller.refresh();

    expect(rejectionCalls, 1);
    expect(controller.syncing, isFalse);
    expect(controller.snapshot, isNull);
  });

  test('stalled server data request leaves syncing state after timeout', () async {
    final AuthSession session = sessionFor();
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 11,
      cache: MobileSnapshotCache(FakeSecureStore()),
      apiFactory: (_) => _StallingDataApi(),
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
      requestTimeout: const Duration(milliseconds: 10),
    );

    await controller.refresh().timeout(const Duration(seconds: 1));

    expect(controller.syncing, isFalse);
    expect(controller.message, contains('timed out'));
  });
}
