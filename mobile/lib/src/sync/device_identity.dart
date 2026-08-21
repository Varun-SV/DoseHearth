import 'dart:math';

import '../platform/secure_local_store.dart';

class DeviceIdentityStore {
  DeviceIdentityStore(this._store);

  static const String _deviceKey = 'device/identity.v1';
  static const String _sequenceKey = 'device/sequence.v1';
  final SecureKeyValueStore _store;
  Future<void> _tail = Future<void>.value();

  Future<String> deviceId() async {
    final String? existing = await _store.get(_deviceKey);
    if (existing != null && existing.isNotEmpty) return existing;
    final String generated = uuidV4();
    final bool inserted = await _store.putIfAbsent(_deviceKey, generated);
    if (inserted) return generated;
    final String? winner = await _store.get(_deviceKey);
    if (winner == null || winner.isEmpty) {
      throw StateError('Could not persist the DoseHearth device identity.');
    }
    return winner;
  }

  Future<int> nextSequence() {
    late final Future<int> operation;
    operation = _tail.then((_) async {
      final int current = int.tryParse(await _store.get(_sequenceKey) ?? '') ?? 0;
      final int next = current + 1;
      await _store.put(_sequenceKey, next.toString());
      return next;
    });
    _tail = operation.then<void>((_) {}, onError: (_) {});
    return operation;
  }
}

String uuidV4() {
  final Random random = Random.secure();
  final List<int> bytes = List<int>.generate(16, (_) => random.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  final String hex = bytes
      .map((int value) => value.toRadixString(16).padLeft(2, '0'))
      .join();
  return '${hex.substring(0, 8)}-${hex.substring(8, 12)}-'
      '${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}';
}
