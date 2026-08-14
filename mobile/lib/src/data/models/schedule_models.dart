import 'model_parsing.dart';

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
    this.nominalLocal,
    this.timezone,
    this.recordedAction,
    this.recordedAt,
  });

  factory MobileScheduledDose.fromJson(Map<String, Object?> json) => MobileScheduledDose(
        occurrenceId: requiredText(json, 'occurrence_id'),
        regimenId: requiredText(json, 'regimen_id'),
        profileId: requiredText(json, 'profile_id'),
        profileName: requiredText(json, 'profile_name'),
        medicationId: requiredText(json, 'medication_id'),
        medicationWording: requiredText(json, 'medication_wording'),
        scheduledAt: requiredDate(json, 'scheduled_at'),
        doseQuantity: requiredDouble(json, 'dose_quantity'),
        doseUnit: requiredText(json, 'dose_unit'),
        status: requiredText(json, 'status'),
        nominalLocal: json['nominal_local']?.toString(),
        timezone: json['timezone']?.toString(),
        recordedAction: json['recorded_action']?.toString(),
        recordedAt: optionalDate(json['recorded_at']),
      );

  final String occurrenceId;
  final String regimenId;
  final String profileId;
  final String profileName;
  final String medicationId;
  final String medicationWording;
  final DateTime scheduledAt;
  final double doseQuantity;
  final String doseUnit;
  final String status;
  final String? nominalLocal;
  final String? timezone;
  final String? recordedAction;
  final DateTime? recordedAt;

  bool get needsAttention => status == 'overdue' || status == 'missed';
  bool get recorded => const <String>{'taken', 'skipped', 'refused', 'missed'}.contains(status);
  bool get pending => const <String>{'upcoming', 'due', 'overdue'}.contains(status);

  Map<String, Object?> toJson() => <String, Object?>{
        'occurrence_id': occurrenceId,
        'regimen_id': regimenId,
        'profile_id': profileId,
        'profile_name': profileName,
        'medication_id': medicationId,
        'medication_wording': medicationWording,
        'scheduled_at': scheduledAt.toUtc().toIso8601String(),
        'nominal_local': nominalLocal,
        'dose_quantity': doseQuantity,
        'dose_unit': doseUnit,
        'status': status,
        'timezone': timezone,
        'recorded_action': recordedAction,
        'recorded_at': recordedAt?.toUtc().toIso8601String(),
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
    this.note,
  });

  factory MobileDoseRecord.fromJson(Map<String, Object?> json) => MobileDoseRecord(
        id: requiredText(json, 'id'),
        regimenId: requiredText(json, 'regimen_id'),
        profileId: requiredText(json, 'profile_id'),
        occurrenceId: requiredText(json, 'occurrence_id'),
        action: requiredText(json, 'action'),
        occurredAt: requiredDate(json, 'occurred_at'),
        recordedAt: requiredDate(json, 'recorded_at'),
        note: json['note']?.toString(),
      );

  final String id;
  final String regimenId;
  final String profileId;
  final String occurrenceId;
  final String action;
  final DateTime occurredAt;
  final DateTime recordedAt;
  final String? note;

  Map<String, Object?> toJson() => <String, Object?>{
        'id': id,
        'regimen_id': regimenId,
        'profile_id': profileId,
        'occurrence_id': occurrenceId,
        'action': action,
        'occurred_at': occurredAt.toUtc().toIso8601String(),
        'recorded_at': recordedAt.toUtc().toIso8601String(),
        'note': note,
      };
}
