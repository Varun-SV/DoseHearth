import 'dart:convert';

import '../domain/dose_event.dart';
import '../platform/secure_local_store.dart';
import 'offline_outbox.dart';

/// Durable outbox whose serialized events live behind [SecureKeyValueStore].
///
/// On Android, the backing SQLite rows contain only AES-GCM ciphertext and
/// opaque record keys; the encryption key itself is non-exportable from
/// Android Keystore.
class EncryptedOfflineOutbox {
  EncryptedOfflineOutbox(this._store);

  static const String _prefix = 'outbox/';
  final SecureKeyValueStore _store;

  Future<List<DoseEvent>> pending() async {
    final List<DoseEvent> events = <DoseEvent>[];
    for (final String key in await _store.keys(prefix: _prefix)) {
      final String? encoded = await _store.get(key);
      if (encoded == null) continue;
      final Object? decoded = jsonDecode(encoded);
      if (decoded is! Map<String, Object?>) {
        throw const FormatException('Invalid encrypted outbox record.');
      }
      events.add(DoseEvent.fromJson(decoded));
    }
    events.sort(
      (DoseEvent left, DoseEvent right) =>
          left.deviceSequence.compareTo(right.deviceSequence),
    );
    return List<DoseEvent>.unmodifiable(events);
  }

  Future<void> append(DoseEvent event) async {
    final bool inserted = await _store.putIfAbsent(
      '$_prefix${event.idempotencyKey}',
      jsonEncode(event.toJson()),
    );
    if (!inserted) throw DuplicateOutboxEvent(event.idempotencyKey);
  }

  Future<void> acknowledge(Iterable<String> eventIds) async {
    final Set<String> acknowledged = eventIds.toSet();
    if (acknowledged.isEmpty) return;
    for (final DoseEvent event in await pending()) {
      if (acknowledged.contains(event.eventId)) {
        await _store.delete('$_prefix${event.idempotencyKey}');
      }
    }
  }
}
