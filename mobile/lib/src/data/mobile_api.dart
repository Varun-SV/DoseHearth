import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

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

/// Document operations are kept separate from the medication snapshot API so
/// tests and offline-only clients can implement the core data contract without
/// gaining document-upload authority accidentally.
abstract interface class DoseHearthDocumentApi {
  Future<List<MobileDocumentRecord>> documents(String accessToken);
  Future<MobileDocumentRecord> uploadDocument(
    String accessToken, {
    required String profileId,
    required String documentType,
    required String filename,
    required String mediaType,
    required Uint8List bytes,
    String? locale,
  });
  Future<String> addOnDeviceOcrProposal(
    String accessToken, {
    required String documentId,
    required String text,
    required String script,
  });
  Future<Map<String, Object?>> scanSettings(String accessToken);
  Future<String?> scanDocument(
    String accessToken, {
    required String documentId,
    required String task,
    required String settingsUpdatedAt,
    String? sourceFieldId,
  });
}

typedef DoseHearthDataApiFactory = DoseHearthDataApi Function(String serverUrl);

class IoDoseHearthDataApi
    implements DoseHearthDataApi, DoseHearthWriteApi, DoseHearthDocumentApi {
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
        // Without this, a travel_local regimen with no persisted travel
        // context for part of the window falls back to its home timezone
        // instead of being omitted, so this offline-first client would
        // install native reminders at those home-zone instants while the
        // rest of the app (mobile_data_controller's todayUnavailableReason
        // detection) assumes unresolved travel-local doses never arrive
        // here at all.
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

  @override
  Future<List<MobileDocumentRecord>> documents(String accessToken) async =>
      (await _getList('/api/v1/documents', accessToken))
          .map(MobileDocumentRecord.fromJson)
          .toList(growable: false);

  @override
  Future<MobileDocumentRecord> uploadDocument(
    String accessToken, {
    required String profileId,
    required String documentType,
    required String filename,
    required String mediaType,
    required Uint8List bytes,
    String? locale,
  }) async {
    final Uri uri = Uri(
      path: '/api/v1/documents',
      queryParameters: <String, String>{
        'profile_id': profileId,
        'document_type': documentType,
        if (locale != null && locale.trim().isNotEmpty) 'locale': locale.trim(),
      },
    );
    final Object? decoded = await _request(
      'POST',
      uri.toString(),
      accessToken,
      rawBody: bytes,
      contentType: mediaType,
      headers: <String, String>{
        'X-DoseHearth-Filename-UTF8': Uri.encodeComponent(filename),
      },
    );
    if (decoded is! Map<Object?, Object?>) {
      throw const AuthApiNetworkException(
        'DoseHearth returned an invalid document response.',
      );
    }
    return MobileDocumentRecord.fromJson(Map<String, Object?>.from(decoded));
  }

  @override
  Future<String> addOnDeviceOcrProposal(
    String accessToken, {
    required String documentId,
    required String text,
    required String script,
  }) async {
    final String boundedText =
        text.length > 200000 ? text.substring(0, 200000) : text;
    final Object? result = await _request(
      'POST',
      '/api/v1/documents/$documentId/fields',
      accessToken,
      body: <String, Object?>{
        'field_key': 'document_text',
        'raw_text': boundedText.length > 20000
            ? boundedText.substring(0, 20000)
            : boundedText,
        'candidate': boundedText,
        'page_number': 1,
        'warnings': <String>[
          'Generated on the mobile device with the $script OCR model. '
              'This is an untrusted proposal and requires manager review.',
        ],
      },
    );
    if (result is! Map<String, Object?> || result['id'] is! String) {
      throw const AuthApiNetworkException('Missing OCR proposal ID.');
    }
    return result['id']! as String;
  }

  @override
  Future<Map<String, Object?>> scanSettings(String accessToken) async {
    final Object? result = await _get('/api/v1/settings/ai', accessToken);
    if (result is! Map<String, Object?>) {
      throw const AuthApiNetworkException('Could not load scan settings.');
    }
    return result;
  }

  @override
  Future<String?> scanDocument(
    String accessToken, {
    required String documentId,
    required String task,
    required String settingsUpdatedAt,
    String? sourceFieldId,
  }) async {
    final Object? result = await _request(
      'POST',
      '/api/v1/documents/$documentId/extract',
      accessToken,
      timeout: const Duration(minutes: 6),
      body: <String, Object?>{
        'model_task': task,
        'settings_updated_at': settingsUpdatedAt,
        if (sourceFieldId != null) 'source_field_id': sourceFieldId,
      },
    );
    if (result is! Map<String, Object?> || result['status'] != 'succeeded') {
      throw AuthApiNetworkException(result is Map<String, Object?>
          ? result['error_detail']?.toString() ?? 'Scan failed.'
          : 'Invalid scan response.');
    }
    return result['error_detail']?.toString();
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
    List<int>? rawBody,
    String? contentType,
    Map<String, String> headers = const <String, String>{},
    Duration? timeout,
  }) async {
    if (body != null && rawBody != null) {
      throw const AuthApiNetworkException(
        'A request cannot contain both JSON and raw document bytes.',
      );
    }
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
        for (final MapEntry<String, String> header in headers.entries) {
          request.headers.set(header.key, header.value);
        }
        if (body != null) {
          request.headers.contentType = ContentType.json;
          request.write(jsonEncode(body));
        } else if (rawBody != null) {
          request.headers.contentType = ContentType.parse(
            contentType ?? ContentType.binary.mimeType,
          );
          request.contentLength = rawBody.length;
          request.add(rawBody);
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
        timeout ?? _requestTimeout,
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
