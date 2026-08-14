import 'dart:async';
import 'dart:convert';
import 'dart:io';

import '../auth/auth_api.dart';
import 'mobile_models.dart';

abstract interface class DoseHearthDataApi {
  Future<int> dataRevision(String accessToken);
  Future<List<MobileProfile>> profiles(String accessToken);
  Future<List<MobileMedication>> medications(String accessToken);
  Future<List<MobileRegimen>> regimens(String accessToken);
  Future<List<MobileScheduledDose>> today(String accessToken);
  Future<List<MobileDoseRecord>> doseHistory(String accessToken);
  Future<List<MobileStockLot>> stockLots(String accessToken);
}

typedef DoseHearthDataApiFactory = DoseHearthDataApi Function(String serverUrl);

class IoDoseHearthDataApi implements DoseHearthDataApi {
  IoDoseHearthDataApi(
    String serverUrl, {
    HttpClient? httpClient,
    Duration requestTimeout = const Duration(seconds: 15),
  })  : _serverUrl = normalizeDoseHearthServerUrl(serverUrl),
        _httpClient = httpClient,
        _requestTimeout = requestTimeout;

  final String _serverUrl;
  final HttpClient? _httpClient;
  final Duration _requestTimeout;

  @override
  Future<int> dataRevision(String accessToken) async {
    final Object? decoded = await _get('/api/v1/mobile/data-revision', accessToken);
    if (decoded is! Map<Object?, Object?>) {
      throw const AuthApiNetworkException('DoseHearth returned an invalid data revision.');
    }
    final int? revision = int.tryParse(decoded['revision']?.toString() ?? '');
    if (revision == null || revision < 0) {
      throw const AuthApiNetworkException('DoseHearth returned an invalid data revision.');
    }
    return revision;
  }

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async =>
      (await _getList('/api/v1/profiles?include_archived=true', accessToken))
          .map(MobileProfile.fromJson)
          .toList(growable: false);

  @override
  Future<List<MobileMedication>> medications(String accessToken) async =>
      (await _getList('/api/v1/medications', accessToken))
          .map(MobileMedication.fromJson)
          .toList(growable: false);

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async =>
      (await _getList('/api/v1/regimens?include_stopped=true', accessToken))
          .map(MobileRegimen.fromJson)
          .toList(growable: false);

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async =>
      (await _getList(
        '/api/v1/schedule/today?omit_unresolved_travel_local=true',
        accessToken,
      ))
          .map(MobileScheduledDose.fromJson)
          .toList(growable: false);

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async =>
      (await _getList('/api/v1/doses?limit=100', accessToken))
          .map(MobileDoseRecord.fromJson)
          .toList(growable: false);

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async =>
      (await _getList('/api/v1/inventory/lots', accessToken))
          .map(MobileStockLot.fromJson)
          .toList(growable: false);

  Future<List<Map<String, Object?>>> _getList(String path, String accessToken) async {
    final Object? decoded = await _get(path, accessToken);
    if (decoded is! List<Object?>) {
      throw const AuthApiNetworkException('DoseHearth returned an invalid list response.');
    }
    return decoded
        .map((Object? item) {
          if (item is! Map<Object?, Object?>) {
            throw const AuthApiNetworkException('DoseHearth returned an invalid list item.');
          }
          return Map<String, Object?>.from(item);
        })
        .toList(growable: false);
  }

  Future<Object?> _get(String path, String accessToken) async {
    final bool ownsClient = _httpClient == null;
    final HttpClient client = _httpClient ?? HttpClient();
    try {
      final Future<Object?> operation = () async {
        final HttpClientRequest request = await client.getUrl(Uri.parse('$_serverUrl$path'));
        request.headers.set(HttpHeaders.acceptHeader, ContentType.json.mimeType);
        request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $accessToken');
        final HttpClientResponse response = await request.close();
        final String body = await utf8.decoder.bind(response).join();
        if (response.statusCode < 200 || response.statusCode >= 300) {
          throw AuthApiHttpException(response.statusCode, _errorMessage(body, response.statusCode));
        }
        try {
          return jsonDecode(body);
        } on FormatException {
          throw const AuthApiNetworkException('DoseHearth returned invalid JSON.');
        }
      }();

      return await operation.timeout(
        _requestTimeout,
        onTimeout: () {
          if (ownsClient) client.close(force: true);
          throw const AuthApiNetworkException('DoseHearth server request timed out.');
        },
      );
    } on AuthApiHttpException {
      rethrow;
    } on AuthApiNetworkException {
      rethrow;
    } on TimeoutException {
      throw const AuthApiNetworkException('DoseHearth server request timed out.');
    } on HandshakeException catch (error) {
      throw AuthApiNetworkException('TLS verification failed: ${error.message}');
    } on SocketException catch (error) {
      throw AuthApiNetworkException(error.message);
    } on HttpException catch (error) {
      throw AuthApiNetworkException(error.message);
    } on OSError catch (error) {
      throw AuthApiNetworkException(error.message);
    } finally {
      if (ownsClient) client.close(force: true);
    }
  }

  String _errorMessage(String body, int statusCode) {
    if (body.isNotEmpty) {
      try {
        final Object? decoded = jsonDecode(body);
        if (decoded is Map<Object?, Object?> && decoded['detail'] != null) {
          return decoded['detail'].toString();
        }
      } on FormatException {
        // Keep raw HTML or proxy responses out of the mobile UI.
      }
    }
    return 'DoseHearth server request failed ($statusCode).';
  }
}
