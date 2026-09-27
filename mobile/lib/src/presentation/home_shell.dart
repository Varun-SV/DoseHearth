import 'dart:async';

import 'package:flutter/material.dart';

import '../auth/auth_models.dart';
import '../data/mobile_api.dart';
import '../data/mobile_cache.dart';
import '../data/mobile_data_controller.dart';
import '../data/mobile_models.dart';
import '../data/models/model_parsing.dart';
import '../platform/secure_local_store.dart';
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
  Timer? _refreshTimer;

  @override
  void initState() {
    super.initState();
    _controller = MobileDataController(
      session: widget.session,
      authorizationGeneration: widget.authorizationGeneration,
      authorizationIsCurrent: widget.authorizationIsCurrent,
      cache: MobileSnapshotCache(widget.secureStore),
      apiFactory: widget.dataApiFactory,
      authorizationOffline: widget.authorizationOffline,
      onAuthorizationRejected: widget.onAuthorizationRejected,
    );
    unawaited(_controller.initialize());
    _scheduleAutomaticRefresh();
  }

  void _scheduleAutomaticRefresh() {
    _refreshTimer?.cancel();
    _refreshTimer = Timer.periodic(widget.autoRefreshInterval, (Timer timer) {
      if (!widget.authorizationOffline) {
        unawaited(_controller.refresh());
      }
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
      unawaited(_controller.refresh());
    }
    if (oldWidget.autoRefreshInterval != widget.autoRefreshInterval) {
      _scheduleAutomaticRefresh();
    }
  }

  @override
  void dispose() {
    _refreshTimer?.cancel();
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
                  data.stockLots.length;
          final bool showingCached = _controller.usingCachedData;
          final bool offline = widget.authorizationOffline;
          final bool persisted = _controller.snapshotPersisted;
          final bool encryptedOffline =
              data != null && (showingCached || (offline && persisted));
          final bool inMemoryOnlyOffline = data != null && offline && !persisted;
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

          return Scaffold(
            appBar: AppBar(
              title: const DoseHearthLogo(compact: true),
              actions: <Widget>[
                IconButton(
                  key: const Key('refresh-server-data'),
                  tooltip: 'Refresh server data',
                  onPressed: widget.authorizationOffline || _controller.syncing
                      ? null
                      : _controller.refresh,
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
                          for (final MobileScheduledDose dose
                              in data?.today ?? const <MobileScheduledDose>[])
                            _ScheduledDoseTile(dose: dose),
                        ],
                      ),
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
  const _RegimenTile({required this.regimen, required this.profile});

  final MobileRegimen regimen;
  final MobileProfile? profile;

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
    );
  }
}

class _ScheduledDoseTile extends StatelessWidget {
  const _ScheduledDoseTile({required this.dose});

  final MobileScheduledDose dose;

  @override
  Widget build(BuildContext context) {
    final List<String> details = <String>[
      _formatScheduledDoseTime(dose),
      '${formatNumber(dose.doseQuantity)} ${dose.doseUnit}',
      dose.status,
    ];
    return ListTile(
      key: Key('today-dose-${dose.occurrenceId}'),
      leading: const Icon(Icons.schedule_outlined, color: AppPalette.violet),
      title: Text('${dose.profileName} · ${dose.medicationWording}'),
      subtitle: Text(details.join(' · ')),
    );
  }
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
