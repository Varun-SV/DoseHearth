import '../domain/dose_event.dart';

class DuplicateOutboxEvent implements Exception {
  const DuplicateOutboxEvent(this.key);

  final String key;

  @override
  String toString() => 'Duplicate outbox idempotency key: $key';
}

/// Behavioral contract for durable encrypted storage used by the real client.
///
/// This in-memory implementation exists only to make synchronization semantics
/// executable during the foundation milestone.
class OfflineOutbox {
  final List<DoseEvent> _pending = <DoseEvent>[];
  final Set<String> _knownKeys = <String>{};

  List<DoseEvent> get pending => List<DoseEvent>.unmodifiable(_pending);

  void append(DoseEvent event) {
    if (!_knownKeys.add(event.idempotencyKey)) {
      throw DuplicateOutboxEvent(event.idempotencyKey);
    }
    _pending.add(event);
    _pending.sort(
      (DoseEvent left, DoseEvent right) =>
          left.deviceSequence.compareTo(right.deviceSequence),
    );
  }

  void acknowledge(Iterable<String> eventIds) {
    final Set<String> acknowledged = eventIds.toSet();
    _pending.removeWhere((DoseEvent event) => acknowledged.contains(event.eventId));
  }
}
