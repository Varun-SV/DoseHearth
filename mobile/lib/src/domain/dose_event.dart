enum DoseResolution {
  taken(consumesInventory: true),
  snoozed(consumesInventory: false),
  skipped(consumesInventory: false),
  held(consumesInventory: false),
  refused(consumesInventory: false),
  vomited(consumesInventory: false);

  const DoseResolution({required this.consumesInventory});

  final bool consumesInventory;
}

class DoseEvent {
  const DoseEvent({
    required this.eventId,
    required this.deviceId,
    required this.deviceSequence,
    required this.occurrenceId,
    required this.resolution,
    required this.occurredAt,
    this.reason,
  });

  final String eventId;
  final String deviceId;
  final int deviceSequence;
  final String occurrenceId;
  final DoseResolution resolution;
  final DateTime occurredAt;
  final String? reason;

  String get idempotencyKey => '$deviceId:$deviceSequence';

  Map<String, Object?> toJson() => <String, Object?>{
        'event_id': eventId,
        'device_id': deviceId,
        'device_sequence': deviceSequence,
        'occurrence_id': occurrenceId,
        'resolution': resolution.name,
        'occurred_at': occurredAt.toUtc().toIso8601String(),
        'reason': reason,
      };
}
