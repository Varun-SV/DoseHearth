enum ReminderInteraction { shown, dismissed, snoozed, reAlerted }

extension ReminderInteractionWire on ReminderInteraction {
  String get wireName => switch (this) {
        ReminderInteraction.reAlerted => 're_alerted',
        _ => name,
      };
}

class ReminderInteractionEvent {
  const ReminderInteractionEvent({
    required this.eventId,
    required this.deviceId,
    required this.deviceSequence,
    required this.regimenId,
    required this.occurrenceId,
    required this.scheduledAt,
    required this.expectedRevision,
    required this.interaction,
    required this.occurredAt,
    this.snoozeUntil,
    this.sourceActionId,
  });

  factory ReminderInteractionEvent.fromJson(Map<String, Object?> json) {
    final String wire = json['interaction'] as String;
    return ReminderInteractionEvent(
      eventId: json['event_id'] as String,
      deviceId: json['device_id'] as String,
      deviceSequence: json['device_sequence'] as int,
      regimenId: json['regimen_id'] as String,
      occurrenceId: json['occurrence_id'] as String,
      scheduledAt: DateTime.parse(json['scheduled_at'] as String),
      expectedRevision: json['expected_revision'] as int,
      interaction: ReminderInteraction.values.firstWhere(
        (ReminderInteraction value) => value.wireName == wire,
      ),
      snoozeUntil: json['snooze_until'] == null
          ? null
          : DateTime.parse(json['snooze_until'] as String),
      occurredAt: DateTime.parse(json['occurred_at'] as String),
      sourceActionId: json['source_action_id']?.toString(),
    );
  }

  final String eventId;
  final String deviceId;
  final int deviceSequence;
  final String regimenId;
  final String occurrenceId;
  final DateTime scheduledAt;
  final int expectedRevision;
  final ReminderInteraction interaction;
  final DateTime? snoozeUntil;
  final DateTime occurredAt;
  final String? sourceActionId;

  String get idempotencyKey => '$deviceId:$deviceSequence';

  Map<String, Object?> toJson() => <String, Object?>{
        'event_id': eventId,
        if (sourceActionId != null) 'source_action_id': sourceActionId,
        ...toApiJson(),
      };

  Map<String, Object?> toApiJson() => <String, Object?>{
        'event_id': eventId,
        'regimen_id': regimenId,
        'occurrence_id': occurrenceId,
        'scheduled_at': scheduledAt.toUtc().toIso8601String(),
        'expected_revision': expectedRevision,
        'interaction': interaction.wireName,
        if (snoozeUntil != null)
          'snooze_until': snoozeUntil!.toUtc().toIso8601String(),
        'occurred_at': occurredAt.toUtc().toIso8601String(),
        'device_id': deviceId,
        'device_sequence': deviceSequence,
      };
}
