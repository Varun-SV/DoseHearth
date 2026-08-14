import 'model_parsing.dart';

class MobileStockLot {
  const MobileStockLot({
    required this.id,
    required this.medicationId,
    required this.quantity,
    required this.canonicalUnit,
    this.batchNumber,
    this.expiresOn,
    this.acquiredOn,
    this.location,
  });

  factory MobileStockLot.fromJson(Map<String, Object?> json) => MobileStockLot(
        id: requiredText(json, 'id'),
        medicationId: requiredText(json, 'medication_id'),
        quantity: requiredDouble(json, 'quantity'),
        canonicalUnit: requiredText(json, 'canonical_unit'),
        batchNumber: json['batch_number']?.toString(),
        expiresOn: optionalDate(json['expires_on']),
        acquiredOn: optionalDate(json['acquired_on']),
        location: json['location']?.toString(),
      );

  final String id;
  final String medicationId;
  final double quantity;
  final String canonicalUnit;
  final String? batchNumber;
  final DateTime? expiresOn;
  final DateTime? acquiredOn;
  final String? location;

  Map<String, Object?> toJson() => <String, Object?>{
        'id': id,
        'medication_id': medicationId,
        'quantity': quantity,
        'canonical_unit': canonicalUnit,
        'batch_number': batchNumber,
        'expires_on': expiresOn?.toUtc().toIso8601String(),
        'acquired_on': acquiredOn?.toUtc().toIso8601String(),
        'location': location,
      };
}
