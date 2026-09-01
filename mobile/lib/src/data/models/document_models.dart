import 'model_parsing.dart';

class MobileDocumentRecord {
  const MobileDocumentRecord({
    required this.id,
    required this.profileId,
    required this.documentType,
    required this.status,
    required this.originalFilename,
    required this.mediaType,
    required this.sha256,
    required this.sizeBytes,
    required this.createdAt,
    this.locale,
  });

  factory MobileDocumentRecord.fromJson(Map<String, Object?> json) =>
      MobileDocumentRecord(
        id: requiredText(json, 'id'),
        profileId: requiredText(json, 'profile_id'),
        documentType: requiredText(json, 'document_type'),
        status: requiredText(json, 'status'),
        originalFilename: requiredText(json, 'original_filename'),
        mediaType: requiredText(json, 'media_type'),
        sha256: requiredText(json, 'sha256'),
        sizeBytes: int.tryParse(json['size_bytes']?.toString() ?? '') ?? 0,
        createdAt: requiredDate(json, 'created_at'),
        locale: json['locale']?.toString(),
      );

  final String id;
  final String profileId;
  final String documentType;
  final String status;
  final String originalFilename;
  final String mediaType;
  final String sha256;
  final int sizeBytes;
  final DateTime createdAt;
  final String? locale;
}
