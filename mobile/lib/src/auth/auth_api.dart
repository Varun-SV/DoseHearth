import 'dart:convert';
import 'dart:io';

import 'auth_models.dart';

abstract interface class DoseHearthAuthApi {
  Future<AuthSession> login({
    required String loginName,
    required String password,
    String? householdSlug,
  });

  Future<PrincipalSnapshot> me(String accessToken);

  Future<void> logout(String accessToken);

  Future<void> changePassword({
    required String accessToken,
    required String currentPassword,
    required String newPassword,
  });
}

typedef DoseHearthAuthApiFactory = DoseHearthAuthApi Function(String serverUrl);

class AuthApiHttpException implements Exception {
  const AuthApiHttpException(this.statusCode, this.message);

  final int statusCode;
  final String message;

  @override
  String toString() => 'AuthApiHttpException($statusCode, $message)';
}

class AuthApiNetworkException implements Exception {
  const AuthApiNetworkException(this.message);

  final String message;

  @override
  String toString() => 'AuthApiNetworkException($message)';
}

String normalizeDoseHearthServerUrl(
  String value, {
  bool allowInsecureHttp = false,
}) {
  final String trimmed = value.trim();
  final Uri? uri = Uri.tryParse(trimmed);
  if (uri == null || !uri.hasScheme || uri.host.isEmpty) {
    throw const FormatException('Enter a complete DoseHearth server URL.');
  }
  final String scheme = uri.scheme.toLowerCase();
  if (scheme != 'https' && !(allowInsecureHttp && scheme == 'http')) {
    throw const FormatException(
      'Use HTTPS, or explicitly approve insecure HTTP for this server.',
    );
  }
  if (uri.userInfo.isNotEmpty || uri.query.isNotEmpty || uri.fragment.isNotEmpty) {
    throw const FormatException('Use the server origin only, without credentials or query text.');
  }

  final String path = uri.path == '/' ? '' : uri.path.replaceFirst(RegExp(r'/+$'), '');
  return uri.replace(path: path).toString().replaceFirst(RegExp(r'/+$'), '');
}

// Matches an explicit "scheme://" prefix. Uri parsing is not used here because
// "my-pc.ts.net:8765" parses as scheme "my-pc.ts.net" with path "8765".
final RegExp _explicitSchemePrefix = RegExp(r'^[a-zA-Z][a-zA-Z0-9+.-]*://');

/// Prepends `http://` when a server address was typed without a scheme, such
/// as `192.168.1.20:8765` or `my-pc.tailnet.ts.net`. No port is invented.
///
/// The result still goes through [normalizeDoseHearthServerUrl], and an
/// `http://` result still requires the explicit insecure-HTTP consent.
String withDefaultScheme(String value) {
  final String trimmed = value.trim();
  if (trimmed.isEmpty || _explicitSchemePrefix.hasMatch(trimmed)) return trimmed;
  return 'http://$trimmed';
}

class IoDoseHearthAuthApi implements DoseHearthAuthApi {
  IoDoseHearthAuthApi(
    String serverUrl, {
    HttpClient? httpClient,
    bool allowInsecureHttp = false,
  })  : _serverUrl = normalizeDoseHearthServerUrl(
          serverUrl,
          allowInsecureHttp: allowInsecureHttp,
        ),
        _httpClient = httpClient;

  final String _serverUrl;
  final HttpClient? _httpClient;

  Uri _uri(String path) => Uri.parse('$_serverUrl$path');

  @override
  Future<AuthSession> login({
    required String loginName,
    required String password,
    String? householdSlug,
  }) async {
    final Map<String, Object?> body = await _requestJson(
      method: 'POST',
      path: '/api/v1/auth/login',
      body: <String, Object?>{
        'login_name': loginName,
        'password': password,
        if (householdSlug != null && householdSlug.trim().isNotEmpty)
          'household_slug': householdSlug.trim().toLowerCase(),
        'client_label': 'DoseHearth mobile',
      },
    );
    return AuthSession.fromLoginJson(
      serverUrl: _serverUrl,
      loginName: loginName,
      json: body,
    );
  }

  @override
  Future<PrincipalSnapshot> me(String accessToken) async {
    final Map<String, Object?> body = await _requestJson(
      method: 'GET',
      path: '/api/v1/auth/me',
      accessToken: accessToken,
    );
    return PrincipalSnapshot.fromJson(body);
  }

  @override
  Future<void> logout(String accessToken) async {
    await _request(
      method: 'POST',
      path: '/api/v1/auth/logout',
      accessToken: accessToken,
    );
  }

  @override
  Future<void> changePassword({
    required String accessToken,
    required String currentPassword,
    required String newPassword,
  }) async {
    await _request(
      method: 'POST',
      path: '/api/v1/auth/password',
      accessToken: accessToken,
      body: <String, Object?>{
        'current_password': currentPassword,
        'new_password': newPassword,
      },
    );
  }

  Future<Map<String, Object?>> _requestJson({
    required String method,
    required String path,
    String? accessToken,
    Map<String, Object?>? body,
  }) async {
    final String text = await _request(
      method: method,
      path: path,
      accessToken: accessToken,
      body: body,
    );
    try {
      final Object? decoded = jsonDecode(text);
      if (decoded is! Map) {
        throw const AuthApiNetworkException('DoseHearth returned an invalid response.');
      }
      return Map<String, Object?>.from(decoded);
    } on FormatException {
      throw const AuthApiNetworkException(
        'DoseHearth returned an invalid JSON response.',
      );
    }
  }

  Future<String> _request({
    required String method,
    required String path,
    String? accessToken,
    Map<String, Object?>? body,
  }) async {
    final bool ownsClient = _httpClient == null;
    final HttpClient client = _httpClient ?? HttpClient();
    try {
      final HttpClientRequest request = method == 'GET'
          ? await client.getUrl(_uri(path))
          : await client.postUrl(_uri(path));
      request.headers.set(HttpHeaders.acceptHeader, ContentType.json.mimeType);
      if (accessToken != null) {
        request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $accessToken');
      }
      if (body != null) {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode(body));
      }

      final HttpClientResponse response = await request.close();
      final String responseBody = await utf8.decoder.bind(response).join();
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw AuthApiHttpException(
          response.statusCode,
          _errorMessage(responseBody, response.statusCode),
        );
      }
      return responseBody;
    } on AuthApiHttpException {
      rethrow;
    } on HandshakeException catch (error) {
      throw AuthApiNetworkException('TLS verification failed: ${error.message}');
    } on SocketException catch (error) {
      throw AuthApiNetworkException(error.message);
    } on HttpException catch (error) {
      throw AuthApiNetworkException(error.message);
    } on OSError catch (error) {
      throw AuthApiNetworkException(error.message);
    } finally {
      if (ownsClient) {
        client.close(force: true);
      }
    }
  }

  String _errorMessage(String body, int statusCode) {
    if (body.isNotEmpty) {
      try {
        final Object? decoded = jsonDecode(body);
        if (decoded is Map && decoded['detail'] != null) {
          return decoded['detail'].toString();
        }
      } on FormatException {
        // Fall through to a generic status message without exposing raw HTML.
      }
    }
    return 'DoseHearth server request failed ($statusCode).';
  }
}
