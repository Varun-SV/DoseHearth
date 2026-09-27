import 'dart:convert';

import '../domain/reminder_interaction.dart';
import '../platform/secure_local_store.dart';
import 'offline_outbox.dart';

class EncryptedReminderOutbox {
  EncryptedReminderOutbox(this._store);

  static const String _prefix = 'reminder-outbox/';
  final SecureKeyValueStore _store;

  Future<List<ReminderInteractionEvent>> pending() async {
    final List<ReminderInteractionEvent> events = <ReminderInteractionEvent>[];
    for (final String key in await _store.keys(prefix: _prefix)) {
      final String? encoded = await _store.get(key);
      if (encoded == null) continue;
      final Object? decoded = jsonDecode(encoded);
      if (decoded is! Map<String, Object?>) {
        throw const FormatException('Invalid encrypted reminder outbox record.');
      }
      events.add(ReminderInteractionEvent.fromJson(decoded));
    }
    events.sort(
      (ReminderInteractionEvent left, ReminderInteractionEvent right) =>
          left.deviceSequence.compareTo(right.deviceSequence),
    );
    return List<ReminderInteractionEvent>.unmodifiable(events);
  }

  Future<void> append(ReminderInteractionEvent event) async {
    final bool inserted = await _store.putIfAbsent(
      '$_prefix${event.idempotencyKey}',
      jsonEncode(event.toJson()),
    );
    if (!inserted) throw DuplicateOutboxEvent(event.idempotencyKey);
  }

  Future<void> acknowledge(Iterable<String> eventIds) async {
    final Set<String> acknowledged = eventIds.toSet();
    if (acknowledged.isEmpty) return;
    for (final ReminderInteractionEvent event in await pending()) {
      if (acknowledged.contains(event.eventId)) {
        await _store.delete('$_prefix${event.idempotencyKey}');
      }
    }
  }
}
