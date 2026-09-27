import 'model_parsing.dart';

class MobileReminderPolicy {
  const MobileReminderPolicy({
    this.enabled = true,
    this.dueGraceMinutes = 60,
    this.reAlertIntervalMinutes = 15,
    this.maxReAlerts = 2,
    this.escalationAfterMinutes = 90,
    this.channels = const <String>['in_app'],
  });

  factory MobileReminderPolicy.fromJson(Map<String, Object?> json) =>
      MobileReminderPolicy(
        enabled: json['enabled'] != false,
        dueGraceMinutes:
            int.tryParse(json['due_grace_minutes']?.toString() ?? '') ?? 60,
        reAlertIntervalMinutes:
            int.tryParse(json['re_alert_interval_minutes']?.toString() ?? '') ??
                15,
        maxReAlerts:
            int.tryParse(json['max_re_alerts']?.toString() ?? '') ?? 2,
        escalationAfterMinutes:
            int.tryParse(json['escalation_after_minutes']?.toString() ?? '') ??
                90,
        channels: json['channels'] is List<Object?>
            ? (json['channels'] as List<Object?>)
                .map((Object? item) => item.toString())
                .toList(growable: false)
            : const <String>['in_app'],
      );

  final bool enabled;
  final int dueGraceMinutes;
  final int reAlertIntervalMinutes;
  final int maxReAlerts;
  final int escalationAfterMinutes;
  final List<String> channels;

  Map<String, Object?> toJson() => <String, Object?>{
        'enabled': enabled,
        'due_grace_minutes': dueGraceMinutes,
        're_alert_interval_minutes': reAlertIntervalMinutes,
        'max_re_alerts': maxReAlerts,
        'escalation_after_minutes': escalationAfterMinutes,
        'channels': channels,
      };
}

class MobileScheduledDose {
  const MobileScheduledDose({
    required this.occurrenceId,
    required this.regimenId,
    required this.profileId,
    required this.profileName,
    required this.medicationId,
    required this.medicationWording,
    required this.scheduledAt,
    required this.doseQuantity,
    required this.doseUnit,
    required this.status,
    this.ruleId = '',
    this.doseVariantId = '',
    this.doseVariantLabel = 'Dose',
    this.nominalLocal,
    this.nominalSlot,
    this.timezone,
    this.prescribedQuantity,
    this.prescribedUnit,
    this.inventoryQuantity,
    this.inventoryUnit,
    this.recordedAction,
    this.recordedAt,
    this.resolutionRevision = 0,
    this.reminderRevision = 0,
    this.reminderStatus = 'pending',
    this.reminderReAlertCount = 0,
    this.reminderNextAlertAt,
    this.inventoryStatus = 'not_required',
    this.reminderPolicy = const MobileReminderPolicy(),
  });

  factory MobileScheduledDose.fromJson(Map<String, Object?> json) {
    final double quantity = requiredDouble(json, 'dose_quantity');
    final String unit = requiredText(json, 'dose_unit');
    final Object? rawPolicy = json['reminder_policy'];
    return MobileScheduledDose(
      occurrenceId: requiredText(json, 'occurrence_id'),
      ruleId: json['rule_id']?.toString() ?? '',
      doseVariantId: json['dose_variant_id']?.toString() ?? '',
      doseVariantLabel: json['dose_variant_label']?.toString() ?? 'Dose',
      regimenId: requiredText(json, 'regimen_id'),
      profileId: requiredText(json, 'profile_id'),
      profileName: requiredText(json, 'profile_name'),
      medicationId: requiredText(json, 'medication_id'),
      medicationWording: requiredText(json, 'medication_wording'),
      scheduledAt: requiredDate(json, 'scheduled_at'),
      doseQuantity: quantity,
      doseUnit: unit,
      prescribedQuantity:
          optionalDouble(json['prescribed_quantity']) ?? quantity,
      prescribedUnit: json['prescribed_unit']?.toString() ?? unit,
      inventoryQuantity:
          optionalDouble(json['inventory_quantity']) ?? quantity,
      inventoryUnit: json['inventory_unit']?.toString() ?? unit,
      status: requiredText(json, 'status'),
      nominalLocal: json['nominal_local']?.toString(),
      nominalSlot: json['nominal_slot']?.toString(),
      timezone: json['timezone']?.toString(),
      recordedAction: json['recorded_action']?.toString(),
      recordedAt: optionalDate(json['recorded_at']),
      resolutionRevision:
          int.tryParse(json['resolution_revision']?.toString() ?? '') ?? 0,
      reminderRevision:
          int.tryParse(json['reminder_revision']?.toString() ?? '') ?? 0,
      reminderStatus: json['reminder_status']?.toString() ?? 'pending',
      reminderReAlertCount:
          int.tryParse(json['reminder_re_alert_count']?.toString() ?? '') ?? 0,
      reminderNextAlertAt: optionalDate(json['reminder_next_alert_at']),
      inventoryStatus:
          json['inventory_status']?.toString() ?? 'not_required',
      reminderPolicy: rawPolicy is Map<Object?, Object?>
          ? MobileReminderPolicy.fromJson(Map<String, Object?>.from(rawPolicy))
          : const MobileReminderPolicy(),
    );
  }

  final String occurrenceId;
  final String ruleId;
  final String doseVariantId;
  final String doseVariantLabel;
  final String regimenId;
  final String profileId;
  final String profileName;
  final String medicationId;
  final String medicationWording;
  final DateTime scheduledAt;
  final double doseQuantity;
  final String doseUnit;
  final double? prescribedQuantity;
  final String? prescribedUnit;
  final double? inventoryQuantity;
  final String? inventoryUnit;
  final String status;
  final String? nominalLocal;
  final String? nominalSlot;
  final String? timezone;
  final String? recordedAction;
  final DateTime? recordedAt;
  final int resolutionRevision;
  final int reminderRevision;
  final String reminderStatus;
  final int reminderReAlertCount;
  final DateTime? reminderNextAlertAt;
  final String inventoryStatus;
  final MobileReminderPolicy reminderPolicy;

  bool get needsAttention => status == 'overdue' || status == 'missed';
  bool get recorded => const <String>{
        'taken',
        'skipped',
        'refused',
        'held',
        'vomited',
        'missed',
        'other',
      }.contains(status);
  bool get pending => const <String>{'upcoming', 'due', 'overdue'}.contains(status);
  bool get canSnooze => status == 'due' || status == 'overdue';

  Map<String, Object?> toJson() => <String, Object?>{
        'occurrence_id': occurrenceId,
        'rule_id': ruleId,
        'dose_variant_id': doseVariantId,
        'dose_variant_label': doseVariantLabel,
        'regimen_id': regimenId,
        'profile_id': profileId,
        'profile_name': profileName,
        'medication_id': medicationId,
        'medication_wording': medicationWording,
        'scheduled_at': scheduledAt.toUtc().toIso8601String(),
        'nominal_local': nominalLocal,
        'nominal_slot': nominalSlot,
        'dose_quantity': doseQuantity,
        'dose_unit': doseUnit,
        'prescribed_quantity': prescribedQuantity,
        'prescribed_unit': prescribedUnit,
        'inventory_quantity': inventoryQuantity,
        'inventory_unit': inventoryUnit,
        'status': status,
        'timezone': timezone,
        'recorded_action': recordedAction,
        'recorded_at': recordedAt?.toUtc().toIso8601String(),
        'resolution_revision': resolutionRevision,
        'reminder_revision': reminderRevision,
        'reminder_status': reminderStatus,
        'reminder_re_alert_count': reminderReAlertCount,
        'reminder_next_alert_at':
            reminderNextAlertAt?.toUtc().toIso8601String(),
        'inventory_status': inventoryStatus,
        'reminder_policy': reminderPolicy.toJson(),
      };
}

class MobileDoseRecord {
  const MobileDoseRecord({
    required this.id,
    required this.regimenId,
    required this.profileId,
    required this.occurrenceId,
    required this.action,
    required this.occurredAt,
    required this.recordedAt,
    this.occurrenceKind = 'scheduled',
    this.ruleId = '',
    this.doseVariantId = '',
    this.scheduledAt,
    this.nominalSlot,
    this.revision = 1,
    this.inventoryStatus = 'not_required',
    this.current = true,
    this.note,
  });

  factory MobileDoseRecord.fromJson(Map<String, Object?> json) => MobileDoseRecord(
        id: requiredText(json, 'id'),
        regimenId: requiredText(json, 'regimen_id'),
        profileId: requiredText(json, 'profile_id'),
        occurrenceId: requiredText(json, 'occurrence_id'),
        occurrenceKind: json['occurrence_kind']?.toString() ?? 'scheduled',
        ruleId: json['rule_id']?.toString() ?? '',
        doseVariantId: json['dose_variant_id']?.toString() ?? '',
        scheduledAt: optionalDate(json['scheduled_at']),
        nominalSlot: json['nominal_slot']?.toString(),
        action: requiredText(json, 'action'),
        revision: int.tryParse(json['revision']?.toString() ?? '') ?? 1,
        occurredAt: requiredDate(json, 'occurred_at'),
        recordedAt: requiredDate(json, 'recorded_at'),
        inventoryStatus:
            json['inventory_status']?.toString() ?? 'not_required',
        current: json['current'] != false,
        note: json['note']?.toString(),
      );

  final String id;
  final String regimenId;
  final String profileId;
  final String occurrenceId;
  final String occurrenceKind;
  final String ruleId;
  final String doseVariantId;
  final DateTime? scheduledAt;
  final String? nominalSlot;
  final String action;
  final int revision;
  final DateTime occurredAt;
  final DateTime recordedAt;
  final String inventoryStatus;
  final bool current;
  final String? note;

  Map<String, Object?> toJson() => <String, Object?>{
        'id': id,
        'regimen_id': regimenId,
        'profile_id': profileId,
        'occurrence_id': occurrenceId,
        'occurrence_kind': occurrenceKind,
        'rule_id': ruleId,
        'dose_variant_id': doseVariantId,
        'scheduled_at': scheduledAt?.toUtc().toIso8601String(),
        'nominal_slot': nominalSlot,
        'action': action,
        'revision': revision,
        'occurred_at': occurredAt.toUtc().toIso8601String(),
        'recorded_at': recordedAt.toUtc().toIso8601String(),
        'inventory_status': inventoryStatus,
        'current': current,
        'note': note,
      };
}

class MobileCaregiverAlert {
  const MobileCaregiverAlert({
    required this.id,
    required this.occurrenceId,
    required this.regimenId,
    required this.profileId,
    required this.profileName,
    required this.medicationWording,
    required this.scheduledAt,
    required this.status,
    required this.reason,
    required this.createdAt,
    required this.updatedAt,
    this.acknowledgedAt,
    this.resolvedAt,
  });

  factory MobileCaregiverAlert.fromJson(Map<String, Object?> json) =>
      MobileCaregiverAlert(
        id: requiredText(json, 'id'),
        occurrenceId: requiredText(json, 'occurrence_id'),
        regimenId: requiredText(json, 'regimen_id'),
        profileId: requiredText(json, 'profile_id'),
        profileName: requiredText(json, 'profile_name'),
        medicationWording: requiredText(json, 'medication_wording'),
        scheduledAt: requiredDate(json, 'scheduled_at'),
        status: requiredText(json, 'status'),
        reason: requiredText(json, 'reason'),
        acknowledgedAt: optionalDate(json['acknowledged_at']),
        resolvedAt: optionalDate(json['resolved_at']),
        createdAt: requiredDate(json, 'created_at'),
        updatedAt: requiredDate(json, 'updated_at'),
      );

  final String id;
  final String occurrenceId;
  final String regimenId;
  final String profileId;
  final String profileName;
  final String medicationWording;
  final DateTime scheduledAt;
  final String status;
  final String reason;
  final DateTime? acknowledgedAt;
  final DateTime? resolvedAt;
  final DateTime createdAt;
  final DateTime updatedAt;

  Map<String, Object?> toJson() => <String, Object?>{
        'id': id,
        'occurrence_id': occurrenceId,
        'regimen_id': regimenId,
        'profile_id': profileId,
        'profile_name': profileName,
        'medication_wording': medicationWording,
        'scheduled_at': scheduledAt.toUtc().toIso8601String(),
        'status': status,
        'reason': reason,
        'acknowledged_at': acknowledgedAt?.toUtc().toIso8601String(),
        'resolved_at': resolvedAt?.toUtc().toIso8601String(),
        'created_at': createdAt.toUtc().toIso8601String(),
        'updated_at': updatedAt.toUtc().toIso8601String(),
      };
}
