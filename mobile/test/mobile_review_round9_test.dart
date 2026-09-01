import 'package:dosehearth_mobile/src/auth/auth_api.dart';
import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_cache.dart';
import 'package:dosehearth_mobile/src/data/mobile_data_controller.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:dosehearth_mobile/src/domain/dose_event.dart';
import 'package:dosehearth_mobile/src/domain/reminder_interaction.dart';
import 'package:dosehearth_mobile/src/reminders/reminder_gateway.dart';
import 'package:dosehearth_mobile/src/sync/device_identity.dart';
import 'package:dosehearth_mobile/src/sync/encrypted_offline_outbox.dart';
import 'package:dosehearth_mobile/src/sync/encrypted_reminder_outbox.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

class _ConflictingWriteApi implements DoseHearthDataApi, DoseHearthWriteApi {
  _ConflictingWriteApi({
    required this.todayDoses,
    required this.conflictingEventId,
  });

  final List<MobileScheduledDose> todayDoses;
  final String conflictingEventId;

  @override
  Future<int> dataRevision(String accessToken) async => 5;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async =>
      const <MobileProfile>[];

  @override
  Future<List<MobileMedication>> medications(String accessToken) async =>
      const <MobileMedication>[];

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async =>
      const <MobileRegimen>[];

  @override
  Future<List<MobileScheduledDose>> today(String accessToken) async =>
      todayDoses;

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async =>
      const <MobileDoseRecord>[];

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async =>
      const <MobileStockLot>[];

  @override
  Future<MobileDoseRecord> logDose(String accessToken, DoseEvent event) async {
    if (event.eventId == conflictingEventId) {
      throw const AuthApiHttpException(409, 'expected revision is stale');
    }
    return MobileDoseRecord(
      id: event.eventId,
      regimenId: event.regimenId,
      profileId: 'profile-1',
      occurrenceId: event.occurrenceId,
      action: event.resolution.name,
      occurredAt: event.occurredAt,
      recordedAt: DateTime.now().toUtc(),
    );
  }

  @override
  Future<Map<String, Object?>> logReminderInteraction(
    String accessToken,
    ReminderInteractionEvent event,
  ) async => <String, Object?>{'revision': event.expectedRevision + 1};

  @override
  Future<List<MobileCaregiverAlert>> caregiverInbox(String accessToken) async =>
      const <MobileCaregiverAlert>[];

  @override
  Future<void> acknowledgeCaregiverAlert(
    String accessToken,
    String alertId,
  ) async {}

  @override
  Future<MobilePushRegistrationStatus> pushRegistrationStatus(
    String accessToken, {
    required String deviceId,
  }) async => const MobilePushRegistrationStatus(
        enabled: false,
        registrationRequired: false,
      );

  @override
  Future<void> registerPushProviderToken(
    String accessToken, {
    required String deviceId,
    required String platform,
    required String providerToken,
  }) async {}

  @override
  Future<void> disablePushSubscription(
    String accessToken, {
    required String deviceId,
  }) async {}
}

class _NoopReminderGateway implements ReminderGateway {
  List<ReminderOccurrence> replaced = <ReminderOccurrence>[];

  @override
  Future<void> replaceSchedule(List<ReminderOccurrence> occurrences) async {
    replaced = List<ReminderOccurrence>.of(occurrences);
  }

  @override
  Future<void> cancelOccurrence(String occurrenceId) async {}

  @override
  Future<void> snoozeOccurrence(String occurrenceId, Duration duration) async {}

  @override
  Future<void> clearAllReminderState() async {}

  @override
  Future<bool> get exactSchedulingAvailable async => true;

  @override
  Future<bool> get notificationAuthorizationGranted async => true;

  @override
  Future<bool> requestNotificationAuthorization() async => true;

  @override
  Future<bool> get fullScreenReminderAvailable async => false;

  @override
  Future<void> openPlatformPermissionSettings() async {}
}

void main() {
  test(
      'compensating correction for an offline dose conflict keeps the recorded administration time',
      () async {
    final FakeSecureStore store = FakeSecureStore();
    final DeviceIdentityStore identity = DeviceIdentityStore(store);
    final EncryptedOfflineOutbox doseOutbox = EncryptedOfflineOutbox(store);
    final DateTime recordedAdministration = DateTime.utc(2026, 8, 21, 8);
    const String occurrenceId = '00000000-0000-4000-8000-000000000003';
    const String conflictingEventId = 'dose-original';
    await doseOutbox.append(
      DoseEvent(
        eventId: conflictingEventId,
        deviceId: await identity.deviceId(),
        deviceSequence: await identity.nextSequence(),
        regimenId: 'regimen-1',
        occurrenceId: occurrenceId,
        expectedRevision: 0,
        resolution: DoseResolution.taken,
        occurredAt: recordedAdministration,
      ),
    );

    final _ConflictingWriteApi api = _ConflictingWriteApi(
      conflictingEventId: conflictingEventId,
      todayDoses: <MobileScheduledDose>[
        MobileScheduledDose(
          occurrenceId: occurrenceId,
          regimenId: 'regimen-1',
          profileId: 'profile-1',
          profileName: 'Amma',
          medicationId: 'med-1',
          medicationWording: 'Metformin',
          scheduledAt: DateTime.utc(2026, 8, 21, 2, 30),
          doseQuantity: 1,
          doseUnit: 'tablet',
          status: 'upcoming',
          resolutionRevision: 1,
        ),
      ],
    );
    final MobileDataController controller = MobileDataController(
      session: sessionFor(),
      authorizationGeneration: 1,
      cache: MobileSnapshotCache(store),
      apiFactory: (_) => api,
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
      doseOutbox: doseOutbox,
      deviceIdentity: identity,
    );

    await controller.refresh();

    expect(controller.doseConflicts, hasLength(1));
    expect(controller.doseConflicts.single.event.eventId, conflictingEventId);

    // Resolve the conflict long after the original administration time, the
    // way a caregiver reconciling an offline device the next morning would.
    // Go offline first: applyDoseConflictAsCorrection refreshes immediately
    // afterward when online, which would resubmit and durably acknowledge
    // the queued replacement (this mock API accepts anything but the
    // original conflicting event) before this test can inspect it still
    // sitting in the outbox.
    await controller.updateAuthorizationOffline(true);
    await controller.applyDoseConflictAsCorrection(conflictingEventId);

    final List<DoseEvent> pending = await doseOutbox.pending();
    expect(pending, hasLength(1));
    expect(pending.single.eventId, isNot(conflictingEventId));
    expect(pending.single.occurrenceId, occurrenceId);
    expect(pending.single.occurredAt, recordedAdministration);
    expect(controller.doseConflicts, isEmpty);
    controller.dispose();
  });

  test(
      'a still-active snooze keeps its native reminder even once the nominal dose is more than 12 hours old',
      () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    // This test exercises snooze-retention semantics, not the capability
    // grant system, so use household-wide scope rather than requiring an
    // explicit log_dose capability grant for profile-1.
    final session = sessionFor(mode: ProfileScopeMode.household);
    final DateTime now = DateTime.now().toUtc();
    final DateTime staleScheduledAt = now.subtract(const Duration(hours: 20));
    final DateTime activeSnoozeUntil = now.add(const Duration(minutes: 5));
    const String occurrenceId = '00000000-0000-4000-8000-000000000003';
    final EncryptedReminderOutbox reminderOutbox =
        EncryptedReminderOutbox(store);
    await reminderOutbox.append(
      ReminderInteractionEvent(
        eventId: '00000000-0000-4000-8000-000000000004',
        deviceId: '00000000-0000-4000-8000-000000000001',
        deviceSequence: 1,
        regimenId: 'regimen-1',
        occurrenceId: occurrenceId,
        scheduledAt: staleScheduledAt,
        expectedRevision: 0,
        interaction: ReminderInteraction.snoozed,
        occurredAt: now.subtract(const Duration(minutes: 1)),
        snoozeUntil: activeSnoozeUntil,
      ),
    );
    await cache.save(
      session,
      MobileSnapshot(
        householdId: session.householdId,
        syncedAt: now,
        profiles: const <MobileProfile>[],
        medications: const <MobileMedication>[],
        regimens: const <MobileRegimen>[],
        today: <MobileScheduledDose>[
          MobileScheduledDose(
            occurrenceId: occurrenceId,
            regimenId: 'regimen-1',
            profileId: 'profile-1',
            profileName: 'Amma',
            medicationId: 'med-1',
            medicationWording: 'Metformin',
            scheduledAt: staleScheduledAt,
            doseQuantity: 1,
            doseUnit: 'tablet',
            status: 'overdue',
            reminderRevision: 1,
          ),
        ],
        doseHistory: const <MobileDoseRecord>[],
        stockLots: const <MobileStockLot>[],
      ),
    );
    final _NoopReminderGateway gateway = _NoopReminderGateway();
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 1,
      cache: cache,
      apiFactory: (_) => _ConflictingWriteApi(
        conflictingEventId: 'unused',
        todayDoses: const <MobileScheduledDose>[],
      ),
      authorizationOffline: true,
      authorizationIsCurrent: (_) => true,
      reminderOutbox: reminderOutbox,
      reminderGateway: gateway,
    );

    await controller.initialize();

    expect(gateway.replaced, hasLength(1));
    expect(gateway.replaced.single.occurrenceId, occurrenceId);
    expect(gateway.replaced.single.scheduledAt, activeSnoozeUntil);
    controller.dispose();
  });
}
