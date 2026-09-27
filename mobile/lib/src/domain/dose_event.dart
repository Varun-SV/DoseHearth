enum DoseResolution {
  taken(consumesInventory: true),
  skipped(consumesInventory: false),
  held(consumesInventory: false),
  refused(consumesInventory: false),
  vomited(consumesInventory: false),
  missed(consumesInventory: false),
  other(consumesInventory: false);

  const DoseResolution({required this.consumesInventory});

  final bool consumesInventory;
}

/// Immutable mobile command stored in the encrypted dose outbox.
///
/// Reminder-only actions such as snooze deliberately live in
/// `ReminderInteractionEvent`, never in this resolution enum.
class DoseEvent {
  const DoseEvent({
    required this.eventId,
    required this.deviceId,
    required this.deviceSequence,
    required this.occurrenceId,
    required this.resolution,
    required this.occurredAt,
    this.regimenId = '',
    this.occurrenceKind = 'scheduled',
    this.ruleId,
    this.doseVariantId,
    this.scheduledAt,
    this.expectedRevision = 0,
    this.reason,
    this.sourceActionId,
  });

  factory DoseEvent.fromJson(Map<String, Object?> json) {
    final String resolutionName =
        (json['action'] ?? json['resolution'])?.toString() ?? '';
    return DoseEvent(
      eventId: json['event_id']?.toString() ?? '',
      deviceId: json['device_id'] as String,
      deviceSequence: json['device_sequence'] as int,
      regimenId: json['regimen_id']?.toString() ?? '',
      occurrenceId: json['occurrence_id'] as String,
      occurrenceKind: json['occurrence_kind']?.toString() ?? 'scheduled',
      ruleId: json['rule_id']?.toString(),
      doseVariantId: json['dose_variant_id']?.toString(),
      scheduledAt: json['scheduled_at'] == null
          ? null
          : DateTime.parse(json['scheduled_at'] as String),
      expectedRevision:
          int.tryParse(json['expected_revision']?.toString() ?? '') ?? 0,
      resolution: DoseResolution.values.firstWhere(
        (DoseResolution value) => value.name == resolutionName,
      ),
      occurredAt: DateTime.parse(json['occurred_at'] as String),
      reason: (json['note'] ?? json['reason'])?.toString(),
      sourceActionId: json['source_action_id']?.toString(),
    );
  }

  final String eventId;
  final String deviceId;
  final int deviceSequence;
  final String regimenId;
  final String occurrenceId;
  final String occurrenceKind;
  final String? ruleId;
  final String? doseVariantId;
  final DateTime? scheduledAt;
  final int expectedRevision;
  final DoseResolution resolution;
  final DateTime occurredAt;
  final String? reason;
  final String? sourceActionId;

  String get idempotencyKey => '$deviceId:$deviceSequence';

  Map<String, Object?> toJson() => <String, Object?>{
        'event_id': eventId,
        'device_id': deviceId,
        'device_sequence': deviceSequence,
        'regimen_id': regimenId,
        'occurrence_id': occurrenceId,
        'occurrence_kind': occurrenceKind,
        'rule_id': ruleId,
        'dose_variant_id': doseVariantId,
        'scheduled_at': scheduledAt?.toUtc().toIso8601String(),
        'expected_revision': expectedRevision,
        'action': resolution.name,
        'occurred_at': occurredAt.toUtc().toIso8601String(),
        'note': reason,
        if (sourceActionId != null) 'source_action_id': sourceActionId,
      };

  Map<String, Object?> toApiJson() => <String, Object?>{
        'event_id': eventId,
        'regimen_id': regimenId,
        'occurrence_id': occurrenceId,
        'occurrence_kind': occurrenceKind,
        if (ruleId != null) 'rule_id': ruleId,
        if (doseVariantId != null) 'dose_variant_id': doseVariantId,
        if (scheduledAt != null)
          'scheduled_at': scheduledAt!.toUtc().toIso8601String(),
        'expected_revision': expectedRevision,
        'action': resolution.name,
        'occurred_at': occurredAt.toUtc().toIso8601String(),
        'device_id': deviceId,
        'device_sequence': deviceSequence,
        if (reason != null) 'note': reason,
      };
}
