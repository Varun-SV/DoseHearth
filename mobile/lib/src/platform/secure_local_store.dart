import 'package:flutter/services.dart';

/// Minimal encrypted key/value boundary used by durable mobile subsystems.
///
/// Android stores each value as AES-GCM ciphertext in SQLite with the AES key
/// held by Android Keystore. iOS stores AES-GCM-sealed files with the key held
/// by Keychain and excludes the encrypted directory from device backups.
abstract interface class SecureKeyValueStore {
  Future<void> put(String key, String value);

  /// Returns false when the key already exists without replacing its value.
  Future<bool> putIfAbsent(String key, String value);

  Future<String?> get(String key);

  Future<void> delete(String key);

  Future<List<String>> keys({String prefix = ''});
}

class MethodChannelSecureKeyValueStore implements SecureKeyValueStore {
  MethodChannelSecureKeyValueStore({MethodChannel? channel})
      : _channel = channel ?? const MethodChannel(_channelName);

  static const String _channelName = 'in.varunsv.dosehearth/secure_store';
  final MethodChannel _channel;

  @override
  Future<void> put(String key, String value) async {
    await _channel.invokeMethod<void>('put', <String, Object?>{
      'key': key,
      'value': value,
    });
  }

  @override
  Future<bool> putIfAbsent(String key, String value) async {
    return await _channel.invokeMethod<bool>(
          'putIfAbsent',
          <String, Object?>{'key': key, 'value': value},
        ) ??
        false;
  }

  @override
  Future<String?> get(String key) =>
      _channel.invokeMethod<String>('get', <String, Object?>{'key': key});

  @override
  Future<void> delete(String key) async {
    await _channel.invokeMethod<void>('delete', <String, Object?>{'key': key});
  }

  @override
  Future<List<String>> keys({String prefix = ''}) async {
    final List<String>? values = await _channel.invokeListMethod<String>(
      'keys',
      <String, Object?>{'prefix': prefix},
    );
    return List<String>.unmodifiable(values ?? const <String>[]);
  }
}
