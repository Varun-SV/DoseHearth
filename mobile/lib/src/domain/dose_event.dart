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

  factory DoseEvent.fromJson(Map<String, Object?> json) {
    final String resolutionName = json['resolution'] as String;
    return DoseEvent(
      eventId: json['event_id'] as String,
      deviceId: json['device_id'] as String,
      deviceSequence: json['device_sequence'] as int,
      occurrenceId: json['occurrence_id'] as String,
      resolution: DoseResolution.values.firstWhere(
        (DoseResolution value) => value.name == resolutionName,
      ),
      occurredAt: DateTime.parse(json['occurred_at'] as String),
      reason: json['reason'] as String?,
    );
  }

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
