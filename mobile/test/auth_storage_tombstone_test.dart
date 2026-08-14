import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/auth/auth_storage.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _DeleteFailingSessionStore extends FakeSecureStore {
  @override
  Future<void> delete(String key) async {
    if (key == 'auth.session.v1') {
      throw StateError('secure-store delete failed');
    }
    await super.delete(key);
  }
}

void main() {
  test('session clear tombstones bearer when physical deletion fails', () async {
    final _DeleteFailingSessionStore store = _DeleteFailingSessionStore();
    final SecureAuthSessionPersistence persistence = SecureAuthSessionPersistence(store);
    final AuthSession session = sessionFor();
    await persistence.saveSession(session);

    await persistence.clearSession();

    expect(store.values['auth.session.v1'], '');
    expect(await persistence.loadSession(), isNull);
  });
}
