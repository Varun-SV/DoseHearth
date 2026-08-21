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
              'allowedActions': <String>[
                ...item.allowedDoseActions
                    .map((DoseResolution action) => action.name),
                if (item.snoozeAllowed) 'snoozed',
              ],
              'gracePeriodSeconds': item.gracePeriod.inSeconds,
              'reAlertIntervalSeconds': item.reAlertInterval.inSeconds,
              'maxReAlerts': item.maxReAlerts,
              'reAlertCount': item.reAlertCount,
              'hasBeenShown': item.hasBeenShown,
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
  Future<void> snoozeOccurrence(String occurrenceId, Duration duration) async {
    await _channel.invokeMethod<void>('snoozeOccurrence', <String, Object?>{
      'occurrenceId': occurrenceId,
      'durationMillis': duration.inMilliseconds,
    });
  }

  @override
  Future<void> clearAllReminderState() async {
    await _channel.invokeMethod<void>('clearAllReminderState');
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
    required this.actionId,
    required this.occurrenceId,
    required this.action,
    required this.occurredAt,
    this.snoozeUntil,
  });

  final String actionId;
  final String occurrenceId;
  final String action;
  final DateTime occurredAt;
  final DateTime? snoozeUntil;

  DoseResolution? get resolution {
    for (final DoseResolution value in DoseResolution.values) {
      if (value.name == action) return value;
    }
    return null;
  }

  bool get isSnooze => action == 'snoozed';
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

  Future<List<ReminderPlatformAction>> takePendingActions() async {
    final List<Object?>? raw = await _channel.invokeListMethod<Object?>(
      'takePendingActions',
    );
    return (raw ?? const <Object?>[])
        .whereType<Map<Object?, Object?>>()
        .map(_parse)
        .whereType<ReminderPlatformAction>()
        .toList(growable: false);
  }

  Future<void> acknowledgeAction(String actionId) => _channel.invokeMethod<void>(
        'acknowledgeAction',
        <String, Object?>{'actionId': actionId},
      );

  Future<void> dispose() async {
    _channel.setMethodCallHandler(null);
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
    final Object? actionId = raw?['actionId'];
    final int? occurredAtMillis = int.tryParse(
      raw?['occurredAtMillis']?.toString() ?? '',
    );
    if (actionId is! String ||
        actionId.isEmpty ||
        occurrenceId is! String ||
        occurrenceId.isEmpty ||
        action is! String ||
        occurredAtMillis == null) {
      return null;
    }
    final int? snoozeUntilMillis = int.tryParse(
      raw?['snoozeUntilMillis']?.toString() ?? '',
    );
    return ReminderPlatformAction(
      actionId: actionId,
      occurrenceId: occurrenceId,
      action: action,
      occurredAt: DateTime.fromMillisecondsSinceEpoch(
        occurredAtMillis,
        isUtc: true,
      ),
      snoozeUntil: snoozeUntilMillis == null
          ? null
          : DateTime.fromMillisecondsSinceEpoch(
              snoozeUntilMillis,
              isUtc: true,
            ),
    );
  }
}
