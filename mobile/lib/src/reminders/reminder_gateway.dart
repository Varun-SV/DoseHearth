import '../domain/dose_event.dart';

class ReminderOccurrence {
  const ReminderOccurrence({
    required this.occurrenceId,
    required this.scheduledAt,
    required this.title,
    required this.allowedActions,
    required this.gracePeriod,
  });

  final String occurrenceId;
  final DateTime scheduledAt;
  final String title;
  final Set<DoseResolution> allowedActions;
  final Duration gracePeriod;
}

/// Implemented by narrow Android and iOS bridges.
abstract interface class ReminderGateway {
  Future<void> replaceSchedule(List<ReminderOccurrence> occurrences);

  Future<void> cancelOccurrence(String occurrenceId);

  Future<bool> get exactSchedulingAvailable;

  Future<bool> get notificationAuthorizationGranted;

  Future<bool> requestNotificationAuthorization();

  Future<bool> get fullScreenReminderAvailable;

  Future<void> openPlatformPermissionSettings();
}
