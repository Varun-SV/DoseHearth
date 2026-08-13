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
      );

  final String householdId;
  final DateTime syncedAt;
  final List<MobileProfile> profiles;
  final List<MobileMedication> medications;
  final List<MobileRegimen> regimens;
  final List<MobileScheduledDose> today;
  final List<MobileDoseRecord> doseHistory;
  final List<MobileStockLot> stockLots;

  MobileSnapshot forProfile(String profileId) {
    final List<MobileRegimen> scopedRegimens =
        regimens.where((MobileRegimen item) => item.profileId == profileId).toList(growable: false);
    final Set<String> medicationIds = scopedRegimens.map((MobileRegimen item) => item.medicationId).toSet()
      ..addAll(
        today
            .where((MobileScheduledDose item) => item.profileId == profileId)
            .map((MobileScheduledDose item) => item.medicationId),
      );
    return MobileSnapshot(
      householdId: householdId,
      syncedAt: syncedAt,
      profiles: profiles.where((MobileProfile item) => item.id == profileId).toList(growable: false),
      medications: medications.where((MobileMedication item) => medicationIds.contains(item.id)).toList(growable: false),
      regimens: scopedRegimens,
      today: today.where((MobileScheduledDose item) => item.profileId == profileId).toList(growable: false),
      doseHistory: doseHistory.where((MobileDoseRecord item) => item.profileId == profileId).toList(growable: false),
      stockLots: stockLots.where((MobileStockLot item) => medicationIds.contains(item.medicationId)).toList(growable: false),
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
      };

  String encode() => jsonEncode(toJson());

  static MobileSnapshot decode(String value) {
    final Object? decoded = jsonDecode(value);
    if (decoded is! Map<Object?, Object?>) throw const FormatException('Invalid mobile snapshot.');
    return MobileSnapshot.fromJson(Map<String, Object?>.from(decoded));
  }

  static MobileSnapshot merge(Iterable<MobileSnapshot> snapshots) {
    // Cache writes for delegated profiles are sequential, so a partial write
    // can leave copies from different sync generations. Sort oldest -> newest
    // because _dedupe intentionally lets the last copy win for each record id.
    final List<MobileSnapshot> values = snapshots.toList()
      ..sort((MobileSnapshot left, MobileSnapshot right) => left.syncedAt.compareTo(right.syncedAt));
    if (values.isEmpty) {
      return MobileSnapshot(
        householdId: '',
        syncedAt: DateTime.fromMillisecondsSinceEpoch(0, isUtc: true),
        profiles: const <MobileProfile>[],
        medications: const <MobileMedication>[],
        regimens: const <MobileRegimen>[],
        today: const <MobileScheduledDose>[],
        doseHistory: const <MobileDoseRecord>[],
        stockLots: const <MobileStockLot>[],
      );
    }
    final DateTime syncedAt = values.last.syncedAt;
    return MobileSnapshot(
      householdId: values.last.householdId,
      syncedAt: syncedAt,
      profiles: _dedupe(values.expand((MobileSnapshot item) => item.profiles), (MobileProfile item) => item.id),
      medications: _dedupe(values.expand((MobileSnapshot item) => item.medications), (MobileMedication item) => item.id),
      regimens: _dedupe(values.expand((MobileSnapshot item) => item.regimens), (MobileRegimen item) => item.id),
      today: _dedupe(values.expand((MobileSnapshot item) => item.today), (MobileScheduledDose item) => item.occurrenceId),
      doseHistory: _dedupe(values.expand((MobileSnapshot item) => item.doseHistory), (MobileDoseRecord item) => item.id),
      stockLots: _dedupe(values.expand((MobileSnapshot item) => item.stockLots), (MobileStockLot item) => item.id),
    );
  }
}

List<T> _dedupe<T>(Iterable<T> values, String Function(T item) keyOf) {
  final Map<String, T> keyed = <String, T>{};
  for (final T value in values) keyed[keyOf(value)] = value;
  return List<T>.unmodifiable(keyed.values);
}
