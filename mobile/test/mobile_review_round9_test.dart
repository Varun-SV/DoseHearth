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
    this.rejectionStatus = 409,
    this.regimenList = const <MobileRegimen>[],
  });

  final List<MobileScheduledDose> todayDoses;
  final String conflictingEventId;
  final int rejectionStatus;
  final List<MobileRegimen> regimenList;

  @override
  Future<int> dataRevision(String accessToken) async => 5;

  @override
  Future<List<MobileProfile>> profiles(String accessToken) async =>
      const <MobileProfile>[];

  @override
  Future<List<MobileMedication>> medications(String accessToken) async =>
      const <MobileMedication>[];

  @override
  Future<List<MobileRegimen>> regimens(String accessToken) async => regimenList;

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
      throw AuthApiHttpException(rejectionStatus, 'queued action was rejected');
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
  for (final int status in <int>[404, 410, 422]) {
    test('permanent $status outbox rejection remains reviewable without blocking refresh', () async {
      final FakeSecureStore store = FakeSecureStore();
      final DeviceIdentityStore identity = DeviceIdentityStore(store);
      final EncryptedOfflineOutbox outbox = EncryptedOfflineOutbox(store);
      for (final String id in <String>['rejected', 'later']) {
        await outbox.append(DoseEvent(
          eventId: id, deviceId: await identity.deviceId(),
          deviceSequence: await identity.nextSequence(), regimenId: 'regimen-1',
          occurrenceId: id, expectedRevision: 0, resolution: DoseResolution.taken,
          occurredAt: DateTime.now().toUtc(),
        ));
      }
      final _ConflictingWriteApi api = _ConflictingWriteApi(
        todayDoses: <MobileScheduledDose>[], conflictingEventId: 'rejected',
        rejectionStatus: status,
      );
      final MobileDataController controller = MobileDataController(
        session: sessionFor(), authorizationGeneration: 1,
        cache: MobileSnapshotCache(store), apiFactory: (_) => api,
        authorizationOffline: false, authorizationIsCurrent: (_) => true,
        doseOutbox: outbox, deviceIdentity: identity,
      );
      await controller.refresh();
      expect(controller.snapshot, isNotNull);
      expect(controller.doseConflicts.single.event.eventId, 'rejected');
      expect(controller.doseConflicts.single.canApplyAsCorrection, isFalse);
      expect(await outbox.pending(), hasLength(2));
      await controller.keepServerDoseResult('rejected');
      await controller.refresh();
      expect(await outbox.pending(), isEmpty);
      expect(controller.doseConflicts, isEmpty);
      controller.dispose();
    });
  }

  test('regimen outcome restrictions survive caching and prevent invalid queued actions', () async {
    final FakeSecureStore store = FakeSecureStore();
    final EncryptedOfflineOutbox outbox = EncryptedOfflineOutbox(store);
    final MobileRegimen regimen = MobileRegimen.fromJson(<String, Object?>{
      'id': 'regimen-1', 'profile_id': 'profile-1', 'medication_id': 'med-1',
      'medication_wording': 'Recorded regimen', 'status': 'active',
      'schedule_rule': <String, Object?>{'kind': 'fixed'}, 'dose_quantity': 1,
      'dose_unit': 'tablet', 'home_timezone': 'UTC', 'timezone_behavior': 'home',
      'start_at': DateTime.now().toUtc().toIso8601String(),
      'allowed_actions': <String>['taken'],
    });
    final MobileRegimen cached = MobileRegimen.fromJson(regimen.toJson());
    expect(cached.allowsDoseAction('taken'), isTrue);
    expect(cached.allowsDoseAction('held'), isFalse);
    final _ConflictingWriteApi api = _ConflictingWriteApi(
      todayDoses: <MobileScheduledDose>[], conflictingEventId: 'unused',
      regimenList: <MobileRegimen>[cached],
    );
    final MobileDataController controller = MobileDataController(
      session: sessionFor(), authorizationGeneration: 1,
      cache: MobileSnapshotCache(store), apiFactory: (_) => api,
      authorizationOffline: false, authorizationIsCurrent: (_) => true,
      doseOutbox: outbox, deviceIdentity: DeviceIdentityStore(store),
    );
    await controller.refresh();
    final MobileScheduledDose dose = MobileScheduledDose(
      occurrenceId: 'occurrence', regimenId: 'regimen-1', profileId: 'profile-1',
      profileName: 'Amma', medicationId: 'med-1', medicationWording: 'Recorded regimen',
      scheduledAt: DateTime.now().toUtc(), doseQuantity: 1, doseUnit: 'tablet', status: 'due',
    );
    expect(controller.allowedDoseActionsFor('regimen-1'), <DoseResolution>{DoseResolution.taken});
    expect(await controller.resolveDose(dose, DoseResolution.held, synchronize: false), isFalse);
    expect(await outbox.pending(), isEmpty);
    controller.dispose();
  });

  test('native reminders omit Taken when the regimen disallows it', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileRegimen regimen = MobileRegimen.fromJson(<String, Object?>{
      'id': 'regimen-1',
      'profile_id': 'profile-1',
      'medication_id': 'med-1',
      'medication_wording': 'Recorded regimen',
      'status': 'active',
      'schedule_rule': <String, Object?>{'kind': 'fixed'},
      'dose_quantity': 1,
      'dose_unit': 'tablet',
      'home_timezone': 'UTC',
      'timezone_behavior': 'home',
      'start_at': DateTime.now().toUtc().toIso8601String(),
      'allowed_actions': <String>['held'],
    });
    final MobileScheduledDose dose = MobileScheduledDose(
      occurrenceId: 'occurrence-1',
      regimenId: regimen.id,
      profileId: 'profile-1',
      profileName: 'Amma',
      medicationId: 'med-1',
      medicationWording: 'Recorded regimen',
      scheduledAt: DateTime.now().toUtc().add(const Duration(minutes: 5)),
      doseQuantity: 1,
      doseUnit: 'tablet',
      status: 'upcoming',
    );
    final _NoopReminderGateway gateway = _NoopReminderGateway();
    final _ConflictingWriteApi api = _ConflictingWriteApi(
      todayDoses: <MobileScheduledDose>[dose],
      conflictingEventId: 'unused',
      regimenList: <MobileRegimen>[regimen],
    );
    final MobileDataController controller = MobileDataController(
      session: sessionFor(
        capabilities: const <ProfileCapability>[
          ProfileCapability(
            profileId: 'profile-1',
            actions: <String>['log_dose'],
            recordCategories: <String>['doses'],
          ),
        ],
      ),
      authorizationGeneration: 1,
      cache: MobileSnapshotCache(store),
      apiFactory: (_) => api,
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
      reminderGateway: gateway,
    );

    await controller.refresh();

    expect(gateway.replaced, hasLength(1));
    expect(gateway.replaced.single.allowedDoseActions, isEmpty);
    expect(gateway.replaced.single.snoozeAllowed, isTrue);
    controller.dispose();
  });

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
