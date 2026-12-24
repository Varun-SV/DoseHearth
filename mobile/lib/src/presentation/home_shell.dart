import 'dart:async';

import 'package:flutter/material.dart';

import '../auth/auth_models.dart';
import '../data/mobile_api.dart';
import '../data/mobile_cache.dart';
import '../data/mobile_data_controller.dart';
import '../data/mobile_models.dart';
import '../data/models/model_parsing.dart';
import '../domain/dose_event.dart';
import '../domain/reminder_interaction.dart';
import '../platform/secure_local_store.dart';
import '../reminders/android_reminder_gateway.dart';
import '../reminders/push_token_gateway.dart';
import '../reminders/reminder_gateway.dart';
import '../sync/device_identity.dart';
import '../sync/encrypted_offline_outbox.dart';
import '../sync/encrypted_reminder_outbox.dart';
import 'document_capture_dialog.dart';
import 'ui.dart';

class ServerDrivenHome extends StatefulWidget {
  const ServerDrivenHome({
    super.key,
    required this.session,
    required this.authorizationGeneration,
    required this.authorizationIsCurrent,
    required this.secureStore,
    required this.dataApiFactory,
    required this.authorizationOffline,
    this.refreshRequest = 0,
    this.autoRefreshInterval = const Duration(minutes: 1),
    required this.onAuthorizationRejected,
  });

  final AuthSession session;
  final int authorizationGeneration;
  final bool Function(int generation) authorizationIsCurrent;
  final SecureKeyValueStore secureStore;
  final DoseHearthDataApiFactory dataApiFactory;
  final bool authorizationOffline;
  final int refreshRequest;
  final Duration autoRefreshInterval;
  final Future<void> Function() onAuthorizationRejected;

  @override
  State<ServerDrivenHome> createState() => _ServerDrivenHomeState();
}

class _ServerDrivenHomeState extends State<ServerDrivenHome> {
  late final MobileDataController _controller;
  late final ReminderGateway _reminderGateway;
  late final AndroidReminderActionGateway _actionGateway;
  StreamSubscription<ReminderPlatformAction>? _actionSubscription;
  Timer? _refreshTimer;
  final Set<String> _processingNativeActionIds = <String>{};
  bool _nativeDrainInProgress = false;

  @override
  void initState() {
    super.initState();
    _reminderGateway = AndroidReminderGateway();
    _actionGateway = AndroidReminderActionGateway();
    _controller = MobileDataController(
      session: widget.session,
      authorizationGeneration: widget.authorizationGeneration,
      authorizationIsCurrent: widget.authorizationIsCurrent,
      cache: MobileSnapshotCache(widget.secureStore),
      apiFactory: widget.dataApiFactory,
      authorizationOffline: widget.authorizationOffline,
      doseOutbox: EncryptedOfflineOutbox(widget.secureStore),
      reminderOutbox: EncryptedReminderOutbox(widget.secureStore),
      deviceIdentity: DeviceIdentityStore(widget.secureStore),
      reminderGateway: _reminderGateway,
      pushTokenGateway: FirebasePushTokenGateway(),
      onAuthorizationRejected: widget.onAuthorizationRejected,
    );
    _actionSubscription = _actionGateway.actions.listen(
      (ReminderPlatformAction action) => unawaited(
        _handleNativeAction(action).then<void>((bool _) {}),
      ),
    );
    unawaited(_initialize());
    _scheduleAutomaticRefresh();
  }

  Future<void> _initialize() async {
    await _controller.initialize(onCacheReady: _drainNativeActions);
    await _drainNativeActions(refreshAfter: true);
  }

  Future<void> _drainNativeActions({bool refreshAfter = false}) async {
    if (_nativeDrainInProgress) return;
    _nativeDrainInProgress = true;
    bool queuedAny = false;
    try {
      for (final ReminderPlatformAction pending
          in await _actionGateway.takePendingActions()) {
        queuedAny =
            await _handleNativeAction(pending, synchronize: false) || queuedAny;
      }
    } on Object {
      // Native actions remain encrypted and durable. Retry on the next sync.
      return;
    } finally {
      _nativeDrainInProgress = false;
    }
    if (queuedAny && refreshAfter && !widget.authorizationOffline) {
      await _controller.refresh();
    }
  }

  Future<void> _synchronizeDeviceAndServer() async {
    await _drainNativeActions();
    if (!widget.authorizationOffline) await _controller.refresh();
  }

  Future<bool> _handleNativeAction(
    ReminderPlatformAction action, {
    bool synchronize = true,
  }) async {
    if (!_processingNativeActionIds.add(action.actionId)) return false;
    try {
      // The native record is acknowledged only after its equivalent command is
      // durable in the encrypted Dart outbox. Network replay happens after
      // that acknowledgement, closing the crash window that could otherwise
      // submit one notification action twice.
      final bool handled = await _controller.handlePlatformAction(
        action.occurrenceId,
        action.action,
        occurredAt: action.occurredAt,
        snoozeUntil: action.snoozeUntil,
        sourceActionId: action.actionId,
        synchronize: false,
      );
      if (!handled) return false;
      try {
        await _actionGateway.acknowledgeAction(action.actionId);
      } on Object {
        // The outbox event uses the native action UUID as its server event ID.
        // A later native retry is therefore idempotent even if deletion fails.
      }
      if (synchronize && !widget.authorizationOffline) {
        await _controller.refresh();
      }
      return true;
    } finally {
      _processingNativeActionIds.remove(action.actionId);
    }
  }

  Future<void> _confirmDoseCorrection(
    MobileDoseSyncConflict conflict,
    MobileScheduledDose? dose,
  ) async {
    if (dose == null || !mounted) return;
    final bool accepted = await showDialog<bool>(
          context: context,
          builder: (BuildContext context) => AlertDialog(
            title: const Text('Apply local action as a correction?'),
            content: Text(
              'The server already has a newer result for '
              '${dose.profileName} · ${dose.medicationWording}. '
              'DoseHearth will preserve that history and append '
              '“${conflict.event.resolution.name}” as a new correction.',
            ),
            actions: <Widget>[
              TextButton(
                onPressed: () => Navigator.of(context).pop(false),
                child: const Text('Cancel'),
              ),
              FilledButton(
                onPressed: () => Navigator.of(context).pop(true),
                child: const Text('Apply correction'),
              ),
            ],
          ),
        ) ??
        false;
    if (accepted) {
      await _controller.applyDoseConflictAsCorrection(conflict.event.eventId);
    }
  }

  bool _canUploadDocumentsFor(String profileId) =>
      widget.session.profileScope.householdWide ||
      widget.session.profileScope.allows(
        profileId,
        'upload_documents',
        'documents',
      );

  Future<void> _showDocumentCapture(List<MobileProfile> profiles) async {
    if (widget.authorizationOffline) return;
    final DoseHearthDataApi candidate =
        widget.dataApiFactory(widget.session.serverUrl);
    if (candidate is! DoseHearthDocumentApi) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('This server client cannot upload documents.')),
        );
      }
      return;
    }
    // `is` promotion doesn't carry across sibling interfaces implemented by
    // the same class, so an explicit cast is needed here.
    final DoseHearthDocumentApi documentApi = candidate as DoseHearthDocumentApi;
    final String? result = await showDialog<String>(
      context: context,
      barrierDismissible: false,
      builder: (BuildContext context) => MobileDocumentCaptureDialog(
        api: documentApi,
        canManage: widget.session.role == 'manager',
        proposalProfileIds: <String>{
          for (final MobileProfile profile in profiles)
            if (widget.session.profileScope.householdWide ||
                widget.session.profileScope.allows(
                  profile.id,
                  'view_documents',
                  'documents',
                ))
              profile.id,
        },
        accessToken: widget.session.accessToken,
        profiles: profiles,
      ),
    );
    if (mounted && result != null) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(result)));
    }
  }

  Future<void> _recordPrnDose(MobileRegimen regimen) async {
    if (!regimen.canRecordPrnAt(DateTime.now().toUtc())) return;
    final List<Map<String, Object?>> rules = regimen.prnRules;
    if (rules.isEmpty) return;
    Map<String, Object?>? selected = rules.length == 1 ? rules.first : null;
    if (selected == null) {
      if (!mounted) return;
      selected = await showDialog<Map<String, Object?>>(
        context: context,
        builder: (BuildContext context) => SimpleDialog(
          title: const Text('Which as-needed dose?'),
          children: <Widget>[
            for (final Map<String, Object?> rule in rules)
              SimpleDialogOption(
                onPressed: () => Navigator.of(context).pop(rule),
                child: Text(regimen.prnRuleLabel(rule)),
              ),
          ],
        ),
      );
      if (selected == null) return;
    }
    // The selection dialog can remain open across a regimen's end time or
    // another refresh. Recheck immediately before writing the local action.
    if (!regimen.canRecordPrnAt(DateTime.now().toUtc())) return;
    await _controller.recordPrnDose(regimen, rule: selected);
  }

  void _scheduleAutomaticRefresh() {
    _refreshTimer?.cancel();
    _refreshTimer = Timer.periodic(widget.autoRefreshInterval, (Timer timer) {
      unawaited(_synchronizeDeviceAndServer());
    });
  }

  @override
  void didUpdateWidget(covariant ServerDrivenHome oldWidget) {
    super.didUpdateWidget(oldWidget);
    final bool offlineChanged = oldWidget.authorizationOffline != widget.authorizationOffline;
    if (offlineChanged) {
      unawaited(_controller.updateAuthorizationOffline(widget.authorizationOffline));
    }
    if (!widget.authorizationOffline &&
        !offlineChanged &&
        oldWidget.refreshRequest != widget.refreshRequest) {
      unawaited(_synchronizeDeviceAndServer());
    }
    if (oldWidget.autoRefreshInterval != widget.autoRefreshInterval) {
      _scheduleAutomaticRefresh();
    }
  }

  @override
  void dispose() {
    _refreshTimer?.cancel();
    unawaited(_actionSubscription?.cancel());
    unawaited(_actionGateway.dispose());
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: _controller,
        builder: (BuildContext context, Widget? child) {
          final MobileSnapshot? data = _controller.snapshot;
          final bool initialLoading = _controller.loading && data == null;
          final int totalRecords = data == null
              ? 0
              : data.profiles.length +
                  data.medications.length +
                  data.regimens.length +
                  data.today.length +
                  data.doseHistory.length +
                  data.stockLots.length +
                  data.caregiverInbox.length;
          final bool showingCached = _controller.usingCachedData;
          final bool offline = widget.authorizationOffline;
          final bool persisted = _controller.snapshotPersisted;
          final bool encryptedOffline =
              data != null && (showingCached || (offline && persisted));
          final bool inMemoryOnlyOffline = data != null && offline && !persisted;
          final DateTime todayStart = DateTime.now().toUtc().subtract(
                const Duration(hours: 12),
              );
          final DateTime todayLimit = DateTime.now().toUtc().add(
                const Duration(hours: 24),
              );
          final List<MobileScheduledDose> visibleToday = (data?.today ??
                  const <MobileScheduledDose>[])
              .where(
                (MobileScheduledDose item) =>
                    (!item.scheduledAt.isBefore(todayStart) &&
                        !item.scheduledAt.isAfter(todayLimit)) ||
                    item.needsAttention,
              )
              .toList(growable: false);
          final Map<String, MobileProfile> profilesById = <String, MobileProfile>{
            for (final MobileProfile profile in data?.profiles ?? const <MobileProfile>[])
              profile.id: profile,
          };
          final Map<String, MobileMedication> medicationsById = <String, MobileMedication>{
            for (final MobileMedication medication in data?.medications ?? const <MobileMedication>[])
              medication.id: medication,
          };
          final Map<String, MobileRegimen> regimensById = <String, MobileRegimen>{
            for (final MobileRegimen regimen in data?.regimens ?? const <MobileRegimen>[])
              regimen.id: regimen,
          };
          final Map<String, MobileScheduledDose> dosesByOccurrence =
              <String, MobileScheduledDose>{
            for (final MobileScheduledDose dose
                in data?.today ?? const <MobileScheduledDose>[])
              dose.occurrenceId: dose,
          };
          final List<MobileProfile> documentProfiles =
              (data?.profiles ?? const <MobileProfile>[])
                  .where(
                    (MobileProfile profile) =>
                        _canUploadDocumentsFor(profile.id),
                  )
                  .toList(growable: false);

          return Scaffold(
            appBar: AppBar(
              title: const DoseHearthLogo(compact: true),
              actions: <Widget>[
                IconButton(
                  key: const Key('refresh-server-data'),
                  tooltip: 'Refresh server data',
                  onPressed: widget.authorizationOffline || _controller.syncing
                      ? null
                      : _synchronizeDeviceAndServer,
                  icon: const Icon(Icons.sync_rounded),
                ),
              ],
            ),
            body: initialLoading
                ? const Center(
                    child: Column(
                      key: Key('server-data-loading'),
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        CircularProgressIndicator(),
                        SizedBox(height: 14),
                        Text('Loading authorized server data…'),
                      ],
                    ),
                  )
                : ListView(
                    padding: const EdgeInsets.fromLTRB(20, 20, 20, 96),
                    children: <Widget>[
                      SoftCard(
                        child: Column(
                          children: <Widget>[
                            const Icon(
                              Icons.cloud_done_outlined,
                              size: 38,
                              color: AppPalette.violet,
                            ),
                            const SizedBox(height: 10),
                            Text(
                              '$totalRecords authorized server records',
                              key: const Key('server-record-count'),
                              style: const TextStyle(
                                fontSize: 20,
                                fontWeight: FontWeight.w900,
                              ),
                            ),
                            const SizedBox(height: 6),
                            Text(
                              data == null
                                  ? 'No previous server snapshot is available for this verified scope.'
                                  : showingCached
                                      ? 'Showing the last successful encrypted snapshot.'
                                      : offline && persisted
                                          ? 'Offline · showing the last server data loaded in this session; this generation is stored encrypted.'
                                          : offline
                                              ? 'Offline · showing live data from this session; this generation was not saved to the encrypted cache.'
                                              : 'The signed-in view is populated from the household server.',
                              textAlign: TextAlign.center,
                              style: const TextStyle(color: AppPalette.muted),
                            ),
                            if (_controller.message != null) ...<Widget>[
                              const SizedBox(height: 8),
                              Text(_controller.message!, textAlign: TextAlign.center),
                            ],
                          ],
                        ),
                      ),
                      const SizedBox(height: 20),
                      if (_controller.notificationsAuthorized == false) ...<Widget>[
                        SoftCard(
                          child: Row(
                            children: <Widget>[
                              const Expanded(
                                child: Text(
                                  'Notifications are off. Offline reminder times are synced, but this device cannot show them yet.',
                                ),
                              ),
                              TextButton(
                                key: const Key('enable-notifications'),
                                onPressed: _controller.requestNotificationAuthorization,
                                child: const Text('Enable'),
                              ),
                              TextButton(
                                key: const Key('open-notification-settings'),
                                onPressed: _controller.openReminderPermissionSettings,
                                child: const Text('Settings'),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: 20),
                      ],
                      if (_controller.exactSchedulingAvailable == false) ...<Widget>[
                        SoftCard(
                          child: Row(
                            children: <Widget>[
                              const Expanded(
                                child: Text(
                                  'Exact alarm access is off. Android will keep the reminder, but battery controls may delay it.',
                                ),
                              ),
                              TextButton(
                                key: const Key('open-reminder-settings'),
                                onPressed: _controller.openReminderPermissionSettings,
                                child: const Text('Settings'),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: 20),
                      ],
                      if (_controller.doseConflicts.isNotEmpty ||
                          _controller.reminderConflicts.isNotEmpty) ...<Widget>[
                        _RecordSection(
                          title: 'Sync conflicts',
                          emptyMessage: 'No offline actions need review.',
                          children: <Widget>[
                            for (final MobileDoseSyncConflict conflict
                                in _controller.doseConflicts)
                              _DoseSyncConflictTile(
                                conflict: conflict,
                                dose: dosesByOccurrence[
                                    conflict.event.occurrenceId],
                                correctionAvailable: !offline,
                                onKeepServer: () =>
                                    _controller.keepServerDoseResult(
                                  conflict.event.eventId,
                                ),
                                onApplyCorrection: () =>
                                    _confirmDoseCorrection(
                                  conflict,
                                  dosesByOccurrence[
                                      conflict.event.occurrenceId],
                                ),
                              ),
                            for (final MobileReminderSyncConflict conflict
                                in _controller.reminderConflicts)
                              _ReminderSyncConflictTile(
                                conflict: conflict,
                                onKeepServer: () =>
                                    _controller.discardReminderConflict(
                                  conflict.event.eventId,
                                ),
                              ),
                          ],
                        ),
                        const SizedBox(height: 20),
                      ],
                      _RecordSection(
                        title: 'Authorized profiles',
                        emptyMessage:
                            'No authorized profiles were returned for this signed-in scope.',
                        children: <Widget>[
                          for (final MobileProfile profile
                              in data?.profiles ?? const <MobileProfile>[])
                            _AuthorizedProfileTile(profile: profile),
                        ],
                      ),
                      if (documentProfiles.isNotEmpty) ...<Widget>[
                        const SizedBox(height: 20),
                        SoftCard(
                          child: Row(
                            children: <Widget>[
                              const Icon(
                                Icons.document_scanner_outlined,
                                color: AppPalette.violet,
                              ),
                              const SizedBox(width: 12),
                              const Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: <Widget>[
                                    Text(
                                      'Capture a document',
                                      style: TextStyle(fontWeight: FontWeight.w900),
                                    ),
                                    SizedBox(height: 3),
                                    Text(
                                      'Run OCR on this device, review the text, then upload an encrypted original.',
                                      style: TextStyle(color: AppPalette.muted),
                                    ),
                                  ],
                                ),
                              ),
                              FilledButton.tonal(
                                key: const Key('open-document-capture'),
                                onPressed: offline
                                    ? null
                                    : () => _showDocumentCapture(documentProfiles),
                                child: const Text('Capture'),
                              ),
                            ],
                          ),
                        ),
                      ],
                      if (data?.todayUnavailableReason != null) ...<Widget>[
                        const SizedBox(height: 20),
                        SoftCard(
                          child: Row(
                            children: <Widget>[
                              const Icon(
                                Icons.travel_explore_outlined,
                                color: AppPalette.orange,
                              ),
                              const SizedBox(width: 12),
                              Expanded(
                                child: Text(
                                  data!.todayUnavailableReason!,
                                  style: const TextStyle(color: AppPalette.muted),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                      const SizedBox(height: 20),
                      _RecordSection(
                        title: 'Today',
                        emptyMessage: 'No scheduled doses were returned for today.',
                        children: <Widget>[
                          for (final MobileScheduledDose dose in visibleToday)
                            _ScheduledDoseTile(
                              dose: dose,
                              canWrite: _controller.canResolveDoseFor(dose.profileId),


                              allowedActions: _controller.allowedDoseActionsFor(dose.regimenId),
                              queued: _controller.queuedOccurrenceIds
                                  .contains(dose.occurrenceId),
                              onResolve: (DoseResolution resolution) async {
                                await _controller.resolveDose(dose, resolution);
                              },
                              onSnooze: () async {
                                await _controller.snoozeDose(dose);
                              },
                            ),
                        ],
                      ),
                      if ((data?.caregiverInbox.isNotEmpty ?? false)) ...<Widget>[
                        const SizedBox(height: 20),
                        _RecordSection(
                          title: 'Caregiver Attention',
                          emptyMessage: 'No caregiver alerts need attention.',
                          children: <Widget>[
                            for (final MobileCaregiverAlert alert
                                in data!.caregiverInbox)
                              _CaregiverAlertTile(
                                alert: alert,
                                onAcknowledge: offline ||
                                        alert.status != 'open' ||
                                        !_controller.canAcknowledgeAlertFor(
                                          alert.profileId,
                                        )
                                    ? null
                                    : () => _controller.acknowledgeAlert(alert.id),
                              ),
                          ],
                        ),
                      ],
                      const SizedBox(height: 20),
                      _RecordSection(
                        title: 'Medications',
                        emptyMessage:
                            'No medications were returned for this authorized scope.',
                        children: <Widget>[
                          for (final MobileMedication medication
                              in data?.medications ?? const <MobileMedication>[])
                            _MedicationTile(medication: medication),
                        ],
                      ),
                      const SizedBox(height: 20),
                      _RecordSection(
                        title: 'Regimens',
                        emptyMessage: 'No regimens were returned for this authorized scope.',
                        children: <Widget>[
                          for (final MobileRegimen regimen
                              in data?.regimens ?? const <MobileRegimen>[])
                            _RegimenTile(
                              regimen: regimen,
                              profile: profilesById[regimen.profileId],
                              onRecordPrn: _controller.canResolveDoseFor(regimen.profileId) &&
                                      regimen.canRecordPrnAt(
                                        DateTime.now().toUtc(),
                                      ) &&
                                      regimen.allowsDoseAction('taken') &&
                                      regimen.prnRules.isNotEmpty
                                  ? () => _recordPrnDose(regimen)
                                  : null,
                            ),
                        ],
                      ),
                      const SizedBox(height: 20),
                      _RecordSection(
                        title: 'Dose history',
                        emptyMessage:
                            'No dose history was returned for this authorized scope.',
                        children: <Widget>[
                          for (final MobileDoseRecord record
                              in data?.doseHistory ?? const <MobileDoseRecord>[])
                            _DoseHistoryTile(
                              record: record,
                              profile: profilesById[record.profileId],
                              regimen: regimensById[record.regimenId],
                            ),
                        ],
                      ),
                      const SizedBox(height: 20),
                      _RecordSection(
                        title: 'Inventory',
                        emptyMessage:
                            'No stock lots were returned for this authorized scope.',
                        children: <Widget>[
                          for (final MobileStockLot lot
                              in data?.stockLots ?? const <MobileStockLot>[])
                            _StockLotTile(
                              lot: lot,
                              medication: medicationsById[lot.medicationId],
                            ),
                        ],
                      ),
                    ],
                  ),
            bottomNavigationBar: Container(
              key: const Key('data-provenance'),
              padding: const EdgeInsets.all(8),
              color: initialLoading
                  ? AppPalette.violetSoft
                  : encryptedOffline || inMemoryOnlyOffline
                      ? AppPalette.orangeSoft
                      : AppPalette.greenSoft,
              child: Text(
                initialLoading
                    ? 'Loading verified server data'
                    : data == null
                        ? 'No synthetic fallback'
                        : showingCached
                            ? 'Encrypted offline cache'
                            : offline && persisted
                                ? 'Offline · encrypted last server sync'
                                : offline
                                    ? 'Offline · in-memory live data (not cached)'
                                    : 'Live server-backed data',
                textAlign: TextAlign.center,
              ),
            ),
          );
        },
      );
}

class _RecordSection extends StatelessWidget {
  const _RecordSection({
    required this.title,
    required this.emptyMessage,
    required this.children,
  });

  final String title;
  final String emptyMessage;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          SectionHeader(title: title),
          const SizedBox(height: 8),
          if (children.isEmpty)
            SoftCard(
              child: Text(
                emptyMessage,
                style: const TextStyle(color: AppPalette.muted),
              ),
            )
          else
            SoftCard(
              padding: EdgeInsets.zero,
              child: Column(
                children: <Widget>[
                  for (int index = 0; index < children.length; index++) ...<Widget>[
                    children[index],
                    if (index != children.length - 1)
                      const Divider(height: 1, indent: 60, color: AppPalette.border),
                  ],
                ],
              ),
            ),
        ],
      );
}

class _DoseSyncConflictTile extends StatelessWidget {
  const _DoseSyncConflictTile({
    required this.conflict,
    required this.dose,
    required this.correctionAvailable,
    required this.onKeepServer,
    required this.onApplyCorrection,
  });

  final MobileDoseSyncConflict conflict;
  final MobileScheduledDose? dose;
  final bool correctionAvailable;
  final Future<void> Function() onKeepServer;
  final Future<void> Function() onApplyCorrection;

  @override
  Widget build(BuildContext context) {
    final DoseEvent event = conflict.event;
    final String subject = dose == null
        ? 'Dose ${event.occurrenceId}'
        : '${dose!.profileName} · ${dose!.medicationWording}';
    return ListTile(
      key: Key('dose-sync-conflict-${event.eventId}'),
      leading: const Icon(Icons.sync_problem_rounded, color: AppPalette.orange),
      title: Text(subject),
      subtitle: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            'Local action: ${event.resolution.name.replaceAll('_', ' ')}. '
            '${conflict.message}',
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: <Widget>[
              TextButton(
                key: Key('keep-server-dose-${event.eventId}'),
                onPressed: onKeepServer,
                child: const Text('Keep server result'),
              ),
              FilledButton.tonal(
                key: Key('apply-dose-correction-${event.eventId}'),
                onPressed: correctionAvailable && conflict.canApplyAsCorrection && dose != null
                    ? onApplyCorrection
                    : null,
                child: const Text('Apply as correction'),
              ),
            ],
          ),
          if (!correctionAvailable)
            const Text(
              'Reconnect before applying a correction so the latest revision can be verified.',
              style: TextStyle(color: AppPalette.muted),
            ),
        ],
      ),
      isThreeLine: true,
    );
  }
}

class _ReminderSyncConflictTile extends StatelessWidget {
  const _ReminderSyncConflictTile({
    required this.conflict,
    required this.onKeepServer,
  });

  final MobileReminderSyncConflict conflict;
  final Future<void> Function() onKeepServer;

  @override
  Widget build(BuildContext context) {
    final ReminderInteractionEvent event = conflict.event;
    return ListTile(
      key: Key('reminder-sync-conflict-${event.eventId}'),
      leading: const Icon(Icons.notifications_paused_outlined,
          color: AppPalette.orange),
      title: Text(
        'Reminder action: ${event.interaction.wireName.replaceAll('_', ' ')}',
      ),
      subtitle: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(conflict.message),
          const SizedBox(height: 6),
          TextButton(
            key: Key('keep-server-reminder-${event.eventId}'),
            onPressed: onKeepServer,
            child: const Text('Keep current server state'),
          ),
        ],
      ),
      isThreeLine: true,
    );
  }
}

class _AuthorizedProfileTile extends StatelessWidget {
  const _AuthorizedProfileTile({required this.profile});

  final MobileProfile profile;

  @override
  Widget build(BuildContext context) {
    final String typeLabel = profile.profileType.replaceAll('_', ' ');
    final String stateLabel =
        profile.isArchived ? '$typeLabel profile · archived' : '$typeLabel profile';
    return ListTile(
      key: Key('authorized-profile-${profile.id}'),
      leading: CircleAvatar(
        backgroundColor: AppPalette.violetSoft,
        child: Icon(
          profile.isPet ? Icons.pets_rounded : Icons.person_outline_rounded,
          color: AppPalette.violetDark,
        ),
      ),
      title: Text(
        profile.displayName,
        style: const TextStyle(fontWeight: FontWeight.w800),
      ),
      subtitle: Text(stateLabel),
      trailing: Icon(
        profile.isArchived ? Icons.archive_outlined : Icons.verified_user_outlined,
        color: profile.isArchived ? AppPalette.muted : AppPalette.green,
        size: 19,
      ),
    );
  }
}

class _MedicationTile extends StatelessWidget {
  const _MedicationTile({required this.medication});

  final MobileMedication medication;

  @override
  Widget build(BuildContext context) {
    final List<String> details = <String>[
      if (medication.activeIngredient?.trim().isNotEmpty ?? false)
        medication.activeIngredient!.trim(),
      if (medication.strengthValue != null)
        '${formatNumber(medication.strengthValue!)}${medication.strengthUnit == null ? '' : ' ${medication.strengthUnit}'}',
      if (medication.doseForm?.trim().isNotEmpty ?? false) medication.doseForm!.trim(),
      'unit: ${medication.canonicalUnit}',
    ];
    return ListTile(
      key: Key('medication-${medication.id}'),
      leading: const Icon(Icons.medication_outlined, color: AppPalette.violet),
      title: Text(medication.exactWording),
      subtitle: Text(details.join(' · ')),
    );
  }
}

class _RegimenTile extends StatelessWidget {
  const _RegimenTile({
    required this.regimen,
    required this.profile,
    required this.onRecordPrn,
  });

  final MobileRegimen regimen;
  final MobileProfile? profile;
  final Future<void> Function()? onRecordPrn;

  @override
  Widget build(BuildContext context) {
    final String profileLabel = profile?.displayName ?? 'Profile ${regimen.profileId}';
    final List<String> details = <String>[
      profileLabel,
      '${formatNumber(regimen.doseQuantity)} ${regimen.doseUnit}',
      regimen.scheduleSummary,
      regimen.status,
      if (regimen.instructionsAsWritten?.trim().isNotEmpty ?? false)
        regimen.instructionsAsWritten!.trim(),
    ];
    return ListTile(
      key: Key('regimen-${regimen.id}'),
      leading: const Icon(Icons.event_repeat_outlined, color: AppPalette.violet),
      title: Text(regimen.medicationWording),
      subtitle: Text(details.join(' · ')),
      trailing: onRecordPrn == null
          ? null
          : TextButton(
              key: Key('record-prn-${regimen.id}'),
              onPressed: onRecordPrn,
              child: const Text('Record dose'),
            ),
    );
  }
}

class _ScheduledDoseTile extends StatelessWidget {
  const _ScheduledDoseTile({
    required this.dose,
    required this.allowedActions,
    required this.canWrite,
    required this.queued,
    required this.onResolve,
    required this.onSnooze,
  });

  final MobileScheduledDose dose;
  final Set<DoseResolution> allowedActions;
  final bool canWrite;
  final bool queued;
  final Future<void> Function(DoseResolution resolution) onResolve;
  final Future<void> Function() onSnooze;

  @override
  Widget build(BuildContext context) {
    final List<DoseResolution> otherActions = const <DoseResolution>[
      DoseResolution.skipped, DoseResolution.refused, DoseResolution.held,
      DoseResolution.vomited, DoseResolution.other,
    ].where(allowedActions.contains).toList();
    final List<String> details = <String>[
      _formatScheduledDoseTime(dose),
      '${formatNumber(dose.doseQuantity)} ${dose.doseUnit}',
      dose.status,
    ];
    return ListTile(
      key: Key('today-dose-${dose.occurrenceId}'),
      leading: const Icon(Icons.schedule_outlined, color: AppPalette.violet),
      title: Text('${dose.profileName} · ${dose.medicationWording}'),
      subtitle: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(details.join(' · ')),
          if (queued)
            const Text(
              'Saved encrypted · waiting to sync',
              style: TextStyle(color: AppPalette.orange),
            )
          else if (canWrite && dose.pending)
            Wrap(
              spacing: 4,
              children: <Widget>[
                TextButton(
                  key: Key('take-${dose.occurrenceId}'),
                  onPressed: () => onResolve(DoseResolution.taken),
                  child: const Text('Taken'),
                ),
                if (dose.canSnooze)
                  TextButton(
                    key: Key('snooze-${dose.occurrenceId}'),
                    onPressed: onSnooze,
                    child: const Text('Snooze'),
                  ),
                if (otherActions.isNotEmpty)
                  PopupMenuButton<DoseResolution>(
                  tooltip: 'Other dose outcome',
                  onSelected: onResolve,
                  itemBuilder: (BuildContext context) => <PopupMenuEntry<DoseResolution>>[
                    for (final DoseResolution action in otherActions)
                      PopupMenuItem(
                        value: action,
                        child: Text(action == DoseResolution.other
                            ? 'Other recorded outcome'
                            : '${action.name[0].toUpperCase()}${action.name.substring(1)}'),
                      ),
                  ],
                  child: const Padding(
                    padding: EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                    child: Text('More'),
                  ),
                ),
              ],
            ),
        ],
      ),
      isThreeLine: canWrite && dose.pending,
    );
  }
}

class _CaregiverAlertTile extends StatelessWidget {
  const _CaregiverAlertTile({
    required this.alert,
    required this.onAcknowledge,
  });

  final MobileCaregiverAlert alert;
  final Future<void> Function()? onAcknowledge;

  @override
  Widget build(BuildContext context) => ListTile(
        key: Key('caregiver-alert-${alert.id}'),
        leading: const Icon(Icons.notification_important_outlined, color: AppPalette.orange),
        title: Text('${alert.profileName} · ${alert.medicationWording}'),
        subtitle: Text(
          '${_formatDeviceDateTime(alert.scheduledAt)} · ${alert.status.replaceAll('_', ' ')}',
        ),
        trailing: onAcknowledge == null
            ? null
            : TextButton(
                onPressed: onAcknowledge,
                child: const Text('Acknowledge'),
              ),
      );
}

class _DoseHistoryTile extends StatelessWidget {
  const _DoseHistoryTile({
    required this.record,
    required this.profile,
    required this.regimen,
  });

  final MobileDoseRecord record;
  final MobileProfile? profile;
  final MobileRegimen? regimen;

  @override
  Widget build(BuildContext context) {
    final String subject = regimen?.medicationWording ?? 'Dose record';
    final List<String> details = <String>[
      profile?.displayName ?? 'Profile ${record.profileId}',
      record.action.replaceAll('_', ' '),
      _formatDeviceDateTime(record.occurredAt),
      if (record.note?.trim().isNotEmpty ?? false) record.note!.trim(),
    ];
    return ListTile(
      key: Key('dose-history-${record.id}'),
      leading: const Icon(Icons.history_outlined, color: AppPalette.violet),
      title: Text(subject),
      subtitle: Text(details.join(' · ')),
    );
  }
}

class _StockLotTile extends StatelessWidget {
  const _StockLotTile({required this.lot, required this.medication});

  final MobileStockLot lot;
  final MobileMedication? medication;

  @override
  Widget build(BuildContext context) {
    final List<String> details = <String>[
      '${formatNumber(lot.quantity)} ${lot.canonicalUnit}',
      if (lot.batchNumber?.trim().isNotEmpty ?? false) 'batch ${lot.batchNumber!.trim()}',
      if (lot.location?.trim().isNotEmpty ?? false) lot.location!.trim(),
      if (lot.expiresOn != null) 'expires ${formatUtcCalendarDate(lot.expiresOn!)}',
    ];
    return ListTile(
      key: Key('stock-lot-${lot.id}'),
      leading: const Icon(Icons.inventory_2_outlined, color: AppPalette.violet),
      title: Text(medication?.exactWording ?? 'Medication ${lot.medicationId}'),
      subtitle: Text(details.join(' · ')),
    );
  }
}

String _formatScheduledDoseTime(MobileScheduledDose dose) {
  final String nominal = dose.nominalLocal?.trim() ?? '';
  final String timezone = dose.timezone?.trim() ?? '';
  if (nominal.isNotEmpty) {
    final DateTime? localWallTime = DateTime.tryParse(nominal);
    final String wallTime = localWallTime == null
        ? nominal
        : _formatDateTimeParts(localWallTime);
    return timezone.isEmpty ? wallTime : '$wallTime $timezone';
  }
  return '${_formatDateTimeParts(dose.scheduledAt.toUtc())} UTC';
}

String _formatDeviceDateTime(DateTime value) => _formatDateTimeParts(value.toLocal());

String _formatDateTimeParts(DateTime value) =>
    '${_four(value.year)}-${_two(value.month)}-${_two(value.day)} '
    '${_two(value.hour)}:${_two(value.minute)}';

String _two(int value) => value.toString().padLeft(2, '0');
String _four(int value) => value.toString().padLeft(4, '0');
