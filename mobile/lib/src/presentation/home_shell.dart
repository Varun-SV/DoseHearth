import 'package:flutter/material.dart';

import '../auth/auth_models.dart';
import '../data/mobile_api.dart';
import '../data/mobile_cache.dart';
import '../data/mobile_data_controller.dart';
import '../data/mobile_models.dart';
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
    required this.onAuthorizationRejected,
  });

  final AuthSession session;
  final int authorizationGeneration;
  final bool Function(int generation) authorizationIsCurrent;
  final SecureKeyValueStore secureStore;
  final DoseHearthDataApiFactory dataApiFactory;
  final bool authorizationOffline;
  final int refreshRequest;
  final Future<void> Function() onAuthorizationRejected;

  @override
  State<ServerDrivenHome> createState() => _ServerDrivenHomeState();
}

class _ServerDrivenHomeState extends State<ServerDrivenHome> {
  late final MobileDataController _controller;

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
    _controller.initialize();
  }

  @override
  void didUpdateWidget(covariant ServerDrivenHome oldWidget) {
    super.didUpdateWidget(oldWidget);
    final bool offlineChanged = oldWidget.authorizationOffline != widget.authorizationOffline;
    if (offlineChanged) {
      _controller.updateAuthorizationOffline(widget.authorizationOffline);
    }
    if (!widget.authorizationOffline &&
        !offlineChanged &&
        oldWidget.refreshRequest != widget.refreshRequest) {
      _controller.refresh();
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: _controller,
        builder: (BuildContext context, Widget? child) {
          final MobileSnapshot? data = _controller.snapshot;
          final int totalRecords = data == null
              ? 0
              : data.profiles.length +
                  data.medications.length +
                  data.regimens.length +
                  data.today.length +
                  data.doseHistory.length +
                  data.stockLots.length;
          final bool cached = _controller.usingCachedData || widget.authorizationOffline;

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
            body: ListView(
              padding: const EdgeInsets.fromLTRB(20, 20, 20, 96),
              children: <Widget>[
                SoftCard(
                  child: Column(
                    children: <Widget>[
                      const Icon(Icons.cloud_done_outlined, size: 38, color: AppPalette.violet),
                      const SizedBox(height: 10),
                      Text(
                        '$totalRecords authorized server records',
                        key: const Key('server-record-count'),
                        style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w900),
                      ),
                      const SizedBox(height: 6),
                      Text(
                        data == null
                            ? 'No previous server snapshot is available for this verified scope.'
                            : cached
                                ? 'Showing the last successful encrypted snapshot.'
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
                const SectionHeader(title: 'Authorized profiles'),
                const SizedBox(height: 8),
                if (data == null || data.profiles.isEmpty)
                  const SoftCard(
                    child: Text(
                      'No authorized profiles were returned for this signed-in scope.',
                      style: TextStyle(color: AppPalette.muted),
                    ),
                  )
                else
                  SoftCard(
                    padding: EdgeInsets.zero,
                    child: Column(
                      children: <Widget>[
                        for (int index = 0; index < data.profiles.length; index++) ...<Widget>[
                          _AuthorizedProfileTile(profile: data.profiles[index]),
                          if (index != data.profiles.length - 1)
                            const Divider(height: 1, indent: 60, color: AppPalette.border),
                        ],
                      ],
                    ),
                  ),
              ],
            ),
            bottomNavigationBar: Container(
              key: const Key('data-provenance'),
              padding: const EdgeInsets.all(8),
              color: cached ? AppPalette.orangeSoft : AppPalette.greenSoft,
              child: Text(
                data == null
                    ? 'No synthetic fallback'
                    : cached
                        ? 'Encrypted offline cache'
                        : 'Live server-backed data',
                textAlign: TextAlign.center,
              ),
            ),
          );
        },
      );
}

class _AuthorizedProfileTile extends StatelessWidget {
  const _AuthorizedProfileTile({required this.profile});

  final MobileProfile profile;

  @override
  Widget build(BuildContext context) {
    final String typeLabel = profile.profileType.replaceAll('_', ' ');
    final String stateLabel = profile.isArchived ? '$typeLabel profile · archived' : '$typeLabel profile';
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
