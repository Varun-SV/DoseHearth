import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';

abstract interface class PushTokenGateway {
  String? get platform;

  bool get buildConfigured;

  Stream<void> get wakeEvents;

  Stream<String> get tokenChanges;

  Future<String?> providerToken();

  Future<void> dispose();
}

class FirebasePushTokenGateway implements PushTokenGateway {
  final StreamController<void> _wakeEvents = StreamController<void>.broadcast();
  final StreamController<String> _tokenChanges =
      StreamController<String>.broadcast();
  final List<StreamSubscription<Object?>> _subscriptions =
      <StreamSubscription<Object?>>[];
  Future<void>? _initialization;
  bool _disposed = false;

  static const String _apiKey =
      String.fromEnvironment('DOSEHEARTH_FIREBASE_API_KEY');
  static const String _projectId =
      String.fromEnvironment('DOSEHEARTH_FIREBASE_PROJECT_ID');
  static const String _senderId =
      String.fromEnvironment('DOSEHEARTH_FIREBASE_MESSAGING_SENDER_ID');
  static const String _androidAppId =
      String.fromEnvironment('DOSEHEARTH_FIREBASE_ANDROID_APP_ID');
  static const String _iosAppId =
      String.fromEnvironment('DOSEHEARTH_FIREBASE_IOS_APP_ID');

  @override
  String? get platform => switch (defaultTargetPlatform) {
        TargetPlatform.android => 'android',
        TargetPlatform.iOS => 'ios',
        _ => null,
      };

  String get _appId => switch (defaultTargetPlatform) {
        TargetPlatform.android => _androidAppId,
        TargetPlatform.iOS => _iosAppId,
        _ => '',
      };

  @override
  bool get buildConfigured => !kIsWeb &&
      platform != null &&
      _apiKey.isNotEmpty &&
      _projectId.isNotEmpty &&
      _senderId.isNotEmpty &&
      _appId.isNotEmpty;

  @override
  Stream<void> get wakeEvents => _wakeEvents.stream;

  @override
  Stream<String> get tokenChanges => _tokenChanges.stream;

  @override
  Future<String?> providerToken() async {
    if (!buildConfigured || _disposed) return null;
    await (_initialization ??= _initialize());
    if (_disposed) return null;
    await FirebaseMessaging.instance.setAutoInitEnabled(true);
    if (defaultTargetPlatform == TargetPlatform.iOS) {
      // APNs registration is asynchronous. A later synchronization retries if
      // the token is not available yet; the home server never receives a
      // placeholder token.
      final String? apns = await FirebaseMessaging.instance.getAPNSToken();
      if (apns == null || apns.isEmpty) return null;
    }
    return FirebaseMessaging.instance.getToken();
  }

  Future<void> _initialize() async {
    if (Firebase.apps.isEmpty) {
      await Firebase.initializeApp(
        options: FirebaseOptions(
          apiKey: _apiKey,
          appId: _appId,
          messagingSenderId: _senderId,
          projectId: _projectId,
          iosBundleId: defaultTargetPlatform == TargetPlatform.iOS
              ? 'in.varunsv.dosehearth'
              : null,
        ),
      );
    }
    _subscriptions
      ..add(
        FirebaseMessaging.onMessage.listen((RemoteMessage _) {
          if (!_disposed) _wakeEvents.add(null);
        }),
      )
      ..add(
        FirebaseMessaging.onMessageOpenedApp.listen((RemoteMessage _) {
          if (!_disposed) _wakeEvents.add(null);
        }),
      )
      ..add(
        FirebaseMessaging.instance.onTokenRefresh.listen((String token) {
          if (!_disposed && token.isNotEmpty) _tokenChanges.add(token);
        }),
      );
    if (await FirebaseMessaging.instance.getInitialMessage() != null &&
        !_disposed) {
      _wakeEvents.add(null);
    }
  }

  @override
  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    for (final StreamSubscription<Object?> subscription in _subscriptions) {
      await subscription.cancel();
    }
    await _wakeEvents.close();
    await _tokenChanges.close();
  }
}
