import 'dart:async';

import 'package:flutter/services.dart';

import '../domain/dose_event.dart';
import 'reminder_gateway.dart';

class AndroidReminderGateway implements ReminderGateway {
  AndroidReminderGateway({MethodChannel? channel})
      : _channel = channel ?? const MethodChannel(_channelName);

  static const String _channelName = 'in.varunsv.dosehearth/reminders';
  final MethodChannel _channel;

  @override
  Future<void> replaceSchedule(List<ReminderOccurrence> occurrences) async {
    await _channel.invokeMethod<void>('replaceSchedule', <String, Object?>{
      'occurrences': occurrences
          .map(
            (ReminderOccurrence item) => <String, Object?>{
              'occurrenceId': item.occurrenceId,
              'scheduledAtMillis': item.scheduledAt.millisecondsSinceEpoch,
              'title': item.title,
              'allowedActions': item.allowedActions
                  .map((DoseResolution action) => action.name)
                  .toList(growable: false),
              'gracePeriodSeconds': item.gracePeriod.inSeconds,
            },
          )
          .toList(growable: false),
    });
  }

  @override
  Future<void> cancelOccurrence(String occurrenceId) async {
    await _channel.invokeMethod<void>(
      'cancelOccurrence',
      <String, Object?>{'occurrenceId': occurrenceId},
    );
  }

  @override
  Future<bool> get exactSchedulingAvailable async =>
      await _channel.invokeMethod<bool>('exactSchedulingAvailable') ?? false;

  @override
  Future<bool> get notificationAuthorizationGranted async =>
      await _channel.invokeMethod<bool>('notificationsAuthorized') ?? false;

  @override
  Future<bool> requestNotificationAuthorization() async =>
      await _channel.invokeMethod<bool>('requestNotificationAuthorization') ?? false;

  @override
  Future<bool> get fullScreenReminderAvailable async =>
      await _channel.invokeMethod<bool>('fullScreenReminderAvailable') ?? false;

  @override
  Future<void> openPlatformPermissionSettings() async {
    await _channel.invokeMethod<void>('openPlatformPermissionSettings');
  }
}

class ReminderPlatformAction {
  const ReminderPlatformAction({
    required this.occurrenceId,
    required this.action,
  });

  final String occurrenceId;
  final String action;

  DoseResolution? get resolution {
    for (final DoseResolution value in DoseResolution.values) {
      if (value.name == action) return value;
    }
    return null;
  }
}

/// Carries notification/full-screen intent actions back into the Dart layer.
///
/// Cold-start actions are retained by the Android activity until
/// [takePendingAction] is called; warm actions are also emitted on [actions].
class AndroidReminderActionGateway {
  AndroidReminderActionGateway({MethodChannel? channel})
      : _channel = channel ?? const MethodChannel(_channelName) {
    _channel.setMethodCallHandler(_handleNativeCall);
  }

  static const String _channelName = 'in.varunsv.dosehearth/reminder_actions';
  final MethodChannel _channel;
  final StreamController<ReminderPlatformAction> _actions =
      StreamController<ReminderPlatformAction>.broadcast();

  Stream<ReminderPlatformAction> get actions => _actions.stream;

  Future<ReminderPlatformAction?> takePendingAction() async {
    final Map<Object?, Object?>? raw =
        await _channel.invokeMapMethod<Object?, Object?>('takePendingAction');
    return _parse(raw);
  }

  Future<void> dispose() async {
    await _channel.setMethodCallHandler(null);
    await _actions.close();
  }

  Future<Object?> _handleNativeCall(MethodCall call) async {
    if (call.method != 'onReminderAction') return null;
    final Object? arguments = call.arguments;
    if (arguments is! Map<Object?, Object?>) return null;
    final ReminderPlatformAction? action = _parse(arguments);
    if (action != null) _actions.add(action);
    return null;
  }

  ReminderPlatformAction? _parse(Map<Object?, Object?>? raw) {
    final Object? occurrenceId = raw?['occurrenceId'];
    final Object? action = raw?['action'];
    if (occurrenceId is! String || occurrenceId.isEmpty || action is! String) {
      return null;
    }
    return ReminderPlatformAction(occurrenceId: occurrenceId, action: action);
  }
}
