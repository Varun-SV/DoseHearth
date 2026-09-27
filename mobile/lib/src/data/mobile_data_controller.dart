import 'dart:async';

import 'package:flutter/foundation.dart';

import '../auth/auth_api.dart';
import '../auth/auth_models.dart';
import '../domain/dose_event.dart';
import '../domain/reminder_interaction.dart';
import '../reminders/push_token_gateway.dart';
import '../reminders/reminder_gateway.dart';
import '../sync/device_identity.dart';
import '../sync/encrypted_offline_outbox.dart';
import '../sync/encrypted_reminder_outbox.dart';
import 'mobile_api.dart';
import 'mobile_cache.dart';
import 'mobile_models.dart';

class MobileDoseSyncConflict {
  const MobileDoseSyncConflict({
    required this.event, required this.message, this.canApplyAsCorrection = true,
  });

  final DoseEvent event;
  final String message;
  final bool canApplyAsCorrection;
}

class MobileReminderSyncConflict {
  const MobileReminderSyncConflict({required this.event, required this.message});

  final ReminderInteractionEvent event;
  final String message;
}

bool _isReviewableRejection(int status) =>
    status >= 400 && status < 500 &&
    status != 401 && status != 403 && status != 408 && status != 425 && status != 429;

int _outboxSequence(Object command) => switch (command) {
      DoseEvent event => event.deviceSequence,
      ReminderInteractionEvent event => event.deviceSequence,
      _ => throw StateError('Unsupported mobile outbox command.'),
    };

class _SyncCandidate {
  const _SyncCandidate({
    required this.profiles,
    required this.medications,
    required this.regimens,
    required this.today,
    required this.doseHistory,
    required this.stockLots,
    required this.caregiverInbox,
    this.todayUnavailableReason,
  });

  final List<MobileProfile> profiles;
  final List<MobileMedication> medications;
  final List<MobileRegimen> regimens;
  final List<MobileScheduledDose> today;
  final List<MobileDoseRecord> doseHistory;
  final List<MobileStockLot> stockLots;
  final List<MobileCaregiverAlert> caregiverInbox;
  final String? todayUnavailableReason;
}

class _LocalReminderProjection {
  const _LocalReminderProjection({
    required this.nextAlertAt,
    required this.reAlertCount,
    required this.hasBeenShown,
  });

  final DateTime? nextAlertAt;
  final int reAlertCount;
  final bool hasBeenShown;
}

class MobileDataController extends ChangeNotifier {
  MobileDataController({
    required this.session,
    required this.authorizationGeneration,
    required MobileSnapshotCache cache,
    required DoseHearthDataApiFactory apiFactory,
    required bool authorizationOffline,
    required bool Function(int generation) authorizationIsCurrent,
    EncryptedOfflineOutbox? doseOutbox,
    EncryptedReminderOutbox? reminderOutbox,
    DeviceIdentityStore? deviceIdentity,
    ReminderGateway? reminderGateway,
    PushTokenGateway? pushTokenGateway,
    this.onAuthorizationRejected,
    Duration requestTimeout = const Duration(seconds: 15),
  })  : _cache = cache,
        _apiFactory = apiFactory,
        _authorizationOffline = authorizationOffline,
        _authorizationIsCurrent = authorizationIsCurrent,
        _doseOutbox = doseOutbox,
        _reminderOutbox = reminderOutbox,
        _deviceIdentity = deviceIdentity,
        _reminderGateway = reminderGateway,
        _pushTokenGateway = pushTokenGateway,
        _requestTimeout = requestTimeout;

  final AuthSession session;
  final int authorizationGeneration;
  final MobileSnapshotCache _cache;
  final DoseHearthDataApiFactory _apiFactory;
  final bool Function(int generation) _authorizationIsCurrent;
  final EncryptedOfflineOutbox? _doseOutbox;
  final EncryptedReminderOutbox? _reminderOutbox;
  final DeviceIdentityStore? _deviceIdentity;
  final ReminderGateway? _reminderGateway;
  final PushTokenGateway? _pushTokenGateway;
  final Future<void> Function()? onAuthorizationRejected;
  final Duration _requestTimeout;

  bool _authorizationOffline;
  bool _disposed = false;
  bool _loading = true;
  bool _syncing = false;
  bool _usingCachedData = false;
  bool _snapshotPersisted = false;
  bool _handlingAuthorizationRejection = false;
  String? _message;
  MobileSnapshot? _snapshot;
  final Set<String> _queuedOccurrenceIds = <String>{};
  final Map<String, int> _pendingReminderCounts = <String, int>{};
  final Map<String, List<ReminderInteractionEvent>>
      _pendingReminderEventsByOccurrence =
      <String, List<ReminderInteractionEvent>>{};
  final Map<String, MobileDoseSyncConflict> _doseConflicts =
      <String, MobileDoseSyncConflict>{};
  final Map<String, MobileReminderSyncConflict> _reminderConflicts =
      <String, MobileReminderSyncConflict>{};
  bool? _notificationsAuthorized;
  bool? _exactSchedulingAvailable;
  bool _pushRegistered = false;
  StreamSubscription<void>? _pushWakeSubscription;
  StreamSubscription<String>? _pushTokenSubscription;
  Timer? _capabilityExpiryTimer;

  bool get loading => _loading;
  bool get syncing => _syncing;
  bool get usingCachedData => _usingCachedData;
  bool get snapshotPersisted => _snapshotPersisted;
  String? get message => _message;
  MobileSnapshot? get snapshot => _snapshot;
  Set<String> get queuedOccurrenceIds =>
      Set<String>.unmodifiable(_queuedOccurrenceIds);
  bool? get notificationsAuthorized => _notificationsAuthorized;
  bool? get exactSchedulingAvailable => _exactSchedulingAvailable;
  bool canResolveDoseFor(String profileId) =>
      session.role != 'guest' &&
      (session.profileScope.householdWide ||
          session.profileScope.allows(profileId, 'log_dose', 'doses'));
  List<MobileDoseSyncConflict> get doseConflicts =>
      List<MobileDoseSyncConflict>.unmodifiable(_doseConflicts.values);
  List<MobileReminderSyncConflict> get reminderConflicts =>
      List<MobileReminderSyncConflict>.unmodifiable(
        _reminderConflicts.values,
      );

  bool get _valid =>
      !_disposed &&
      _authorizationIsCurrent(authorizationGeneration) &&
      !session.isExpired;

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    _capabilityExpiryTimer?.cancel();
    unawaited(_pushWakeSubscription?.cancel());
    unawaited(_pushTokenSubscription?.cancel());
    unawaited(_pushTokenGateway?.dispose());
    super.dispose();
  }

  void _listenForPushChanges() {
    final PushTokenGateway? gateway = _pushTokenGateway;
    if (gateway == null || _pushWakeSubscription != null) return;
    _pushWakeSubscription = gateway.wakeEvents.listen((_) {
      if (!_authorizationOffline) unawaited(refresh());
    });
    _pushTokenSubscription = gateway.tokenChanges.listen((String _) {
      _pushRegistered = false;
      if (!_authorizationOffline) unawaited(refresh());
    });
  }

  Future<T> _bounded<T>(Future<T> operation) async {
    try {
      return await operation.timeout(_requestTimeout);
    } on TimeoutException {
      throw const AuthApiNetworkException('DoseHearth server request timed out.');
    }
  }

  Future<T> _requestForSync<T>(Future<T> operation) async {
    try {
      return await _bounded<T>(operation);
    } on AuthApiHttpException catch (error) {
      if (error.statusCode == 401 || error.statusCode == 403) {
        await _handleAuthorizationRejection();
      }
      rethrow;
    }
  }

  Future<void> _handleAuthorizationRejection() async {
    if (_handlingAuthorizationRejection || !_valid) return;
    _handlingAuthorizationRejection = true;
    _snapshot = null;
    _usingCachedData = false;
    _snapshotPersisted = false;
    _message = 'Your server authorization changed. Signing out…';
    _notify();

    final Future<void> Function()? callback = onAuthorizationRejected;
    if (callback != null) {
      try {
        await callback();
      } on Object {
        // The auth layer owns the fail-closed transition. Cache cleanup below
        // remains best effort even if the callback itself reports a failure.
      }
    }

    try {
      await _cache.clear(session);
    } on Object {
      // Best effort only. Server rejection has already invalidated the visible
      // snapshot and started the authorization transition above.
    }

    if (_valid) {
      _handlingAuthorizationRejection = false;
    }
  }

  /// Restrict a snapshot to [allowed], dropping every record belonging to a
  /// profile outside it. Used both when a scoped sync lands and when a
  /// delegated grant expires on a device that may be offline.
  MobileSnapshot _scopedToProfiles(MobileSnapshot source, Set<String> allowed) {
    final List<MobileRegimen> regimens = source.regimens
        .where((MobileRegimen item) => allowed.contains(item.profileId))
        .toList();
    final List<MobileScheduledDose> today = source.today
        .where((MobileScheduledDose item) => allowed.contains(item.profileId))
        .toList();
    // A caregiver can be granted inventory access (view_inventory) without
    // schedule access, so the server can authorize stock lots for medications
    // that never appear in this account's regimens or today's schedule.
    // Deriving medicationIds from schedule collections alone would then filter
    // those lots (and their medication metadata) back out even though the
    // server already scoped them correctly for this account.
    final Set<String> medicationIds = <String>{
      ...regimens.map((MobileRegimen item) => item.medicationId),
      ...today.map((MobileScheduledDose item) => item.medicationId),
      ...source.stockLots.map((MobileStockLot item) => item.medicationId),
    };
    return MobileSnapshot(
      householdId: source.householdId,
      syncedAt: source.syncedAt,
      profiles: List<MobileProfile>.unmodifiable(
        source.profiles.where((MobileProfile item) => allowed.contains(item.id)),
      ),
      medications: List<MobileMedication>.unmodifiable(
        source.medications
            .where((MobileMedication item) => medicationIds.contains(item.id)),
      ),
      regimens: List<MobileRegimen>.unmodifiable(regimens),
      today: List<MobileScheduledDose>.unmodifiable(today),
      doseHistory: List<MobileDoseRecord>.unmodifiable(
        source.doseHistory
            .where((MobileDoseRecord item) => allowed.contains(item.profileId)),
      ),
      stockLots: List<MobileStockLot>.unmodifiable(
        source.stockLots.where(
          (MobileStockLot item) => medicationIds.contains(item.medicationId),
        ),
      ),
      caregiverInbox: List<MobileCaregiverAlert>.unmodifiable(
        source.caregiverInbox
            .where((MobileCaregiverAlert item) => allowed.contains(item.profileId)),
      ),
      todayUnavailableReason: source.todayUnavailableReason,
    );
  }

  /// Profiles this account still holds at least one unexpired capability on.
  /// A grant whose own `expiresAt` has passed contributes nothing, which is
  /// what makes an expiry narrow the visible scope rather than end the
  /// session.
  Set<String> _profilesWithLiveCapability() {
    if (session.profileScope.householdWide) {
      return session.profileScope.profileIdSet;
    }
    final DateTime now = DateTime.now().toUtc();
    return <String>{
      for (final ProfileCapability capability in session.profileScope.capabilities)
        if (capability.expiresAt == null || capability.expiresAt!.isAfter(now))
          capability.profileId,
    };
  }

  /// One delegated grant reaching its own `expiresAt` is not a sign-out.
  ///
  /// The session token and every other grant remain valid, so this narrows
  /// the cached scope instead of ending the session: records for the lapsed
  /// profiles are dropped from memory and re-committed out of the encrypted
  /// cache, and their native reminders are cancelled so the device stops
  /// alerting for a profile it may no longer display. The cache is rewritten
  /// as one whole generation rather than having rows deleted from it, which
  /// is what keeps the single-envelope commit point intact -- a partial
  /// delete is exactly how a stale row resurrects a record a newer write
  /// removed.
  Future<void> _handleCapabilityExpiry() async {
    if (!_valid) return;
    // A household-wide session has no per-profile grants to lapse, and its
    // profileIds list is empty by construction -- narrowing against it would
    // erase a manager's whole cache. The expiry timer never arms in that mode;
    // this guard keeps that from being the only thing standing between a
    // future caller and that outcome.
    if (session.profileScope.householdWide) return;
    final Set<String> live = _profilesWithLiveCapability();
    MobileSnapshot? current = _snapshot;
    if (current == null) {
      try {
        current = await _cache.load(session);
      } on Object {
        current = null;
      }
      if (!_valid) return;
    }
    if (current == null) {
      // Nothing in memory and nothing readable from the cache -- it failed to
      // decrypt, or this is a cold start with no saved generation. Native
      // reminders can still be installed from a previous run, and without a
      // snapshot there is no way to tell which of them belong to the lapsed
      // grant. Fail closed and remove all of them: a reminder left firing for
      // a profile this account may no longer be allowed to see is the one
      // outcome that is never acceptable, and the next successful sync
      // rebuilds the survivors from the narrowed scope.
      _snapshot = null;
      _usingCachedData = false;
      _snapshotPersisted = false;
      try {
        await _reminderGateway?.clearAllReminderState();
      } on Object {
        // Best effort. The visible snapshot is empty either way.
      }
      try {
        await _cache.clear(session);
      } on Object {
        // A cache that could not be read cannot be narrowed either. Clearing
        // it stops a later readable generation from restoring exactly what
        // the lapsed grant used to authorize.
      }
      _message =
          'A delegated access grant expired. Reconnect to reload what is still authorized.';
      _notify();
      if (!_valid) return;
      _scheduleCapabilityExpiryTransition();
      return;
    }
    {
      final Set<String> lapsed = <String>{
        for (final MobileProfile profile in current.profiles)
          if (!live.contains(profile.id)) profile.id,
      };
      if (lapsed.isNotEmpty) {
        // Cancel before narrowing the snapshot: these are the only records
        // that still name the occurrences whose alarms must go away.
        for (final MobileScheduledDose dose in current.today) {
          if (!lapsed.contains(dose.profileId)) continue;
          try {
            await _reminderGateway?.cancelOccurrence(dose.occurrenceId);
          } on Object {
            // Best effort: the snapshot narrowing below still blocks display,
            // and a later replaceSchedule rebuilds from the narrowed set.
          }
        }
        if (!_valid) return;
      }
      final MobileSnapshot narrowed = _scopedToProfiles(current, live);
      _snapshot = narrowed;
      _message = 'A delegated access grant expired. Showing only what is still authorized.';
      _notify();
      try {
        await _cache.save(session, narrowed, stillValid: () => _valid);
      } on Object {
        // The in-memory view is already narrowed, which is what governs
        // display; a failed rewrite is retried by the next successful sync.
      }
      if (!_valid) return;
    }
    // A later grant may still be pending its own deadline.
    _scheduleCapabilityExpiryTransition();
  }

  /// A delegated caregiver/guest's cached data is only as trustworthy as
  /// their narrowest still-active grant. Their session token can outlive an
  /// individual profile capability by design (grants are revocable
  /// independent of sign-out), so a device left offline past that grant's
  /// own `expiresAt` must stop treating the cached schedule, dose history,
  /// and inventory it already downloaded as still authorized -- the same
  /// fail-closed transition a rejected session already gets.
  DateTime? _earliestCapabilityExpiry() {
    if (session.profileScope.householdWide) return null;
    DateTime? earliest;
    for (final ProfileCapability capability in session.profileScope.capabilities) {
      final DateTime? expiresAt = capability.expiresAt;
      if (expiresAt == null) continue;
      if (earliest == null || expiresAt.isBefore(earliest)) {
        earliest = expiresAt;
      }
    }
    return earliest;
  }

  /// Only schedules for a deadline still ahead. A deadline already in the
  /// past is handled by [initialize] itself, which must await the narrowing
  /// (rewriting the cache) before it goes on to read that same cache back --
  /// a Timer fired here with `unawaited` would race that read and could
  /// lose, leaving the stale snapshot loaded anyway.
  void _scheduleCapabilityExpiryTransition() {
    _capabilityExpiryTimer?.cancel();
    if (session.profileScope.householdWide) return;
    // The earliest deadline *still ahead*, not the earliest overall. Once one
    // grant has lapsed its timestamp stays in the scope, so scheduling from
    // the global earliest would keep resolving to that past instant and never
    // arm again -- a second grant expiring later would then never narrow the
    // cache while the app stayed open. (The old behaviour ended the session,
    // so there was never a next deadline to arm for.)
    final DateTime now = DateTime.now().toUtc();
    DateTime? next;
    for (final ProfileCapability capability in session.profileScope.capabilities) {
      final DateTime? expiresAt = capability.expiresAt;
      if (expiresAt == null || !expiresAt.isAfter(now)) continue;
      if (next == null || expiresAt.isBefore(next)) next = expiresAt;
    }
    if (next == null) return;
    _capabilityExpiryTimer = Timer(next.difference(now), () {
      unawaited(_handleCapabilityExpiry());
    });
  }

  Future<void> initialize({Future<void> Function()? onCacheReady}) async {
    final DateTime? earliestCapabilityExpiry = _earliestCapabilityExpiry();
    if (earliestCapabilityExpiry != null &&
        !earliestCapabilityExpiry.isAfter(DateTime.now().toUtc())) {
      // The device was offline (or simply closed) when a delegated grant's
      // own deadline passed; a background Timer would never have fired for
      // that case, so catch it here instead, before the cache this
      // controller is about to read back could still hold what that grant
      // used to authorize. Awaiting is the point: the narrowed generation
      // must be committed before the load below reads it. The handler
      // re-arms the timer for whichever grant expires next.
      await _handleCapabilityExpiry();
      if (!_valid) return;
    } else {
      _scheduleCapabilityExpiryTransition();
    }
    _listenForPushChanges();
    await _loadQueuedOutboxState();
    if (!_valid) return;
    final MobileSnapshot? cached = await _cache.load(session);
    if (!_valid) return;
    if (cached != null) {
      _snapshot = cached;
      _usingCachedData = true;
      _snapshotPersisted = true;
      _notify();
    }
    if (onCacheReady != null) await onCacheReady();
    if (!_valid) return;
    // Rebuild native reminders from the last server-verified horizon even when
    // the home server is currently offline. This is especially important on
    // iOS, where each launch can refill the nearest slice allowed by the
    // platform's pending-notification limit.
    if (cached != null) {
      await _replaceNativeReminderSchedule(cached);
    }
    if (!_valid) return;
    if (_authorizationOffline) {
      _loading = false;
      if (cached == null) {
        _message = 'No previously synced medication data is available offline.';
      }
      _notify();
      return;
    }
    await refresh();
  }

  Future<void> updateAuthorizationOffline(bool value) async {
    if (!_valid) return;
    final bool wasOffline = _authorizationOffline;
    _authorizationOffline = value;
    if (wasOffline && !value) await refresh();
  }

  Future<_SyncCandidate> _readCandidate(
    DoseHearthDataApi api,
    String token,
  ) async {
    // Regimens are read alongside the occurrence horizon. Travel-local rules
    // use the server's persisted, audited travel contexts; the phone never
    // infers a schedule change from its own transient timezone.
    final List<Object> base = await Future.wait<Object>(
      <Future<Object>>[
        _requestForSync<List<MobileProfile>>(api.profiles(token)),
        _requestForSync<List<MobileMedication>>(api.medications(token)),
        _requestForSync<List<MobileRegimen>>(api.regimens(token)),
        _requestForSync<List<MobileDoseRecord>>(api.doseHistory(token)),
        _requestForSync<List<MobileStockLot>>(api.stockLots(token)),
      ],
      eagerError: true,
    );

    final List<MobileRegimen> regimens = base[2] as List<MobileRegimen>;
    final List<MobileScheduledDose> today =
        await _requestForSync<List<MobileScheduledDose>>(api.today(token));
    // The server omits travel-local occurrences from the schedule until a
    // verified travel context exists for the relevant window, rather than
    // guessing from the phone's own transient timezone, and says so
    // explicitly per regimen. Take that statement rather than inferring it
    // from an empty Today list: a PRN-only rule, a future-dated
    // specific-date rule and a routine-relative rule with no anchor event
    // yet all legitimately produce no occurrence in this horizon, so the
    // old absence test told people to add a travel timezone they had
    // already verified.
    final bool hasUnverifiedTravelLocal = regimens.any(
      (MobileRegimen item) => item.travelContextUnresolved,
    );
    // `is` type promotion only narrows within a subtype hierarchy: it does
    // not carry across sibling interfaces implemented by the same class,
    // so an explicit cast is needed to call a DoseHearthWriteApi member.
    final List<MobileCaregiverAlert> caregiverInbox =
        api is DoseHearthWriteApi && session.role != 'guest'
            ? await _requestForSync<List<MobileCaregiverAlert>>(
                (api as DoseHearthWriteApi).caregiverInbox(token),
              )
            : const <MobileCaregiverAlert>[];

    return _SyncCandidate(
      profiles: base[0] as List<MobileProfile>,
      medications: base[1] as List<MobileMedication>,
      regimens: regimens,
      today: today,
      doseHistory: base[3] as List<MobileDoseRecord>,
      stockLots: base[4] as List<MobileStockLot>,
      caregiverInbox: caregiverInbox,
      todayUnavailableReason: hasUnverifiedTravelLocal
          ? 'Some travel-local doses require a verified travel timezone before '
              'they can be shown here. Add a travel timezone to see them.'
          : null,
    );
  }

  Future<void> refresh() async {
    if (!_valid || _syncing || _authorizationOffline) return;
    _syncing = true;
    _message = null;
    _notify();

    try {
      final DoseHearthDataApi api = _apiFactory(session.serverUrl);
      final String token = session.accessToken;
      if (api is DoseHearthWriteApi) {
        final DoseHearthWriteApi writeApi = api as DoseHearthWriteApi;
        await _replayOutboxes(writeApi, token);
        await _syncPushRegistration(writeApi, token);
      }
      const int maxSnapshotAttempts = 3;
      _SyncCandidate? core;

      for (int attempt = 0; attempt < maxSnapshotAttempts; attempt++) {
        final int revisionBefore =
            await _requestForSync<int>(api.dataRevision(token));
        final _SyncCandidate candidate = await _readCandidate(api, token);
        final int revisionAfter =
            await _requestForSync<int>(api.dataRevision(token));
        if (!_valid) return;
        if (revisionBefore == revisionAfter) {
          core = candidate;
          break;
        }
      }

      if (core == null) {
        throw const AuthApiNetworkException(
          'Household records changed repeatedly during sync. Try refreshing again.',
        );
      }
      if (!_valid) return;

      MobileSnapshot next = MobileSnapshot(
        householdId: session.householdId,
        syncedAt: DateTime.now().toUtc(),
        profiles: core.profiles,
        medications: core.medications,
        regimens: core.regimens,
        today: core.today,
        doseHistory: core.doseHistory,
        stockLots: core.stockLots,
        caregiverInbox: core.caregiverInbox,
        todayUnavailableReason: core.todayUnavailableReason,
      );
      if (!session.profileScope.householdWide) {
        next = _scopedToProfiles(next, session.profileScope.profileIdSet);
      }
      if (!_valid) return;

      // Valid live data is authoritative for the in-memory view. Encrypted
      // cache persistence is secondary and must never gate what the user sees.
      _snapshot = next;
      _usingCachedData = false;
      _snapshotPersisted = false;
      _notify();

      // The cache write and the native reminder replacement are independent
      // failure domains: the server snapshot above is already authoritative,
      // so a cache-save failure must not also skip replacing native alarms
      // (they would otherwise keep firing for removed/rescheduled doses,
      // and newly returned doses would get no local reminder at all until a
      // later cache write happened to succeed).
      bool cacheSaveFailed = false;
      try {
        await _cache.save(session, next, stillValid: () => _valid);
        if (!_valid) return;
        _snapshotPersisted = true;
      } on Object {
        cacheSaveFailed = true;
      }
      if (!_valid) return;

      bool nativeReplaceFailed = false;
      try {
        await _replaceNativeReminderSchedule(next);
      } on Object {
        nativeReplaceFailed = true;
      }
      if (!_valid) return;

      if (cacheSaveFailed || nativeReplaceFailed) {
        final List<String> problems = <String>[
          if (cacheSaveFailed) 'the encrypted offline cache could not be updated',
          if (nativeReplaceFailed) 'this device could not refresh its local reminders',
        ];
        _message = 'Live server data is shown, but ${problems.join(' and ')}.';
      }
    } on AuthApiNetworkException catch (error) {
      if (!_valid) return;
      if (_snapshot == null) {
        _message = 'Could not reach the DoseHearth server. ${error.message}';
      } else if (_usingCachedData) {
        _message = 'Offline · showing the last successful encrypted sync.';
      } else if (_snapshotPersisted) {
        _message =
            'Could not refresh the DoseHearth server. Showing the last server data loaded in this session; this generation is stored in the encrypted offline cache.';
      } else {
        _message =
            'Could not refresh the DoseHearth server. Showing the last live server data loaded in this session; this generation was not saved to the encrypted offline cache.';
      }
    } on AuthApiHttpException catch (error) {
      if (!_valid) return;
      if (error.statusCode == 401 || error.statusCode == 403) {
        // Every request observes authorization failures before reaching this
        // aggregate catch, so there is nothing left to do here.
        return;
      }
      _message = 'Server data sync failed: ${error.message}';
    } on Object {
      if (!_valid) return;
      _message = 'DoseHearth could not decode the server data safely.';
    } finally {
      _loading = false;
      _syncing = false;
      _notify();
    }
  }

  Future<void> _loadQueuedOutboxState() async {
    try {
      final List<DoseEvent> doses =
          await _doseOutbox?.pending() ?? const <DoseEvent>[];
      final List<ReminderInteractionEvent> reminders =
          await _reminderOutbox?.pending() ??
              const <ReminderInteractionEvent>[];
      _queuedOccurrenceIds
        ..addAll(doses.map((DoseEvent item) => item.occurrenceId));
      for (final ReminderInteractionEvent event in reminders) {
        _rememberPendingReminderEvent(event);
      }
    } on Object {
      _message = 'The encrypted offline outbox could not be read safely.';
    }
  }

  void _rememberPendingReminderEvent(ReminderInteractionEvent event) {
    final List<ReminderInteractionEvent> events =
        _pendingReminderEventsByOccurrence.putIfAbsent(
      event.occurrenceId,
      () => <ReminderInteractionEvent>[],
    );
    if (events.any((ReminderInteractionEvent item) => item.eventId == event.eventId)) {
      return;
    }
    events.add(event);
    events.sort(
      (ReminderInteractionEvent left, ReminderInteractionEvent right) =>
          left.deviceSequence.compareTo(right.deviceSequence),
    );
    _pendingReminderCounts[event.occurrenceId] = events.length;
  }

  void _forgetPendingReminderEvent(ReminderInteractionEvent event) {
    final List<ReminderInteractionEvent>? events =
        _pendingReminderEventsByOccurrence[event.occurrenceId];
    if (events == null) return;
    events.removeWhere(
      (ReminderInteractionEvent item) => item.eventId == event.eventId,
    );
    if (events.isEmpty) {
      _pendingReminderEventsByOccurrence.remove(event.occurrenceId);
      _pendingReminderCounts.remove(event.occurrenceId);
    } else {
      _pendingReminderCounts[event.occurrenceId] = events.length;
    }
  }

  Future<void> _replayOutboxes(
    DoseHearthWriteApi api,
    String accessToken,
  ) async {
    final EncryptedOfflineOutbox? doseOutbox = _doseOutbox;
    final EncryptedReminderOutbox? reminderOutbox = _reminderOutbox;
    final List<DoseEvent> doseCommands =
        doseOutbox == null ? const <DoseEvent>[] : await doseOutbox.pending();
    final List<ReminderInteractionEvent> reminderCommands =
        reminderOutbox == null
            ? const <ReminderInteractionEvent>[]
            : await reminderOutbox.pending();
    final List<Object> commands = <Object>[
      ...doseCommands,
      ...reminderCommands,
    ]..sort(
        (Object left, Object right) =>
            _outboxSequence(left).compareTo(_outboxSequence(right)),
      );

    for (final Object command in commands) {
      if (command is DoseEvent) {
        if (doseOutbox == null || _doseConflicts.containsKey(command.eventId)) {
          break;
        }
        try {
          await _requestForSync<MobileDoseRecord>(
            api.logDose(accessToken, command),
          );
          await doseOutbox.acknowledge(<String>[command.eventId]);
          _doseConflicts.remove(command.eventId);
          final bool anotherPending = (await doseOutbox.pending()).any(
            (DoseEvent item) =>
                item.occurrenceId == command.occurrenceId,
          );
          if (!anotherPending) {
            _queuedOccurrenceIds.remove(command.occurrenceId);
          }
        } on AuthApiHttpException catch (error) {
          if (_isReviewableRejection(error.statusCode)) {
            _doseConflicts[command.eventId] = MobileDoseSyncConflict(
              event: command,
              message: error.message,
              canApplyAsCorrection: error.statusCode == 409,
            );
            _message =
                'The server could not accept a queued dose action. It is retained encrypted for review.';
            break;
          }
          rethrow;
        }
      } else if (command is ReminderInteractionEvent) {
        if (reminderOutbox == null ||
            _reminderConflicts.containsKey(command.eventId)) {
          break;
        }
        try {
          await _requestForSync<Map<String, Object?>>(
            api.logReminderInteraction(accessToken, command),
          );
          await reminderOutbox.acknowledge(<String>[command.eventId]);
          _reminderConflicts.remove(command.eventId);
          _forgetPendingReminderEvent(command);
        } on AuthApiHttpException catch (error) {
          if (_isReviewableRejection(error.statusCode)) {
            _reminderConflicts[command.eventId] = MobileReminderSyncConflict(
              event: command,
              message: error.message,
            );
            _message =
                'The server could not accept a queued reminder action. It is retained encrypted for review.';
            break;
          }
          rethrow;
        }
      }
    }
  }

  /// A 4xx the server will keep returning for this exact request. Retrying
  /// cannot clear it, so the queued action has to become reviewable instead
  /// of sitting at the head of the outbox forever.
  ///
  /// A cached action replayed after its regimen was stopped or superseded
  /// gets 422, because the occurrence is no longer generated at all. Only
  /// 409 used to be caught here and everything else was rethrown out of
  /// refresh(), which aborts before any current data is read -- so one such
  /// action blocked every later dose and reminder command indefinitely, and
  /// left no way to see or discard it.
  ///
  /// 401 and 403 stay excluded because the authorization path handles them.
  /// 408 and 429 are the two 4xx codes that explicitly mean "try again".

  Future<void> keepServerDoseResult(String eventId) async {
    final MobileDoseSyncConflict? conflict = _doseConflicts[eventId];
    final EncryptedOfflineOutbox? outbox = _doseOutbox;
    if (conflict == null || outbox == null) return;
    try {
      await outbox.acknowledge(<String>[eventId]);
      _doseConflicts.remove(eventId);
      final bool anotherPending = (await outbox.pending()).any(
        (DoseEvent item) =>
            item.occurrenceId == conflict.event.occurrenceId,
      );
      if (!anotherPending) {
        _queuedOccurrenceIds.remove(conflict.event.occurrenceId);
      }
      _message = 'The server dose result was kept; the conflicting local action was removed.';
      _notify();
      if (!_authorizationOffline) await refresh();
    } on Object {
      _message = 'The conflicting encrypted dose action could not be removed safely.';
      _notify();
    }
  }

  Future<void> applyDoseConflictAsCorrection(String eventId) async {
    final MobileDoseSyncConflict? conflict = _doseConflicts[eventId];
    final EncryptedOfflineOutbox? outbox = _doseOutbox;
    final DeviceIdentityStore? identity = _deviceIdentity;
    if (conflict == null || !conflict.canApplyAsCorrection ||
        outbox == null || identity == null) return;
    MobileScheduledDose? current;
    for (final MobileScheduledDose item
        in _snapshot?.today ?? const <MobileScheduledDose>[]) {
      if (item.occurrenceId == conflict.event.occurrenceId) {
        current = item;
        break;
      }
    }
    if (current == null) {
      _message =
          'The occurrence is no longer in the verified schedule. Keep the server result or refresh before correcting it.';
      _notify();
      return;
    }
    try {
      // Persist the replacement before removing the rejected command. If the
      // app stops between those writes, a retry reuses the durable replacement
      // instead of creating another correction.
      final int currentRevision = current.resolutionRevision;
      final bool replacementAlreadyDurable = (await outbox.pending()).any(
        (DoseEvent item) =>
            item.eventId != eventId &&
            item.occurrenceId == conflict.event.occurrenceId &&
            item.expectedRevision == currentRevision &&
            item.resolution == conflict.event.resolution &&
            item.deviceSequence > conflict.event.deviceSequence,
      );
      if (!replacementAlreadyDurable) {
        final DoseEvent replacement = DoseEvent(
          eventId: uuidV4(),
          deviceId: await identity.deviceId(),
          deviceSequence: await identity.nextSequence(),
          regimenId: conflict.event.regimenId,
          occurrenceId: conflict.event.occurrenceId,
          occurrenceKind: conflict.event.occurrenceKind,
          ruleId: conflict.event.ruleId,
          doseVariantId: conflict.event.doseVariantId,
          scheduledAt: conflict.event.scheduledAt,
          expectedRevision: currentRevision,
          resolution: conflict.event.resolution,
          // Carry forward the administration time the user actually
          // recorded, not the moment they resolve the sync conflict: a
          // dose taken at 08:00 and reconciled at 20:00 must not become a
          // 20:00 administration, which would corrupt dose history and
          // could change PRN rolling-window/minimum-interval checks.
          occurredAt: conflict.event.occurredAt,
          reason: conflict.event.reason,
        );
        await outbox.append(replacement);
      }
      await outbox.acknowledge(<String>[eventId]);
      _doseConflicts.remove(eventId);
      _queuedOccurrenceIds.add(conflict.event.occurrenceId);
      _message = 'A new compensating dose correction was queued against the current server revision.';
      _notify();
      if (!_authorizationOffline) await refresh();
    } on Object {
      _message = 'The compensating correction could not be queued safely.';
      _notify();
    }
  }

  Future<void> discardReminderConflict(String eventId) async {
    final MobileReminderSyncConflict? conflict = _reminderConflicts[eventId];
    final EncryptedReminderOutbox? outbox = _reminderOutbox;
    if (conflict == null || outbox == null) return;
    try {
      await outbox.acknowledge(<String>[eventId]);
      _reminderConflicts.remove(eventId);
      _forgetPendingReminderEvent(conflict.event);
      _message = 'The current server reminder state was kept.';
      _notify();
      if (!_authorizationOffline) await refresh();
    } on Object {
      _message = 'The conflicting encrypted reminder action could not be removed safely.';
      _notify();
    }
  }

  Future<void> _syncPushRegistration(
    DoseHearthWriteApi api,
    String accessToken,
  ) async {
    if (!session.profileScope.allowsAny('view_attention', 'doses')) return;
    try {
      final PushTokenGateway? gateway = _pushTokenGateway;
      final DeviceIdentityStore? identity = _deviceIdentity;
      final ReminderGateway? reminderGateway = _reminderGateway;
      final String? platform = gateway?.platform;
      if (gateway == null || identity == null || platform == null) return;
      final String deviceId = await identity.deviceId();
      final MobilePushRegistrationStatus registration =
          await _requestForSync<MobilePushRegistrationStatus>(
        api.pushRegistrationStatus(
          accessToken,
          deviceId: deviceId,
        ),
      );
      if (!registration.enabled || !_valid) {
        _pushRegistered = false;
        return;
      }
      if (reminderGateway != null &&
          !await reminderGateway.notificationAuthorizationGranted) {
        await _requestForSync<void>(
          api.disablePushSubscription(accessToken, deviceId: deviceId),
        );
        _pushRegistered = false;
        return;
      }
      if (!registration.registrationRequired && _pushRegistered) return;
      // A fresh controller still exchanges once to cover provider-token
      // rotation that occurred while the application was not running.
      if (!gateway.buildConfigured) {
        _message =
            'Remote push is enabled on the server, but this app build has no Firebase delivery configuration. Local reminders continue to work.';
        return;
      }
      final String? token = await gateway.providerToken();
      if (token == null || token.isEmpty || !_valid) return;
      await _requestForSync<void>(
        api.registerPushProviderToken(
          accessToken,
          deviceId: deviceId,
          platform: platform,
          providerToken: token,
        ),
      );
      _pushRegistered = true;
    } on AuthApiHttpException catch (error) {
      if (error.statusCode == 401 || error.statusCode == 403) rethrow;
      _message = 'Push registration is unavailable: ${error.message}';
    } on AuthApiNetworkException catch (error) {
      _message = 'Push registration is temporarily unavailable: ${error.message}';
    } on Object {
      _message = 'Push registration could not be completed safely.';
    }
  }

  Set<DoseResolution> allowedDoseActionsFor(String regimenId) {
    final Iterable<MobileRegimen> matches = (_snapshot?.regimens ??
        const <MobileRegimen>[]).where((MobileRegimen item) => item.id == regimenId);
    final MobileRegimen? regimen = matches.isEmpty ? null : matches.first;
    return DoseResolution.values.where((DoseResolution action) =>
        regimen?.allowsDoseAction(action.name) ?? true).toSet();
  }

  Future<bool> resolveDose(
    MobileScheduledDose dose,
    DoseResolution resolution, {
    String? note,
    DateTime? occurredAt,
    String? sourceActionId,
    bool synchronize = true,
  }) async {
    if (!canResolveDoseFor(dose.profileId) || !_valid) return false;


    if (!allowedDoseActionsFor(dose.regimenId).contains(resolution)) {
      _message = 'This outcome is not allowed by the recorded regimen.';
      _notify();
      return false;
    }

    final EncryptedOfflineOutbox? outbox = _doseOutbox;
    final DeviceIdentityStore? identity = _deviceIdentity;
    if (outbox == null || identity == null) {
      _message = 'Offline dose logging is unavailable on this device.';
      _notify();
      return false;
    }
    try {
      if (sourceActionId != null &&
          (await outbox.pending()).any(
            (DoseEvent item) => item.sourceActionId == sourceActionId,
          )) {
        return true;
      }
      final DoseEvent event = DoseEvent(
        eventId: sourceActionId ?? uuidV4(),
        deviceId: await identity.deviceId(),
        deviceSequence: await identity.nextSequence(),
        regimenId: dose.regimenId,
        occurrenceId: dose.occurrenceId,
        occurrenceKind: 'scheduled',
        ruleId: dose.ruleId.isEmpty ? null : dose.ruleId,
        doseVariantId:
            dose.doseVariantId.isEmpty ? null : dose.doseVariantId,
        scheduledAt: dose.scheduledAt,
        expectedRevision: dose.resolutionRevision,
        resolution: resolution,
        // A drained native "Taken" action carries the instant the household
        // actually acted on the notification, not now (when this device
        // finally got around to processing it) -- the same reasoning
        // applyDoseConflictAsCorrection above preserves an original
        // administration time for.
        occurredAt: occurredAt?.toUtc() ?? DateTime.now().toUtc(),
        reason: note,
        sourceActionId: sourceActionId,
      );
      await outbox.append(event);
      _queuedOccurrenceIds.add(dose.occurrenceId);
      bool localReminderCancelled = true;
      try {
        await _reminderGateway?.cancelOccurrence(dose.occurrenceId);
      } on Object {
        localReminderCancelled = false;
      }
      _message = localReminderCancelled
          ? _authorizationOffline
              ? 'Dose action saved encrypted on this device and will sync when online.'
              : 'Dose action saved to the encrypted outbox; syncing…'
          : 'Dose action was saved, but this device could not cancel its remaining local alerts.';
      _notify();
      if (synchronize && !_authorizationOffline) await refresh();
      return true;
    } on Object {
      _message = 'DoseHearth could not save this dose action safely.';
      _notify();
      return false;
    }
  }

  /// Records an as-needed dose for the explicitly chosen [rule]. A regimen
  /// with more than one PRN rule has no single correct default, so the
  /// caller (the UI, after the person picks one when there is a choice) is
  /// responsible for selecting it -- this never falls back to "the first
  /// rule" on its own.
  Future<bool> recordPrnDose(
    MobileRegimen regimen, {
    required Map<String, Object?> rule,
  }) async {
    if (!canResolveDoseFor(regimen.profileId) || !_valid) return false;
    if (!regimen.canRecordPrnAt(DateTime.now().toUtc())) {
      _message = 'This as-needed regimen is not currently active.';
      _notify();
      return false;
    }
    final EncryptedOfflineOutbox? outbox = _doseOutbox;
    final DeviceIdentityStore? identity = _deviceIdentity;
    if (outbox == null || identity == null) {
      _message = 'This as-needed regimen cannot be recorded on this device.';
      _notify();
      return false;
    }
    try {
      final DoseEvent event = DoseEvent(
        eventId: uuidV4(),
        deviceId: await identity.deviceId(),
        deviceSequence: await identity.nextSequence(),
        regimenId: regimen.id,
        occurrenceId: uuidV4(),
        occurrenceKind: 'prn',
        ruleId: rule['rule_id']?.toString(),
        doseVariantId: rule['dose_variant_id']?.toString(),
        expectedRevision: 0,
        resolution: DoseResolution.taken,
        occurredAt: DateTime.now().toUtc(),
      );
      await outbox.append(event);
      _message = _authorizationOffline
          ? 'As-needed dose saved encrypted and will sync when online.'
          : 'As-needed dose saved; syncing…';
      _notify();
      if (!_authorizationOffline) await refresh();
      return true;
    } on Object {
      _message = 'DoseHearth could not save this as-needed dose safely.';
      _notify();
      return false;
    }
  }

  Future<bool> snoozeDose(
    MobileScheduledDose dose, {
    Duration duration = const Duration(minutes: 10),
    DateTime? occurredAt,
    DateTime? snoozeUntil,
    String? sourceActionId,
    bool synchronize = true,
  }) async {
    if (!dose.canSnooze) {
      _message = 'Only a due or overdue dose can be snoozed.';
      _notify();
      return false;
    }
    final DateTime moment = occurredAt?.toUtc() ?? DateTime.now().toUtc();
    final DateTime until = snoozeUntil?.toUtc() ?? moment.add(duration);
    final bool saved = await _queueReminderInteraction(
      dose,
      ReminderInteraction.snoozed,
      occurredAt: moment,
      snoozeUntil: until,
      sourceActionId: sourceActionId,
      synchronize: synchronize,
    );
    if (!saved) return false;
    try {
      // The native alarm must fire at the absolute `until` deadline, not
      // `duration` after this call: when a queued native snooze action is
      // drained after the app was backgrounded, `moment` is the original
      // press time, long past by the time this runs, and rescheduling from
      // it would restart the full snooze duration instead of honoring
      // whatever time is actually left before `until`.
      await _reminderGateway?.snoozeOccurrence(
        dose.occurrenceId,
        until.difference(DateTime.now().toUtc()),
      );
    } on Object {
      _message =
          'Snooze was saved, but this device could not reschedule the local alert.';
      _notify();
    }
    return true;
  }

  Future<bool> _queueReminderInteraction(
    MobileScheduledDose dose,
    ReminderInteraction interaction, {
    required DateTime occurredAt,
    DateTime? snoozeUntil,
    String? sourceActionId,
    bool synchronize = true,
  }) async {
    if (!canResolveDoseFor(dose.profileId) || !_valid) return false;
    final EncryptedReminderOutbox? outbox = _reminderOutbox;
    final DeviceIdentityStore? identity = _deviceIdentity;
    if (outbox == null || identity == null) {
      _message = 'Offline reminder actions are unavailable on this device.';
      _notify();
      return false;
    }
    try {
      if (sourceActionId != null &&
          (await outbox.pending()).any(
            (ReminderInteractionEvent item) =>
                item.sourceActionId == sourceActionId,
          )) {
        return true;
      }
      final int pendingCount = _pendingReminderCounts[dose.occurrenceId] ?? 0;
      final ReminderInteractionEvent event = ReminderInteractionEvent(
        eventId: sourceActionId ?? uuidV4(),
        deviceId: await identity.deviceId(),
        deviceSequence: await identity.nextSequence(),
        regimenId: dose.regimenId,
        occurrenceId: dose.occurrenceId,
        scheduledAt: dose.scheduledAt,
        expectedRevision: dose.reminderRevision + pendingCount,
        interaction: interaction,
        snoozeUntil: snoozeUntil,
        occurredAt: occurredAt,
        sourceActionId: sourceActionId,
      );
      await outbox.append(event);
      _rememberPendingReminderEvent(event);
      _message = _authorizationOffline
          ? 'Reminder action saved encrypted and will sync when online.'
          : 'Reminder action saved; syncing…';
      _notify();
      if (synchronize && !_authorizationOffline) await refresh();
      return true;
    } on Object {
      _message = 'DoseHearth could not save this reminder action safely.';
      _notify();
      return false;
    }
  }

  Future<bool> handlePlatformAction(
    String occurrenceId,
    String action, {
    DateTime? occurredAt,
    DateTime? snoozeUntil,
    String? sourceActionId,
    bool synchronize = true,
  }) async {
    MobileScheduledDose? dose;
    for (final MobileScheduledDose item
        in _snapshot?.today ?? const <MobileScheduledDose>[]) {
      if (item.occurrenceId == occurrenceId) {
        dose = item;
        break;
      }
    }
    if (dose == null) {
      _message = 'This reminder is no longer present in the verified schedule.';
      _notify();
      return false;
    }
    if (action == 'taken') {
      return resolveDose(
        dose,
        DoseResolution.taken,
        occurredAt: occurredAt,
        sourceActionId: sourceActionId,
        synchronize: synchronize,
      );
    } else if (action == 'snoozed') {
      return snoozeDose(
        dose,
        occurredAt: occurredAt,
        snoozeUntil: snoozeUntil,
        sourceActionId: sourceActionId,
        synchronize: synchronize,
      );
    } else if (action == 'shown' ||
        action == 'dismissed' ||
        action == 're_alerted') {
      return _queueReminderInteraction(
        dose,
        switch (action) {
          'shown' => ReminderInteraction.shown,
          'dismissed' => ReminderInteraction.dismissed,
          _ => ReminderInteraction.reAlerted,
        },
        occurredAt: occurredAt?.toUtc() ?? DateTime.now().toUtc(),
        sourceActionId: sourceActionId,
        synchronize: synchronize,
      );
    }
    return false;
  }

  bool canAcknowledgeAlertFor(String profileId) =>
      session.role != 'guest' &&
      session.profileScope.allows(profileId, 'acknowledge_attention', 'doses');

  Future<void> acknowledgeAlert(String alertId) async {
    if (_authorizationOffline || !_valid) return;
    final List<MobileCaregiverAlert> alerts =
        _snapshot?.caregiverInbox ?? const <MobileCaregiverAlert>[];
    if (!alerts.any(
      (MobileCaregiverAlert item) =>
          item.id == alertId && canAcknowledgeAlertFor(item.profileId),
    )) {
      return;
    }
    final DoseHearthDataApi api = _apiFactory(session.serverUrl);
    if (api is! DoseHearthWriteApi) return;
    final DoseHearthWriteApi writeApi = api as DoseHearthWriteApi;
    try {
      await _requestForSync<void>(
        writeApi.acknowledgeCaregiverAlert(session.accessToken, alertId),
      );
      await refresh();
    } on AuthApiHttpException catch (error) {
      _message = 'Could not acknowledge caregiver alert: ${error.message}';
      _notify();
    } on AuthApiNetworkException catch (error) {
      _message = 'Could not reach the server: ${error.message}';
      _notify();
    }
  }

  Future<void> requestNotificationAuthorization() async {
    final ReminderGateway? gateway = _reminderGateway;
    if (gateway == null) return;
    _notificationsAuthorized = await gateway.requestNotificationAuthorization();
    _notify();
    if (_notificationsAuthorized == true && _snapshot != null) {
      await _replaceNativeReminderSchedule(_snapshot!);
    }
  }

  Future<void> openReminderPermissionSettings() async {
    try {
      await _reminderGateway?.openPlatformPermissionSettings();
    } on Object {
      _message = 'This device could not open its reminder permission settings.';
      _notify();
    }
  }

  _LocalReminderProjection _projectLocalReminder(MobileScheduledDose item) {
    final bool terminal = item.reminderStatus == 'acknowledged' ||
        item.reminderStatus == 'resolved';
    DateTime? nextAlertAt = terminal
        ? null
        : item.reminderRevision == 0
            ? item.scheduledAt
            : item.reminderNextAlertAt;
    int reAlertCount = item.reminderReAlertCount;
    bool hasBeenShown = item.reminderRevision > 0;
    if (terminal) {
      return _LocalReminderProjection(
        nextAlertAt: null,
        reAlertCount: reAlertCount,
        hasBeenShown: hasBeenShown,
      );
    }

    final Duration interval = Duration(
      minutes: item.reminderPolicy.reAlertIntervalMinutes,
    );
    for (final ReminderInteractionEvent event
        in _pendingReminderEventsByOccurrence[item.occurrenceId] ??
            const <ReminderInteractionEvent>[]) {
      hasBeenShown = true;
      switch (event.interaction) {
        case ReminderInteraction.snoozed:
          nextAlertAt = event.snoozeUntil;
          break;
        case ReminderInteraction.reAlerted:
          reAlertCount += 1;
          nextAlertAt = reAlertCount < item.reminderPolicy.maxReAlerts
              ? event.occurredAt.add(interval)
              : null;
          break;
        case ReminderInteraction.shown:
        case ReminderInteraction.dismissed:
          nextAlertAt = reAlertCount < item.reminderPolicy.maxReAlerts
              ? event.occurredAt.add(interval)
              : null;
          break;
      }
    }
    return _LocalReminderProjection(
      nextAlertAt: nextAlertAt,
      reAlertCount: reAlertCount,
      hasBeenShown: hasBeenShown,
    );
  }

  Future<void> _replaceNativeReminderSchedule(MobileSnapshot snapshot) async {
    final ReminderGateway? gateway = _reminderGateway;
    if (gateway == null) return;
    try {
      _notificationsAuthorized = await gateway.notificationAuthorizationGranted;
      _exactSchedulingAvailable = await gateway.exactSchedulingAvailable;
      if (_notificationsAuthorized != true) {
        await gateway.replaceSchedule(const <ReminderOccurrence>[]);
        return;
      }
      final DateTime earliest = DateTime.now().toUtc().subtract(
            const Duration(hours: 12),
          );
      final List<ReminderOccurrence> pending = <ReminderOccurrence>[];
      for (final MobileScheduledDose item in snapshot.today) {
        // Do not install native actions for a profile whose current grant is
        // read-only; the server would reject the retained platform action.
        if (!canResolveDoseFor(item.profileId) ||
            !item.pending ||
            !item.reminderPolicy.enabled ||
            _queuedOccurrenceIds.contains(item.occurrenceId)) {
          continue;
        }
        final _LocalReminderProjection projection =
            _projectLocalReminder(item);
        final DateTime? nextAlertAt = projection.nextAlertAt;
        // Judge retention by the projected next alert, not the nominal
        // scheduledAt: an active snooze or re-alert can push the next
        // alert well past a dose that was originally scheduled more than
        // 12 hours ago, and dropping it here would silently cancel a
        // still-due native reminder.
        if (nextAlertAt == null || !nextAlertAt.isAfter(earliest)) continue;
        pending.add(
          ReminderOccurrence(
            occurrenceId: item.occurrenceId,
            scheduledAt: nextAlertAt,
            title: '${item.profileName} · ${item.medicationWording}',
            // Native hosts currently expose only the one-tap "Taken"
            // action. Keep it off the notification when this regimen does
            // not allow that outcome; otherwise the operating system would
            // offer a write that the controller and server must reject.
            allowedDoseActions:
                allowedDoseActionsFor(item.regimenId).contains(
                  DoseResolution.taken,
                )
                ? const <DoseResolution>{DoseResolution.taken}
                : const <DoseResolution>{},
            snoozeAllowed: true,
            gracePeriod: Duration(
              minutes: item.reminderPolicy.dueGraceMinutes,
            ),
            reAlertInterval: Duration(
              minutes: item.reminderPolicy.reAlertIntervalMinutes,
            ),
            maxReAlerts: item.reminderPolicy.maxReAlerts,
            reAlertCount: projection.reAlertCount,
            hasBeenShown: projection.hasBeenShown,
          ),
        );
      }
      pending.sort(
        (ReminderOccurrence left, ReminderOccurrence right) =>
            left.scheduledAt.compareTo(right.scheduledAt),
      );
      await gateway.replaceSchedule(
        List<ReminderOccurrence>.unmodifiable(pending),
      );
    } on Object {
      _message =
          'Server data synced, but native reminders could not be updated on this device.';
    }
  }
}
