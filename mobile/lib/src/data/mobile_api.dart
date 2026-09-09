import 'dart:async';
import 'dart:convert';
import 'dart:io';

import '../auth/auth_api.dart';
import '../domain/dose_event.dart';
import '../domain/reminder_interaction.dart';
import 'mobile_models.dart';

class MobilePushRegistrationStatus {
  const MobilePushRegistrationStatus({
    required this.enabled,
    required this.registrationRequired,
  });

  final bool enabled;
  final bool registrationRequired;
}

abstract interface class DoseHearthDataApi {
  Future<int> dataRevision(String accessToken);
  Future<List<MobileProfile>> profiles(String accessToken);
  Future<List<MobileMedication>> medications(String accessToken);
  Future<List<MobileRegimen>> regimens(String accessToken);
  Future<List<MobileScheduledDose>> today(String accessToken);
  Future<List<MobileDoseRecord>> doseHistory(String accessToken);
  Future<List<MobileStockLot>> stockLots(String accessToken);
}

abstract interface class DoseHearthWriteApi {
  Future<MobileDoseRecord> logDose(String accessToken, DoseEvent event);
  Future<Map<String, Object?>> logReminderInteraction(
    String accessToken,
    ReminderInteractionEvent event,
  );
  Future<List<MobileCaregiverAlert>> caregiverInbox(String accessToken);
  Future<void> acknowledgeCaregiverAlert(String accessToken, String alertId);
  Future<MobilePushRegistrationStatus> pushRegistrationStatus(
    String accessToken, {
    required String deviceId,
  });
  Future<void> registerPushProviderToken(
    String accessToken, {
    required String deviceId,
    required String platform,
    required String providerToken,
  });
  Future<void> disablePushSubscription(
    String accessToken, {
    required String deviceId,
  });
}

typedef DoseHearthDataApiFactory = DoseHearthDataApi Function(String serverUrl);

class IoDoseHearthDataApi implements DoseHearthDataApi, DoseHearthWriteApi {
  IoDoseHearthDataApi(
    String serverUrl, {
    HttpClient? httpClient,
    Duration requestTimeout = const Duration(seconds: 15),
    bool allowInsecureHttp = false,
  })  : _serverUrl = normalizeDoseHearthServerUrl(
          serverUrl,
          allowInsecureHttp: allowInsecureHttp,
        ),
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
  Future<List<MobileRegimen>> regimens(String accessToken) async {
    final DateTime now = DateTime.now().toUtc();
    final Uri uri = Uri(path: '/api/v1/regimens', queryParameters: <String, String>{
      'include_stopped': 'true',
      'window_start': now.subtract(const Duration(days: 21)).toIso8601String(),
      'window_end': now.add(const Duration(days: 41)).toIso8601String(),
    });
    return (await _getList(uri.toString(), accessToken)).map(MobileRegimen.fromJson).toList(growable: false);
  }

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async {
    final DateTime now = DateTime.now().toUtc();
    // The past horizon must reach back far enough to still hold every
    // occurrence a reminder policy could keep alive: due_grace_minutes and
    // re_alert_interval_minutes each cap at 24h server-side, with up to 20
    // re-alerts, so a policy can keep escalating an occurrence up to
    // maxReminderPastHorizon after it was due. Once an occurrence ages out
    // of this window, native replacement drops its outstanding alerts and
    // an already-delivered native action can no longer be mapped back to a
    // MobileScheduledDose. The server also caps the total window span
    // (currently 62 days), so the forward horizon is trimmed to fit rather
    // than requesting a span the server would reject outright.
    const Duration maxReminderPastHorizon = Duration(hours: 24 + 20 * 24);
    const Duration maxServerWindowSpan = Duration(days: 62);
    final Duration futureHorizon = maxServerWindowSpan - maxReminderPastHorizon;
    final Uri uri = Uri(
      path: '/api/v1/schedule',
      queryParameters: <String, String>{
        'window_start': now.subtract(maxReminderPastHorizon).toIso8601String(),
        'window_end': now.add(futureHorizon).toIso8601String(),
        'omit_unresolved_travel_local': 'true',
      },
    );
    return (await _getList(uri.toString(), accessToken))
          .map(MobileScheduledDose.fromJson)
          .toList(growable: false);
  }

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

  @override
  Future<MobileDoseRecord> logDose(String accessToken, DoseEvent event) async {
    final Object? decoded = await _request(
      'POST',
      '/api/v1/doses',
      accessToken,
      body: event.toApiJson(),
    );
    if (decoded is! Map<Object?, Object?>) {
      throw const AuthApiNetworkException('DoseHearth returned an invalid dose response.');
    }
    return MobileDoseRecord.fromJson(Map<String, Object?>.from(decoded));
  }

  @override
  Future<Map<String, Object?>> logReminderInteraction(
    String accessToken,
    ReminderInteractionEvent event,
  ) async {
    final Object? decoded = await _request(
      'POST',
      '/api/v1/reminders/interactions',
      accessToken,
      body: event.toApiJson(),
    );
    if (decoded is! Map<Object?, Object?>) {
      throw const AuthApiNetworkException(
        'DoseHearth returned an invalid reminder response.',
      );
    }
    return Map<String, Object?>.from(decoded);
  }

  @override
  Future<List<MobileCaregiverAlert>> caregiverInbox(String accessToken) async =>
      (await _getList('/api/v1/reminders/inbox', accessToken))
          .map(MobileCaregiverAlert.fromJson)
          .toList(growable: false);

  @override
  Future<void> acknowledgeCaregiverAlert(
    String accessToken,
    String alertId,
  ) async {
    await _request(
      'POST',
      '/api/v1/reminders/inbox/$alertId/acknowledge',
      accessToken,
    );
  }

  @override
  Future<MobilePushRegistrationStatus> pushRegistrationStatus(
    String accessToken, {
    required String deviceId,
  }) async {
    final Uri uri = Uri(
      path: '/api/v1/reminders/push-registration',
      queryParameters: <String, String>{'device_id': deviceId},
    );
    final Object? decoded = await _get(uri.toString(), accessToken);
    if (decoded is! Map<Object?, Object?>) {
      throw const AuthApiNetworkException(
        'DoseHearth returned an invalid push registration status.',
      );
    }
    return MobilePushRegistrationStatus(
      enabled: decoded['enabled'] == true,
      registrationRequired: decoded['registration_required'] == true,
    );
  }

  @override
  Future<void> registerPushProviderToken(
    String accessToken, {
    required String deviceId,
    required String platform,
    required String providerToken,
  }) async {
    await _request(
      'POST',
      '/api/v1/reminders/push-subscriptions/register',
      accessToken,
      body: <String, Object?>{
        'device_id': deviceId,
        'platform': platform,
        'provider_token': providerToken,
      },
    );
  }

  @override
  Future<void> disablePushSubscription(
    String accessToken, {
    required String deviceId,
  }) async {
    await _request(
      'DELETE',
      '/api/v1/reminders/push-subscriptions/$deviceId',
      accessToken,
    );
  }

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

  Future<Object?> _get(String path, String accessToken) =>
      _request('GET', path, accessToken);

  Future<Object?> _request(
    String method,
    String path,
    String accessToken, {
    Map<String, Object?>? body,
  }) async {
    final bool ownsClient = _httpClient == null;
    final HttpClient client = _httpClient ?? HttpClient();
    try {
      final Future<Object?> operation = () async {
        final Uri uri = Uri.parse('$_serverUrl$path');
        final HttpClientRequest request = switch (method) {
          'GET' => await client.getUrl(uri),
          'POST' => await client.postUrl(uri),
          'DELETE' => await client.deleteUrl(uri),
          _ => throw AuthApiNetworkException('Unsupported HTTP method $method.'),
        };
        request.headers.set(HttpHeaders.acceptHeader, ContentType.json.mimeType);
        request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $accessToken');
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
        if (responseBody.isEmpty) return null;
        try {
          return jsonDecode(responseBody);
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
