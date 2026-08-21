import 'dart:convert';

import 'core_models.dart';
import 'inventory_models.dart';
import 'model_parsing.dart';
import 'schedule_models.dart';

class MobileSnapshot {
  const MobileSnapshot({
    required this.householdId,
    required this.syncedAt,
    required this.profiles,
    required this.medications,
    required this.regimens,
    required this.today,
    required this.doseHistory,
    required this.stockLots,
    this.caregiverInbox = const <MobileCaregiverAlert>[],
    this.todayUnavailableReason,
  });

  factory MobileSnapshot.fromJson(Map<String, Object?> json) => MobileSnapshot(
        householdId: requiredText(json, 'household_id'),
        syncedAt: requiredDate(json, 'synced_at'),
        profiles: objectList(json['profiles']).map(MobileProfile.fromJson).toList(growable: false),
        medications: objectList(json['medications']).map(MobileMedication.fromJson).toList(growable: false),
        regimens: objectList(json['regimens']).map(MobileRegimen.fromJson).toList(growable: false),
        today: objectList(json['today']).map(MobileScheduledDose.fromJson).toList(growable: false),
        doseHistory: objectList(json['dose_history']).map(MobileDoseRecord.fromJson).toList(growable: false),
        stockLots: objectList(json['stock_lots']).map(MobileStockLot.fromJson).toList(growable: false),
        caregiverInbox: objectList(json['caregiver_inbox'])
            .map(MobileCaregiverAlert.fromJson)
            .toList(growable: false),
        todayUnavailableReason: json['today_unavailable_reason']?.toString(),
      );

  final String householdId;
  final DateTime syncedAt;
  final List<MobileProfile> profiles;
  final List<MobileMedication> medications;
  final List<MobileRegimen> regimens;
  final List<MobileScheduledDose> today;
  final List<MobileDoseRecord> doseHistory;
  final List<MobileStockLot> stockLots;
  final List<MobileCaregiverAlert> caregiverInbox;
  final String? todayUnavailableReason;

  MobileSnapshot forProfile(String profileId) => forProfiles(<String>{profileId});

  MobileSnapshot forProfiles(Set<String> profileIds) {
    final List<MobileRegimen> scopedRegimens = regimens
        .where((MobileRegimen item) => profileIds.contains(item.profileId))
        .toList(growable: false);
    final Set<String> medicationIds = scopedRegimens
        .map((MobileRegimen item) => item.medicationId)
        .toSet()
      ..addAll(
        today
            .where((MobileScheduledDose item) => profileIds.contains(item.profileId))
            .map((MobileScheduledDose item) => item.medicationId),
      );
    return MobileSnapshot(
      householdId: householdId,
      syncedAt: syncedAt,
      profiles: profiles
          .where((MobileProfile item) => profileIds.contains(item.id))
          .toList(growable: false),
      medications: medications
          .where((MobileMedication item) => medicationIds.contains(item.id))
          .toList(growable: false),
      regimens: scopedRegimens,
      today: today
          .where((MobileScheduledDose item) => profileIds.contains(item.profileId))
          .toList(growable: false),
      doseHistory: doseHistory
          .where((MobileDoseRecord item) => profileIds.contains(item.profileId))
          .toList(growable: false),
      stockLots: stockLots
          .where((MobileStockLot item) => medicationIds.contains(item.medicationId))
          .toList(growable: false),
      caregiverInbox: caregiverInbox
          .where((MobileCaregiverAlert item) => profileIds.contains(item.profileId))
          .toList(growable: false),
      todayUnavailableReason: todayUnavailableReason,
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
        'household_id': householdId,
        'synced_at': syncedAt.toUtc().toIso8601String(),
        'profiles': profiles.map((MobileProfile item) => item.toJson()).toList(growable: false),
        'medications': medications.map((MobileMedication item) => item.toJson()).toList(growable: false),
        'regimens': regimens.map((MobileRegimen item) => item.toJson()).toList(growable: false),
        'today': today.map((MobileScheduledDose item) => item.toJson()).toList(growable: false),
        'dose_history': doseHistory.map((MobileDoseRecord item) => item.toJson()).toList(growable: false),
        'stock_lots': stockLots.map((MobileStockLot item) => item.toJson()).toList(growable: false),
        'caregiver_inbox': caregiverInbox
            .map((MobileCaregiverAlert item) => item.toJson())
            .toList(growable: false),
        if (todayUnavailableReason != null)
          'today_unavailable_reason': todayUnavailableReason,
      };

  String encode() => jsonEncode(toJson());

  static MobileSnapshot decode(String value) {
    final Object? decoded = jsonDecode(value);
    if (decoded is! Map<Object?, Object?>) throw const FormatException('Invalid mobile snapshot.');
    return MobileSnapshot.fromJson(Map<String, Object?>.from(decoded));
  }
}
