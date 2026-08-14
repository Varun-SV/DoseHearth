String requiredText(Map<String, Object?> json, String key) {
  final Object? raw = json[key];
  final String value = raw?.toString().trim() ?? '';
  if (value.isEmpty) {
    throw FormatException('Missing or invalid $key.');
  }
  return value;
}

double requiredDouble(Map<String, Object?> json, String key) {
  final double? value = optionalDouble(json[key]);
  if (value == null || !value.isFinite) {
    throw FormatException('Missing or invalid $key.');
  }
  return value;
}

double? optionalDouble(Object? raw) {
  if (raw == null) return null;
  if (raw is num) return raw.toDouble();
  return double.tryParse(raw.toString());
}

DateTime requiredDate(Map<String, Object?> json, String key) {
  final Object? raw = json[key];
  final DateTime? value = raw == null ? null : DateTime.tryParse(raw.toString())?.toUtc();
  if (value == null) {
    throw FormatException('Missing or invalid $key.');
  }
  return value;
}

DateTime? optionalDate(Object? raw) {
  if (raw == null) return null;
  return DateTime.tryParse(raw.toString())?.toUtc();
}

Map<String, Object?> requiredObjectMap(Map<String, Object?> json, String key) {
  final Object? raw = json[key];
  if (raw is! Map<Object?, Object?>) {
    throw FormatException('Missing or invalid $key.');
  }
  return Map<String, Object?>.from(raw);
}

List<Map<String, Object?>> objectList(Object? raw) {
  if (raw is! List<Object?>) return const <Map<String, Object?>>[];
  return raw
      .whereType<Map<Object?, Object?>>()
      .map((Map<Object?, Object?> item) => Map<String, Object?>.from(item))
      .toList(growable: false);
}

List<String> stringList(Object? raw) {
  if (raw is! List<Object?>) return const <String>[];
  return raw.map((Object? item) => item.toString()).toList(growable: false);
}

String formatNumber(double value) {
  if (value == value.roundToDouble()) return value.toInt().toString();
  return value.toString();
}

String formatUtcCalendarDate(DateTime value) {
  final DateTime utc = value.toUtc();
  return '${utc.year.toString().padLeft(4, '0')}-'
      '${utc.month.toString().padLeft(2, '0')}-'
      '${utc.day.toString().padLeft(2, '0')}';
}
