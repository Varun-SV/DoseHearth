import 'dart:convert';

import '../platform/secure_local_store.dart';

class InsecureTransportConsentStore {
  InsecureTransportConsentStore(this._store);

  static const String _key = 'transport.insecure-http-consents.v1';
  final SecureKeyValueStore _store;

  Future<bool> contains(String serverUrl) async =>
      (await _load()).contains(serverUrl);

  Future<void> approve(String serverUrl) async {
    final Set<String> values = (await _load())..add(serverUrl);
    final List<String> ordered = values.toList()..sort();
    await _store.put(_key, jsonEncode(ordered));
  }

  Future<void> revoke(String serverUrl) async {
    final Set<String> values = (await _load())..remove(serverUrl);
    await _store.put(_key, jsonEncode(values.toList()..sort()));
  }

  Future<Set<String>> _load() async {
    final String? encoded = await _store.get(_key);
    if (encoded == null || encoded.isEmpty) return <String>{};
    try {
      final Object? decoded = jsonDecode(encoded);
      if (decoded is! List<Object?>) return <String>{};
      return decoded.map((Object? item) => item.toString()).toSet();
    } on FormatException {
      return <String>{};
    }
  }
}
