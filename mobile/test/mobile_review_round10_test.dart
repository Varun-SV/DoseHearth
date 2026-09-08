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

class _UnusedWriteApi implements DoseHearthDataApi, DoseHearthWriteApi {
  @override
  Future<int> dataRevision(String accessToken) async => 1;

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
      const <MobileScheduledDose>[];

  @override
  Future<List<MobileDoseRecord>> doseHistory(String accessToken) async =>
      const <MobileDoseRecord>[];

  @override
  Future<List<MobileStockLot>> stockLots(String accessToken) async =>
      const <MobileStockLot>[];

  @override
  Future<MobileDoseRecord> logDose(String accessToken, DoseEvent event) async {
    throw StateError('not expected to be called in this test');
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

class _CapturingReminderGateway implements ReminderGateway {
  String? capturedOccurrenceId;
  Duration? capturedDuration;

  @override
  Future<void> replaceSchedule(List<ReminderOccurrence> occurrences) async {}

  @override
  Future<void> cancelOccurrence(String occurrenceId) async {}

  @override
  Future<void> snoozeOccurrence(String occurrenceId, Duration duration) async {
    capturedOccurrenceId = occurrenceId;
    capturedDuration = duration;
  }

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
      'draining a queued native snooze reschedules from the time remaining to the absolute deadline, not the original duration',
      () async {
    final FakeSecureStore store = FakeSecureStore();
    final DeviceIdentityStore identity = DeviceIdentityStore(store);
    final EncryptedReminderOutbox reminderOutbox =
        EncryptedReminderOutbox(store);
    final _CapturingReminderGateway gateway = _CapturingReminderGateway();
    final DateTime now = DateTime.now().toUtc();
    // A snooze button press captured natively 8 minutes ago, for the
    // default 10-minute snooze -- the app was backgrounded before the
    // action could be drained, so only ~2 minutes of the original window
    // are actually left by the time this runs.
    final DateTime originalPress = now.subtract(const Duration(minutes: 8));
    final DateTime absoluteDeadline =
        originalPress.add(const Duration(minutes: 10));
    const String occurrenceId = '00000000-0000-4000-8000-000000000003';

    final MobileDataController controller = MobileDataController(
      // Household-wide scope: this test exercises snooze-rescheduling
      // semantics, not the per-profile capability grant system.
      session: sessionFor(mode: ProfileScopeMode.household),
      authorizationGeneration: 1,
      cache: MobileSnapshotCache(store),
      apiFactory: (_) => _UnusedWriteApi(),
      authorizationOffline: true,
      authorizationIsCurrent: (_) => true,
      reminderOutbox: reminderOutbox,
      deviceIdentity: identity,
      reminderGateway: gateway,
    );

    final bool saved = await controller.snoozeDose(
      MobileScheduledDose(
        occurrenceId: occurrenceId,
        regimenId: 'regimen-1',
        profileId: 'profile-1',
        profileName: 'Amma',
        medicationId: 'med-1',
        medicationWording: 'Metformin',
        scheduledAt: originalPress,
        doseQuantity: 1,
        doseUnit: 'tablet',
        status: 'overdue',
      ),
      occurredAt: originalPress,
      snoozeUntil: absoluteDeadline,
      synchronize: false,
    );

    expect(saved, isTrue);
    expect(gateway.capturedOccurrenceId, occurrenceId);
    final Duration? captured = gateway.capturedDuration;
    expect(captured, isNotNull);
    // Correct: the remaining time to the absolute deadline (~2 minutes).
    // The bug recomputed the full original 10-minute duration from the
    // stale press time instead, which this must not match.
    expect(captured!.inSeconds, greaterThan(0));
    expect(captured.inSeconds, lessThan(const Duration(minutes: 3).inSeconds));
    controller.dispose();
  });

  test(
      'draining a queued native Taken action preserves the instant the household actually acted, not the drain time',
      () async {
    final FakeSecureStore store = FakeSecureStore();
    final DeviceIdentityStore identity = DeviceIdentityStore(store);
    final EncryptedOfflineOutbox doseOutbox = EncryptedOfflineOutbox(store);
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    // Household-wide scope: this test exercises drained-native-action
    // timestamp semantics, not the per-profile capability grant system.
    final session = sessionFor(mode: ProfileScopeMode.household);
    final DateTime rawNow = DateTime.now().toUtc();
    // Truncated to whole seconds so the exact-equality check below is not
    // sensitive to sub-second precision surviving the outbox's own
    // encode/decode round trip.
    final DateTime now = DateTime.utc(
      rawNow.year,
      rawNow.month,
      rawNow.day,
      rawNow.hour,
      rawNow.minute,
      rawNow.second,
    );
    // The notification action button was actually tapped 6 hours ago, well
    // before this device finally reconnected and drained the queued
    // native action.
    final DateTime actualTap = now.subtract(const Duration(hours: 6));
    const String occurrenceId = '00000000-0000-4000-8000-000000000003';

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
            scheduledAt: actualTap,
            doseQuantity: 1,
            doseUnit: 'tablet',
            status: 'overdue',
          ),
        ],
        doseHistory: const <MobileDoseRecord>[],
        stockLots: const <MobileStockLot>[],
      ),
    );

    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 1,
      cache: cache,
      apiFactory: (_) => _UnusedWriteApi(),
      authorizationOffline: true,
      authorizationIsCurrent: (_) => true,
      doseOutbox: doseOutbox,
      deviceIdentity: identity,
    );

    await controller.initialize();

    final bool handled = await controller.handlePlatformAction(
      occurrenceId,
      'taken',
      occurredAt: actualTap,
      sourceActionId: '00000000-0000-4000-8000-000000000005',
      synchronize: false,
    );

    expect(handled, isTrue);
    final List<DoseEvent> pending = await doseOutbox.pending();
    expect(pending, hasLength(1));
    expect(pending.single.occurrenceId, occurrenceId);
    // Correct: the real tap instant. The bug replaced this with whatever
    // "now" happened to be when the drain finally ran.
    expect(pending.single.occurredAt, actualTap);
    controller.dispose();
  });
}
