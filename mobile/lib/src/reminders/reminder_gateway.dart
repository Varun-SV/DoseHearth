import '../domain/dose_event.dart';

class ReminderOccurrence {
  const ReminderOccurrence({
    required this.occurrenceId,
    required this.scheduledAt,
    required this.title,
    required this.allowedDoseActions,
    required this.snoozeAllowed,
    required this.gracePeriod,
    required this.reAlertInterval,
    required this.maxReAlerts,
    required this.reAlertCount,
    required this.hasBeenShown,
  });

  final String occurrenceId;
  final DateTime scheduledAt;
  final String title;
  final Set<DoseResolution> allowedDoseActions;
  final bool snoozeAllowed;
  final Duration gracePeriod;
  final Duration reAlertInterval;
  final int maxReAlerts;
  final int reAlertCount;
  final bool hasBeenShown;
}

/// Implemented by narrow Android and iOS bridges.
abstract interface class ReminderGateway {
  Future<void> replaceSchedule(List<ReminderOccurrence> occurrences);

  Future<void> cancelOccurrence(String occurrenceId);

  Future<void> snoozeOccurrence(String occurrenceId, Duration duration);

  /// Remove every pending/delivered reminder and native action for the prior
  /// signed-in scope. This is called when authorization changes or the user
  /// signs out so a shared device cannot leak another account's reminders.
  Future<void> clearAllReminderState();

  Future<bool> get exactSchedulingAvailable;

  Future<bool> get notificationAuthorizationGranted;

  Future<bool> requestNotificationAuthorization();

  Future<bool> get fullScreenReminderAvailable;

  Future<void> openPlatformPermissionSettings();
}
