import 'dart:async';

import 'package:flutter/foundation.dart';

import '../auth/auth_api.dart';
import '../auth/auth_models.dart';
import 'mobile_api.dart';
import 'mobile_cache.dart';
import 'mobile_models.dart';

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
  bool _handlingAuthorizationRejection = false;
  String? _message;
  MobileSnapshot? _snapshot;

  bool get loading => _loading;
  bool get syncing => _syncing;
  bool get usingCachedData => _usingCachedData;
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

  Future<void> refresh() async {
    if (!_valid || _syncing || _authorizationOffline) return;
    _syncing = true;
    _message = null;
    _notify();

    try {
      final DoseHearthDataApi api = _apiFactory(session.serverUrl);
      final String token = session.accessToken;
      const int maxSnapshotAttempts = 3;
      List<Object>? core;

      for (int attempt = 0; attempt < maxSnapshotAttempts; attempt++) {
        final int revisionBefore = await _requestForSync<int>(api.dataRevision(token));
        final List<Object> candidate = await Future.wait<Object>(
          <Future<Object>>[
            _requestForSync<List<MobileProfile>>(api.profiles(token)),
            _requestForSync<List<MobileMedication>>(api.medications(token)),
            _requestForSync<List<MobileRegimen>>(api.regimens(token)),
            _requestForSync<List<MobileScheduledDose>>(api.today(token)),
            _requestForSync<List<MobileDoseRecord>>(api.doseHistory(token)),
            _requestForSync<List<MobileStockLot>>(api.stockLots(token)),
          ],
          eagerError: true,
        );
        final int revisionAfter = await _requestForSync<int>(api.dataRevision(token));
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

      List<MobileProfile> profiles = core[0] as List<MobileProfile>;
      List<MobileMedication> medications = core[1] as List<MobileMedication>;
      List<MobileRegimen> regimens = core[2] as List<MobileRegimen>;
      List<MobileScheduledDose> today = core[3] as List<MobileScheduledDose>;
      List<MobileDoseRecord> history = core[4] as List<MobileDoseRecord>;
      List<MobileStockLot> lots = core[5] as List<MobileStockLot>;

      if (!session.profileScope.householdWide) {
        final Set<String> allowed = session.profileScope.profileIdSet;
        profiles = profiles.where((MobileProfile item) => allowed.contains(item.id)).toList();
        regimens = regimens.where((MobileRegimen item) => allowed.contains(item.profileId)).toList();
        today = today.where((MobileScheduledDose item) => allowed.contains(item.profileId)).toList();
        history = history.where((MobileDoseRecord item) => allowed.contains(item.profileId)).toList();
        final Set<String> medicationIds = <String>{
          ...regimens.map((MobileRegimen item) => item.medicationId),
          ...today.map((MobileScheduledDose item) => item.medicationId),
        };
        medications = medications.where((MobileMedication item) => medicationIds.contains(item.id)).toList();
        lots = lots.where((MobileStockLot item) => medicationIds.contains(item.medicationId)).toList();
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
      );
      if (!_valid) return;

      // Valid live data is authoritative for the in-memory view. Encrypted
      // cache persistence is secondary and must never gate what the user sees.
      _snapshot = next;
      _usingCachedData = false;
      _notify();

      try {
        await _cache.save(session, next, stillValid: () => _valid);
      } on Object {
        if (!_valid) return;
        _message =
            'Live server data is shown, but the encrypted offline cache could not be updated.';
      }
    } on AuthApiNetworkException catch (error) {
      if (!_valid) return;
      _usingCachedData = _snapshot != null;
      _message = _snapshot == null
          ? 'Could not reach the DoseHearth server. ${error.message}'
          : 'Offline · showing the last successful encrypted sync.';
    } on AuthApiHttpException catch (error) {
      if (!_valid) return;
      if (error.statusCode == 401 || error.statusCode == 403) {
        // Every request observes authorization failures before reaching this
        // aggregate catch, so there is nothing left to do here.
        return;
      }
      _usingCachedData = _snapshot != null;
      _message = 'Server data sync failed: ${error.message}';
    } on Object {
      if (!_valid) return;
      _usingCachedData = _snapshot != null;
      _message = 'DoseHearth could not decode the server data safely.';
    } finally {
      _loading = false;
      _syncing = false;
      _notify();
    }
  }
}
