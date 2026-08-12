import 'package:dosehearth_mobile/src/domain/dose_event.dart';
import 'package:dosehearth_mobile/src/platform/secure_local_store.dart';
import 'package:dosehearth_mobile/src/sync/encrypted_offline_outbox.dart';
import 'package:dosehearth_mobile/src/sync/offline_outbox.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('durable outbox preserves sequence and acknowledgements', () async {
    final _MemorySecureStore store = _MemorySecureStore();
    final EncryptedOfflineOutbox outbox = EncryptedOfflineOutbox(store);

    await outbox.append(_event('second', 2));
    await outbox.append(_event('first', 1));

    expect(
      (await outbox.pending()).map((DoseEvent event) => event.eventId),
      <String>['first', 'second'],
    );

    await outbox.acknowledge(<String>['first']);
    expect(
      (await outbox.pending()).map((DoseEvent event) => event.eventId),
      <String>['second'],
    );
  });

  test('durable outbox rejects a duplicate device sequence', () async {
    final EncryptedOfflineOutbox outbox =
        EncryptedOfflineOutbox(_MemorySecureStore());
    await outbox.append(_event('one', 7));

    expect(
      () => outbox.append(_event('two', 7)),
      throwsA(isA<DuplicateOutboxEvent>()),
    );
  });
}

DoseEvent _event(String eventId, int sequence) => DoseEvent(
      eventId: eventId,
      deviceId: 'device-a',
      deviceSequence: sequence,
      occurrenceId: 'occurrence-$sequence',
      resolution: DoseResolution.taken,
      occurredAt: DateTime.utc(2026, 8, 12, 3, sequence),
    );

class _MemorySecureStore implements SecureKeyValueStore {
  final Map<String, String> values = <String, String>{};

  @override
  Future<void> delete(String key) async => values.remove(key);

  @override
  Future<String?> get(String key) async => values[key];

  @override
  Future<List<String>> keys({String prefix = ''}) async => values.keys
      .where((String key) => key.startsWith(prefix))
      .toList(growable: false)
    ..sort();

  @override
  Future<void> put(String key, String value) async {
    values[key] = value;
  }

  @override
  Future<bool> putIfAbsent(String key, String value) async {
    if (values.containsKey(key)) return false;
    values[key] = value;
    return true;
  }
}
