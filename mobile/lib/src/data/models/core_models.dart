// Administrative records returned by the user's self-hosted DoseHearth server.
// These models display stored data only; they do not calculate or recommend treatment.
import 'model_parsing.dart';

class MobileProfile {
  const MobileProfile({required this.id, required this.displayName, required this.profileType, this.timezone, this.locale, this.archivedAt});
  factory MobileProfile.fromJson(Map<String, Object?> json) => MobileProfile(id: requiredText(json, 'id'), displayName: requiredText(json, 'display_name'), profileType: requiredText(json, 'profile_type'), timezone: json['timezone']?.toString(), locale: json['locale']?.toString(), archivedAt: optionalDate(json['archived_at']));
  final String id;
  final String displayName;
  final String profileType;
  final String? timezone;
  final String? locale;
  final DateTime? archivedAt;
  bool get isPet => profileType == 'pet';
  bool get isArchived => archivedAt != null;
  Map<String, Object?> toJson() => <String, Object?>{'id': id, 'display_name': displayName, 'profile_type': profileType, 'timezone': timezone, 'locale': locale, if (archivedAt != null) 'archived_at': archivedAt!.toUtc().toIso8601String()};
}

class MobileMedication {
  const MobileMedication({required this.id, required this.exactWording, required this.canonicalUnit, this.activeIngredient, this.strengthValue, this.strengthUnit, this.doseForm});
  factory MobileMedication.fromJson(Map<String, Object?> json) => MobileMedication(id: requiredText(json, 'id'), exactWording: requiredText(json, 'exact_wording'), canonicalUnit: requiredText(json, 'canonical_unit'), activeIngredient: json['active_ingredient']?.toString(), strengthValue: optionalDouble(json['strength_value']), strengthUnit: json['strength_unit']?.toString(), doseForm: json['dose_form']?.toString());
  final String id;
  final String exactWording;
  final String canonicalUnit;
  final String? activeIngredient;
  final double? strengthValue;
  final String? strengthUnit;
  final String? doseForm;
  Map<String, Object?> toJson() => <String, Object?>{'id': id, 'exact_wording': exactWording, 'canonical_unit': canonicalUnit, 'active_ingredient': activeIngredient, 'strength_value': strengthValue, 'strength_unit': strengthUnit, 'dose_form': doseForm};
}

class MobileRegimen {
  const MobileRegimen({required this.id, required this.profileId, required this.medicationId, required this.medicationWording, required this.status, required this.scheduleRule, required this.doseQuantity, required this.doseUnit, required this.homeTimezone, required this.timezoneBehavior, this.instructionsAsWritten, this.startAt, this.endAt});
  factory MobileRegimen.fromJson(Map<String, Object?> json) => MobileRegimen(id: requiredText(json, 'id'), profileId: requiredText(json, 'profile_id'), medicationId: requiredText(json, 'medication_id'), medicationWording: requiredText(json, 'medication_wording'), status: requiredText(json, 'status'), scheduleRule: requiredObjectMap(json, 'schedule_rule'), doseQuantity: requiredDouble(json, 'dose_quantity'), doseUnit: requiredText(json, 'dose_unit'), homeTimezone: requiredText(json, 'home_timezone'), timezoneBehavior: requiredText(json, 'timezone_behavior'), instructionsAsWritten: json['instructions_as_written']?.toString(), startAt: requiredDate(json, 'start_at'), endAt: optionalDate(json['end_at']));
  final String id;
  final String profileId;
  final String medicationId;
  final String medicationWording;
  final String status;
  final Map<String, Object?> scheduleRule;
  final double doseQuantity;
  final String doseUnit;
  final String homeTimezone;
  final String timezoneBehavior;
  final String? instructionsAsWritten;
  final DateTime? startAt;
  final DateTime? endAt;
  String get scheduleSummary {
    final String kind = scheduleRule['kind']?.toString() ?? 'schedule';
    if (kind == 'fixed') {
      final Object? raw = scheduleRule['local_times'];
      final List<String> times = raw is List<Object?> ? raw.map((Object? item) => item.toString()).toList(growable: false) : const <String>[];
      return times.isEmpty ? 'Fixed schedule' : times.join(', ');
    }
    if (kind == 'interval') return 'Every ${formatNumber(optionalDouble(scheduleRule['every_hours']) ?? 0)} hours';
    if (kind == 'prn') return 'As needed';
    return 'Scheduled';
  }
  Map<String, Object?> toJson() => <String, Object?>{'id': id, 'profile_id': profileId, 'medication_id': medicationId, 'medication_wording': medicationWording, 'status': status, 'schedule_rule': scheduleRule, 'dose_quantity': doseQuantity, 'dose_unit': doseUnit, 'home_timezone': homeTimezone, 'timezone_behavior': timezoneBehavior, 'instructions_as_written': instructionsAsWritten, 'start_at': startAt?.toUtc().toIso8601String(), 'end_at': endAt?.toUtc().toIso8601String()};
}
