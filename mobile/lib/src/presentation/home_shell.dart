import 'package:flutter/material.dart';

import '../auth/auth_models.dart';
import '../data/mobile_api.dart';
import '../data/mobile_cache.dart';
import '../data/mobile_data_controller.dart';
import '../data/mobile_models.dart';
import '../platform/secure_local_store.dart';
import 'ui.dart';

class ServerDrivenHome extends StatefulWidget {
  const ServerDrivenHome({super.key, required this.session, required this.secureStore, required this.dataApiFactory, required this.authorizationOffline, required this.onAuthorizationRejected});
  final AuthSession session;
  final SecureKeyValueStore secureStore;
  final DoseHearthDataApiFactory dataApiFactory;
  final bool authorizationOffline;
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
    if (oldWidget.authorizationOffline != widget.authorizationOffline) {
      _controller.updateAuthorizationOffline(widget.authorizationOffline);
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
              : data.profiles.length + data.medications.length + data.regimens.length + data.today.length + data.doseHistory.length + data.stockLots.length;
          return Scaffold(
            appBar: AppBar(
              title: const DoseHearthLogo(compact: true),
              actions: <Widget>[
                IconButton(
                  key: const Key('refresh-server-data'),
                  tooltip: 'Refresh server data',
                  onPressed: widget.authorizationOffline || _controller.syncing ? null : _controller.refresh,
                  icon: const Icon(Icons.sync_rounded),
                ),
              ],
            ),
            body: Center(
              child: Padding(
                padding: const EdgeInsets.all(20),
                child: SoftCard(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: <Widget>[
                      const Icon(Icons.cloud_done_outlined, size: 38, color: AppPalette.violet),
                      const SizedBox(height: 10),
                      Text('$totalRecords authorized server records', key: const Key('server-record-count'), style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w900)),
                      const SizedBox(height: 6),
                      Text(
                        data == null
                            ? 'No previous server snapshot is available for this verified scope.'
                            : _controller.usingCachedData || widget.authorizationOffline
                                ? 'Showing the last successful encrypted snapshot.'
                                : 'The signed-in view is populated from the household server.',
                        textAlign: TextAlign.center,
                        style: const TextStyle(color: AppPalette.muted),
                      ),
                      if (_controller.message != null) ...<Widget>[const SizedBox(height: 8), Text(_controller.message!, textAlign: TextAlign.center)],
                    ],
                  ),
                ),
              ),
            ),
            bottomNavigationBar: Container(
              key: const Key('data-provenance'),
              padding: const EdgeInsets.all(8),
              color: _controller.usingCachedData || widget.authorizationOffline ? AppPalette.orangeSoft : AppPalette.greenSoft,
              child: Text(data == null ? 'No synthetic fallback' : _controller.usingCachedData || widget.authorizationOffline ? 'Encrypted offline cache' : 'Live server-backed data', textAlign: TextAlign.center),
            ),
          );
        },
      );
}
