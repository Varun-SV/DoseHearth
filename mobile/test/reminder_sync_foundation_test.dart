import 'dart:async';

import 'package:dosehearth_mobile/src/auth/auth_api.dart';
import 'package:dosehearth_mobile/src/auth/auth_models.dart';
import 'package:dosehearth_mobile/src/auth/insecure_transport_consent.dart';
import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_cache.dart';
import 'package:dosehearth_mobile/src/data/mobile_data_controller.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:dosehearth_mobile/src/domain/dose_event.dart';
import 'package:dosehearth_mobile/src/domain/reminder_interaction.dart';
import 'package:dosehearth_mobile/src/reminders/push_token_gateway.dart';
import 'package:dosehearth_mobile/src/reminders/reminder_gateway.dart';
import 'package:dosehearth_mobile/src/sync/device_identity.dart';
import 'package:dosehearth_mobile/src/sync/encrypted_offline_outbox.dart';
import 'package:dosehearth_mobile/src/sync/encrypted_reminder_outbox.dart';
import 'package:flutter_test/flutter_test.dart';

import 'test_support.dart';

void main() {
  test('device identity is stable and sequences concurrent commands', () async {
    final FakeSecureStore store = FakeSecureStore();
    final DeviceIdentityStore identity = DeviceIdentityStore(store);

    final String first = await identity.deviceId();
    final String second = await identity.deviceId();
    final List<int> sequences = await Future.wait(<Future<int>>[
      identity.nextSequence(),
      identity.nextSequence(),
      identity.nextSequence(),
    ]);

    expect(second, first);
    expect(first, matches(RegExp(r'^[0-9a-f-]{36}$')));
    expect(sequences, <int>[1, 2, 3]);
  });

  test('reminder interaction outbox is independent and ordered', () async {
    final EncryptedReminderOutbox outbox =
        EncryptedReminderOutbox(FakeSecureStore());
    await outbox.append(_event('second', 2, ReminderInteraction.snoozed));
    await outbox.append(_event('first', 1, ReminderInteraction.shown));

    final List<ReminderInteractionEvent> pending = await outbox.pending();
    expect(
      pending.map((ReminderInteractionEvent item) => item.eventId),
      <String>['first', 'second'],
    );
    expect(pending.last.toApiJson()['interaction'], 'snoozed');
    expect(pending.last.toApiJson()['snooze_until'], isNotNull);

    await outbox.acknowledge(<String>['first']);
    expect((await outbox.pending()).single.eventId, 'second');
  });

  test('dose and reminder outboxes replay in the global device order', () async {
    final FakeSecureStore store = FakeSecureStore();
    final EncryptedOfflineOutbox doseOutbox = EncryptedOfflineOutbox(store);
    final EncryptedReminderOutbox reminderOutbox =
        EncryptedReminderOutbox(store);
    await doseOutbox.append(
      DoseEvent(
        eventId: 'dose-second',
        deviceId: '00000000-0000-4000-8000-000000000001',
        deviceSequence: 2,
        regimenId: '00000000-0000-4000-8000-000000000002',
        occurrenceId: '00000000-0000-4000-8000-000000000003',
        expectedRevision: 0,
        resolution: DoseResolution.taken,
        occurredAt: DateTime.utc(2026, 8, 21, 8, 1),
      ),
    );
    await reminderOutbox.append(
      _event('reminder-first', 1, ReminderInteraction.dismissed),
    );
    final _WriteApi api = _WriteApi();
    final MobileDataController controller = MobileDataController(
      session: sessionFor(),
      authorizationGeneration: 1,
      cache: MobileSnapshotCache(store),
      apiFactory: (_) => api,
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
      doseOutbox: doseOutbox,
      reminderOutbox: reminderOutbox,
    );

    await controller.refresh();

    expect(api.commands, <String>['reminder:1:dismissed', 'dose:2:taken']);
    expect(await doseOutbox.pending(), isEmpty);
    expect(await reminderOutbox.pending(), isEmpty);
    controller.dispose();
  });

  test('offline launch rebuilds native reminders from verified cache', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    // Household-wide scope: this test exercises reminder-rebuild-from-cache
    // semantics, not the per-profile capability grant system.
    final session = sessionFor(mode: ProfileScopeMode.household);
    final DateTime occurredAt = DateTime.now().toUtc();
    final DateTime scheduledAt = occurredAt.subtract(const Duration(minutes: 1));
    final EncryptedReminderOutbox reminderOutbox =
        EncryptedReminderOutbox(store);
    await reminderOutbox.append(
      ReminderInteractionEvent(
        eventId: '00000000-0000-4000-8000-000000000004',
        deviceId: '00000000-0000-4000-8000-000000000001',
        deviceSequence: 1,
        regimenId: '00000000-0000-4000-8000-000000000002',
        occurrenceId: '00000000-0000-4000-8000-000000000003',
        scheduledAt: scheduledAt,
        expectedRevision: 0,
        interaction: ReminderInteraction.shown,
        occurredAt: occurredAt,
      ),
    );
    await cache.save(
      session,
      MobileSnapshot(
        householdId: session.householdId,
        syncedAt: DateTime.now().toUtc(),
        profiles: const <MobileProfile>[],
        medications: const <MobileMedication>[],
        regimens: const <MobileRegimen>[],
        today: <MobileScheduledDose>[
          MobileScheduledDose(
            occurrenceId: '00000000-0000-4000-8000-000000000003',
            regimenId: '00000000-0000-4000-8000-000000000002',
            profileId: 'profile-1',
            profileName: 'Profile',
            medicationId: 'medication-1',
            medicationWording: 'Medication',
            scheduledAt: scheduledAt,
            doseQuantity: 1,
            doseUnit: 'tablet',
            status: 'upcoming',
          ),
        ],
        doseHistory: const <MobileDoseRecord>[],
        stockLots: const <MobileStockLot>[],
      ),
    );
    final _ReminderGateway gateway = _ReminderGateway();
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 1,
      cache: cache,
      apiFactory: (_) => _WriteApi(),
      authorizationOffline: true,
      authorizationIsCurrent: (_) => true,
      reminderOutbox: reminderOutbox,
      reminderGateway: gateway,
    );

    await controller.initialize();

    expect(gateway.replaced.single.occurrenceId,
        '00000000-0000-4000-8000-000000000003');
    expect(
      gateway.replaced.single.scheduledAt,
      occurredAt.add(const Duration(minutes: 15)),
    );
    expect(gateway.replaced.single.hasBeenShown, isTrue);
    controller.dispose();
  });

  test('read-only guest scope does not install native write actions', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    final session = sessionFor(
      role: 'guest',
      mode: ProfileScopeMode.delegated,
    );
    await cache.save(
      session,
      MobileSnapshot(
        householdId: session.householdId,
        syncedAt: DateTime.now().toUtc(),
        profiles: const <MobileProfile>[],
        medications: const <MobileMedication>[],
        regimens: const <MobileRegimen>[],
        today: <MobileScheduledDose>[
          MobileScheduledDose(
            occurrenceId: '00000000-0000-4000-8000-000000000003',
            regimenId: '00000000-0000-4000-8000-000000000002',
            profileId: 'profile-1',
            profileName: 'Profile',
            medicationId: 'medication-1',
            medicationWording: 'Medication',
            scheduledAt: DateTime.now().toUtc().add(const Duration(minutes: 5)),
            doseQuantity: 1,
            doseUnit: 'tablet',
            status: 'upcoming',
          ),
        ],
        doseHistory: const <MobileDoseRecord>[],
        stockLots: const <MobileStockLot>[],
      ),
    );
    final _ReminderGateway gateway = _ReminderGateway();
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 1,
      cache: cache,
      apiFactory: (_) => _WriteApi(),
      authorizationOffline: true,
      authorizationIsCurrent: (_) => true,
      reminderGateway: gateway,
    );

    await controller.initialize();

    expect(gateway.replaced, isEmpty);
    controller.dispose();
  });

  test('blocked notification permission leaves the native schedule empty', () async {
    final FakeSecureStore store = FakeSecureStore();
    final MobileSnapshotCache cache = MobileSnapshotCache(store);
    final session = sessionFor();
    await cache.save(
      session,
      MobileSnapshot(
        householdId: session.householdId,
        syncedAt: DateTime.now().toUtc(),
        profiles: const <MobileProfile>[],
        medications: const <MobileMedication>[],
        regimens: const <MobileRegimen>[],
        today: <MobileScheduledDose>[
          MobileScheduledDose(
            occurrenceId: '00000000-0000-4000-8000-000000000003',
            regimenId: '00000000-0000-4000-8000-000000000002',
            profileId: 'profile-1',
            profileName: 'Profile',
            medicationId: 'medication-1',
            medicationWording: 'Medication',
            scheduledAt: DateTime.now().toUtc().add(const Duration(minutes: 5)),
            doseQuantity: 1,
            doseUnit: 'tablet',
            status: 'upcoming',
          ),
        ],
        doseHistory: const <MobileDoseRecord>[],
        stockLots: const <MobileStockLot>[],
      ),
    );
    final _ReminderGateway gateway = _ReminderGateway(authorized: false);
    final MobileDataController controller = MobileDataController(
      session: session,
      authorizationGeneration: 1,
      cache: cache,
      apiFactory: (_) => _WriteApi(),
      authorizationOffline: true,
      authorizationIsCurrent: (_) => true,
      reminderGateway: gateway,
    );

    await controller.initialize();

    expect(gateway.replaced, isEmpty);
    controller.dispose();
  });

  test('HTTP requires explicit per-server consent and never downgrades HTTPS', () async {
    expect(
      () => normalizeDoseHearthServerUrl('http://192.168.1.20:8765'),
      throwsFormatException,
    );
    final String insecure = normalizeDoseHearthServerUrl(
      'http://192.168.1.20:8765/',
      allowInsecureHttp: true,
    );
    expect(insecure, 'http://192.168.1.20:8765');
    expect(
      normalizeDoseHearthServerUrl(
        'https://dosehearth.example/',
        allowInsecureHttp: true,
      ),
      'https://dosehearth.example',
    );

    final FakeSecureStore secureStore = FakeSecureStore();
    final InsecureTransportConsentStore consent =
        InsecureTransportConsentStore(secureStore);
    expect(await consent.contains(insecure), isFalse);
    await consent.approve(insecure);
    expect(await consent.contains(insecure), isTrue);
    expect(await consent.contains('http://other-server:8765'), isFalse);
    await consent.revoke(insecure);
    expect(await consent.contains(insecure), isFalse);
  });

  test('push tokens are exchanged once and again after relay invalidation', () async {
    final FakeSecureStore store = FakeSecureStore();
    final _WriteApi api = _WriteApi(
      pushStatus: const MobilePushRegistrationStatus(
        enabled: true,
        registrationRequired: false,
      ),
    );
    final _PushGateway gateway = _PushGateway();
    final MobileDataController controller = MobileDataController(
      // Household-wide scope: this test exercises push-token exchange and
      // invalidation semantics, not the per-profile capability grant system.
      session: sessionFor(mode: ProfileScopeMode.household),
      authorizationGeneration: 1,
      cache: MobileSnapshotCache(store),
      apiFactory: (_) => api,
      authorizationOffline: false,
      authorizationIsCurrent: (_) => true,
      deviceIdentity: DeviceIdentityStore(store),
      pushTokenGateway: gateway,
    );

    await controller.refresh();
    await controller.refresh();

    expect(api.pushRegistrationCalls, 1);
    expect(gateway.providerTokenCalls, 1);
    expect(api.pushStatusCalls, 2);

    api.pushStatus = const MobilePushRegistrationStatus(
      enabled: true,
      registrationRequired: true,
    );
    await controller.refresh();

    expect(api.pushRegistrationCalls, 2);
    expect(gateway.providerTokenCalls, 2);
    controller.dispose();
  });
}

class _ReminderGateway implements ReminderGateway {
  _ReminderGateway({this.authorized = true});

  final bool authorized;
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
  Future<bool> get notificationAuthorizationGranted async => authorized;

  @override
  Future<bool> requestNotificationAuthorization() async => true;

  @override
  Future<bool> get fullScreenReminderAvailable async => false;

  @override
  Future<void> openPlatformPermissionSettings() async {}
}

class _WriteApi implements DoseHearthDataApi, DoseHearthWriteApi {
  _WriteApi({
    this.pushStatus = const MobilePushRegistrationStatus(
      enabled: false,
      registrationRequired: false,
    ),
  });

  final List<String> commands = <String>[];
  MobilePushRegistrationStatus pushStatus;
  int pushStatusCalls = 0;
  int pushRegistrationCalls = 0;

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
  Future<MobileDoseRecord> logDose(
    String accessToken,
    DoseEvent event,
  ) async {
    commands.add('dose:${event.deviceSequence}:${event.resolution.name}');
    final DateTime now = DateTime.utc(2026, 8, 21, 8, 2);
    return MobileDoseRecord(
      id: event.eventId,
      regimenId: event.regimenId,
      profileId: 'profile-1',
      occurrenceId: event.occurrenceId,
      action: event.resolution.name,
      occurredAt: event.occurredAt,
      recordedAt: now,
    );
  }

  @override
  Future<Map<String, Object?>> logReminderInteraction(
    String accessToken,
    ReminderInteractionEvent event,
  ) async {
    commands.add(
      'reminder:${event.deviceSequence}:${event.interaction.wireName}',
    );
    return <String, Object?>{'revision': event.expectedRevision + 1};
  }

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
  }) async {
    pushStatusCalls += 1;
    return pushStatus;
  }

  @override
  Future<void> registerPushProviderToken(
    String accessToken, {
    required String deviceId,
    required String platform,
    required String providerToken,
  }) async {
    pushRegistrationCalls += 1;
  }

  @override
  Future<void> disablePushSubscription(
    String accessToken, {
    required String deviceId,
  }) async {}

}

class _PushGateway implements PushTokenGateway {
  final StreamController<void> _wake = StreamController<void>.broadcast();
  final StreamController<String> _tokens = StreamController<String>.broadcast();
  int providerTokenCalls = 0;

  @override
  bool get buildConfigured => true;

  @override
  String? get platform => 'android';

  @override
  Stream<String> get tokenChanges => _tokens.stream;

  @override
  Stream<void> get wakeEvents => _wake.stream;

  @override
  Future<String?> providerToken() async {
    providerTokenCalls += 1;
    return 'provider-token-that-is-never-stored';
  }

  @override
  Future<void> dispose() async {
    await _wake.close();
    await _tokens.close();
  }
}

ReminderInteractionEvent _event(
  String eventId,
  int sequence,
  ReminderInteraction interaction,
) {
  final DateTime occurredAt = DateTime.utc(2026, 8, 21, 8, sequence);
  return ReminderInteractionEvent(
    eventId: eventId,
    deviceId: '00000000-0000-4000-8000-000000000001',
    deviceSequence: sequence,
    regimenId: '00000000-0000-4000-8000-000000000002',
    occurrenceId: '00000000-0000-4000-8000-000000000003',
    scheduledAt: DateTime.utc(2026, 8, 21, 8),
    expectedRevision: sequence - 1,
    interaction: interaction,
    occurredAt: occurredAt,
    snoozeUntil: interaction == ReminderInteraction.snoozed
        ? occurredAt.add(const Duration(minutes: 10))
        : null,
  );
}
