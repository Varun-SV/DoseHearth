import 'dart:async';

import 'package:flutter/foundation.dart';

import '../auth/auth_api.dart';
import '../auth/auth_models.dart';
import 'mobile_api.dart';
import 'mobile_cache.dart';
import 'mobile_models.dart';

const String _travelLocalTodayUnavailable =
    'Today is unavailable because an active travel-local regimen requires a verified travel timezone. '
    'DoseHearth will not infer that timezone from the device clock.';

class _SyncCandidate {
  const _SyncCandidate({
    required this.profiles,
    required this.medications,
    required this.regimens,
    required this.today,
    required this.doseHistory,
    required this.stockLots,
    this.todayUnavailableReason,
  });

  final List<MobileProfile> profiles;
  final List<MobileMedication> medications;
  final List<MobileRegimen> regimens;
  final List<MobileScheduledDose> today;
  final List<MobileDoseRecord> doseHistory;
  final List<MobileStockLot> stockLots;
  final String? todayUnavailableReason;
}

class MobileDataController extends ChangeNotifier {
  MobileDataController({
    required this.session,
    required this.authorizationGeneration,
    required MobileSnapshotCache cache,
    required DoseHearthDataApiFactory apiFactory,
    required bool authorizationOffline,
    required bool Function(int generation) authorizationIsCurrent,
    this.onAuthorizationRejected,
    Duration requestTimeout = const Duration(seconds: 15),
  })  : _cache = cache,
        _apiFactory = apiFactory,
        _authorizationOffline = authorizationOffline,
        _authorizationIsCurrent = authorizationIsCurrent,
        _requestTimeout = requestTimeout;

  final AuthSession session;
  final int authorizationGeneration;
  final MobileSnapshotCache _cache;
  final DoseHearthDataApiFactory _apiFactory;
  final bool Function(int generation) _authorizationIsCurrent;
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

  bool get loading => _loading;
  bool get syncing => _syncing;
  bool get usingCachedData => _usingCachedData;
  bool get snapshotPersisted => _snapshotPersisted;
  String? get message => _message;
  MobileSnapshot? get snapshot => _snapshot;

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
    super.dispose();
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

  Future<void> initialize() async {
    final MobileSnapshot? cached = await _cache.load(session);
    if (!_valid) return;
    if (cached != null) {
      _snapshot = cached;
      _usingCachedData = true;
      _snapshotPersisted = true;
      _notify();
    }
    if (_authorizationOffline) {
      _loading = false;
      _message = cached == null
          ? 'No previously synced medication data is available offline.'
          : null;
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

  bool _needsVerifiedTravelTimezone(List<MobileRegimen> regimens) {
    final Set<String>? allowed = session.profileScope.householdWide
        ? null
        : session.profileScope.profileIdSet;
    return regimens.any(
      (MobileRegimen item) =>
          item.status == 'active' &&
          item.scheduleRule['kind']?.toString() == 'fixed' &&
          item.timezoneBehavior == 'travel_local' &&
          (allowed == null || allowed.contains(item.profileId)),
    );
  }

  Future<_SyncCandidate> _readCandidate(
    DoseHearthDataApi api,
    String token,
  ) async {
    // Regimens are read before Today so travel-local rules can fail closed
    // without making every other authorized collection unavailable. The repo's
    // scheduling contract requires an explicitly verified travel zone; the
    // mobile client must not guess one from a transient device clock setting.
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
    final bool travelContextRequired = _needsVerifiedTravelTimezone(regimens);
    final List<MobileScheduledDose> today = travelContextRequired
        ? const <MobileScheduledDose>[]
        : await _requestForSync<List<MobileScheduledDose>>(api.today(token));

    return _SyncCandidate(
      profiles: base[0] as List<MobileProfile>,
      medications: base[1] as List<MobileMedication>,
      regimens: regimens,
      today: today,
      doseHistory: base[3] as List<MobileDoseRecord>,
      stockLots: base[4] as List<MobileStockLot>,
      todayUnavailableReason:
          travelContextRequired ? _travelLocalTodayUnavailable : null,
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

      List<MobileProfile> profiles = core.profiles;
      List<MobileMedication> medications = core.medications;
      List<MobileRegimen> regimens = core.regimens;
      List<MobileScheduledDose> today = core.today;
      List<MobileDoseRecord> history = core.doseHistory;
      List<MobileStockLot> lots = core.stockLots;

      if (!session.profileScope.householdWide) {
        final Set<String> allowed = session.profileScope.profileIdSet;
        profiles = profiles
            .where((MobileProfile item) => allowed.contains(item.id))
            .toList();
        regimens = regimens
            .where((MobileRegimen item) => allowed.contains(item.profileId))
            .toList();
        today = today
            .where((MobileScheduledDose item) => allowed.contains(item.profileId))
            .toList();
        history = history
            .where((MobileDoseRecord item) => allowed.contains(item.profileId))
            .toList();
        final Set<String> medicationIds = <String>{
          ...regimens.map((MobileRegimen item) => item.medicationId),
          ...today.map((MobileScheduledDose item) => item.medicationId),
        };
        medications = medications
            .where((MobileMedication item) => medicationIds.contains(item.id))
            .toList();
        lots = lots
            .where((MobileStockLot item) => medicationIds.contains(item.medicationId))
            .toList();
      }

      final MobileSnapshot next = MobileSnapshot(
        householdId: session.householdId,
        syncedAt: DateTime.now().toUtc(),
        profiles: List<MobileProfile>.unmodifiable(profiles),
        medications: List<MobileMedication>.unmodifiable(medications),
        regimens: List<MobileRegimen>.unmodifiable(regimens),
        today: List<MobileScheduledDose>.unmodifiable(today),
        doseHistory: List<MobileDoseRecord>.unmodifiable(history),
        stockLots: List<MobileStockLot>.unmodifiable(lots),
        todayUnavailableReason: core.todayUnavailableReason,
      );
      if (!_valid) return;

      // Valid live data is authoritative for the in-memory view. Encrypted
      // cache persistence is secondary and must never gate what the user sees.
      _snapshot = next;
      _usingCachedData = false;
      _snapshotPersisted = false;
      _notify();

      try {
        await _cache.save(session, next, stillValid: () => _valid);
        if (!_valid) return;
        _snapshotPersisted = true;
      } on Object {
        if (!_valid) return;
        _message =
            'Live server data is shown, but the encrypted offline cache could not be updated.';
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
}
