import 'package:flutter/material.dart';

import '../auth/auth_api.dart';
import '../auth/auth_controller.dart';
import '../auth/auth_models.dart';
import '../auth/auth_storage.dart';
import '../auth/insecure_transport_consent.dart';
import '../data/mobile_api.dart';
import '../platform/secure_local_store.dart';
import '../reminders/android_reminder_gateway.dart';
import '../sync/device_identity.dart';
import 'server_driven_home.dart';
import 'ui.dart';

class AuthGate extends StatefulWidget {
  const AuthGate({super.key, this.secureStore, this.apiFactory, this.dataApiFactory});
  final SecureKeyValueStore? secureStore;
  final DoseHearthAuthApiFactory? apiFactory;
  final DoseHearthDataApiFactory? dataApiFactory;
  @override
  State<AuthGate> createState() => _AuthGateState();
}

class _AuthGateState extends State<AuthGate> with WidgetsBindingObserver {
  late final AuthController _controller;
  late final SecureKeyValueStore _store;
  late final DoseHearthDataApiFactory _dataApiFactory;
  late final InsecureTransportConsentStore _transportConsent;
  late final AndroidReminderGateway _authorizationReminderGateway;
  int _dataRefreshRequest = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _store = widget.secureStore ?? MethodChannelSecureKeyValueStore();
    _authorizationReminderGateway = AndroidReminderGateway();
    _transportConsent = InsecureTransportConsentStore(_store);
    _dataApiFactory = widget.dataApiFactory ??
        (String url) => IoDoseHearthDataApi(
              url,
              allowInsecureHttp: Uri.parse(url).scheme == 'http',
            );
    _controller = AuthController(
      persistence: SecureAuthSessionPersistence(_store),
      cachePruner: SecureProfileCachePruner(_store),
      apiFactory: widget.apiFactory ??
          (String url) => IoDoseHearthAuthApi(
                url,
                allowInsecureHttp: Uri.parse(url).scheme == 'http',
              ),
      beforeSessionCleared: _clearSessionSideEffects,
    );
    _controller.initialize();
  }

  Future<void> _clearSessionSideEffects(AuthSession session) async {
    Object? firstError;
    try {
      await _authorizationReminderGateway.clearAllReminderState();
    } on Object catch (error) {
      firstError = error;
    }
    try {
      final DoseHearthDataApi api = _dataApiFactory(session.serverUrl);
      if (api is DoseHearthWriteApi) {
        // `is` promotion doesn't carry across sibling interfaces implemented
        // by the same class, so an explicit cast is needed here.
        final DoseHearthWriteApi writeApi = api as DoseHearthWriteApi;
        await writeApi
            .disablePushSubscription(
              session.accessToken,
              deviceId: await DeviceIdentityStore(_store).deviceId(),
            )
            .timeout(const Duration(seconds: 3));
      }
    } on Object catch (error) {
      firstError ??= error;
    }
    if (firstError != null) throw firstError;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _refreshAfterResume();
  }

  Future<void> _refreshAfterResume() async {
    if (_controller.busy) return;
    final int generation = _controller.authorizationGeneration;
    await _controller.refreshAuthorization();
    if (!mounted) return;
    if (_controller.phase == AuthPhase.signedIn &&
        !_controller.offline &&
        _controller.authorizationGeneration == generation) {
      setState(() => _dataRefreshRequest += 1);
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: _controller,
        builder: (BuildContext context, Widget? child) => switch (_controller.phase) {
          AuthPhase.booting => const Scaffold(body: Center(child: CircularProgressIndicator())),
          AuthPhase.signedOut => _LoginPage(
              controller: _controller,
              transportConsent: _transportConsent,
            ),
          AuthPhase.passwordChangeRequired => _PasswordPage(controller: _controller),
          AuthPhase.signedIn => _SessionRouter(
              controller: _controller,
              store: _store,
              dataApiFactory: _dataApiFactory,
              dataRefreshRequest: _dataRefreshRequest,
            ),
        },
      );
}

class _LoginPage extends StatefulWidget {
  const _LoginPage({
    required this.controller,
    required this.transportConsent,
  });
  final AuthController controller;
  final InsecureTransportConsentStore transportConsent;
  @override
  State<_LoginPage> createState() => _LoginPageState();
}

class _LoginPageState extends State<_LoginPage> {
  late final TextEditingController _server;
  final TextEditingController _login = TextEditingController();
  final TextEditingController _household = TextEditingController();
  final TextEditingController _password = TextEditingController();
  bool _obscure = true;

  @override
  void initState() {
    super.initState();
    _server = TextEditingController(text: widget.controller.serverUrl ?? '');
  }

  @override
  void dispose() {
    _server.dispose();
    _login.dispose();
    _household.dispose();
    _password.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_login.text.trim().isEmpty || _password.text.isEmpty) return;
    bool allowInsecureHttp = false;
    // Addresses typed without a scheme (e.g. 192.168.1.20:8765) get http://;
    // the consent dialog below still gates that connection.
    final String serverInput = withDefaultScheme(_server.text);
    try {
      final String normalized = normalizeDoseHearthServerUrl(
        serverInput,
        allowInsecureHttp: true,
      );
      allowInsecureHttp = Uri.parse(normalized).scheme == 'http';
      if (allowInsecureHttp &&
          !await widget.transportConsent.contains(normalized)) {
        if (!mounted) return;
        final bool approved = await showDialog<bool>(
              context: context,
              builder: (BuildContext dialogContext) => AlertDialog(
                title: const Text('Unencrypted connection'),
                content: const Text(
                  'This server uses HTTP. Passwords, medication records, and session tokens may be visible to devices or networks between you and the server. DoseHearth will never silently downgrade an HTTPS address.',
                ),
                actions: <Widget>[
                  TextButton(
                    onPressed: () => Navigator.pop(dialogContext, false),
                    child: const Text('Cancel'),
                  ),
                  FilledButton(
                    key: const Key('approve-insecure-http'),
                    onPressed: () => Navigator.pop(dialogContext, true),
                    child: const Text('Connect using insecure HTTP'),
                  ),
                ],
              ),
            ) ??
            false;
        if (!approved) return;
        await widget.transportConsent.approve(normalized);
      }
    } on FormatException {
      // The controller presents the shared URL validation message.
    } on Object {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Could not save transport consent securely.'),
        ),
      );
      return;
    }
    await widget.controller.login(
      serverUrl: serverInput,
      loginName: _login.text,
      password: _password.text,
      householdSlug: _household.text,
      allowInsecureHttp: allowInsecureHttp,
    );
    if (mounted && widget.controller.phase != AuthPhase.signedOut) _password.clear();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const DoseHearthLogo(compact: true)),
        body: SafeArea(
          child: ListView(
            padding: const EdgeInsets.all(18),
            children: <Widget>[
              const Text('Sign in to your household', style: TextStyle(fontSize: 28, fontWeight: FontWeight.w900, color: AppPalette.violetDark)),
              const SizedBox(height: 6),
              const Text('The server decides your role and exact profile scope. There is no client-side role selector.', style: TextStyle(color: AppPalette.muted)),
              const SizedBox(height: 18),
              SoftCard(
                child: Column(children: <Widget>[
                  TextField(
                    key: const Key('server-url'),
                    controller: _server,
                    keyboardType: TextInputType.url,
                    autocorrect: false,
                    decoration: const InputDecoration(
                      labelText: 'Server URL',
                      hintText: 'http://192.168.1.20:8765',
                      helperText: 'The address shown in the DoseHearth tray menu on the server PC. Away from home, use its Tailscale address.',
                      helperMaxLines: 3,
                      prefixIcon: Icon(Icons.lock_outline_rounded),
                    ),
                  ),
                  const SizedBox(height: 10),
                  TextField(key: const Key('login-name'), controller: _login, autocorrect: false, decoration: const InputDecoration(labelText: 'Login name', prefixIcon: Icon(Icons.person_outline_rounded))),
                  const SizedBox(height: 10),
                  TextField(key: const Key('household-slug'), controller: _household, autocorrect: false, decoration: const InputDecoration(labelText: 'Household identifier (shared servers)', prefixIcon: Icon(Icons.home_outlined))),
                  const SizedBox(height: 10),
                  TextField(
                    key: const Key('login-password'),
                    controller: _password,
                    obscureText: _obscure,
                    onSubmitted: (_) => _submit(),
                    decoration: InputDecoration(
                      labelText: 'Password',
                      prefixIcon: const Icon(Icons.password_rounded),
                      suffixIcon: IconButton(onPressed: () => setState(() => _obscure = !_obscure), icon: Icon(_obscure ? Icons.visibility_outlined : Icons.visibility_off_outlined)),
                    ),
                  ),
                  if (widget.controller.message != null) ...<Widget>[
                    const SizedBox(height: 10),
                    _Message(widget.controller.message!),
                  ],
                  const SizedBox(height: 14),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton.icon(
                      key: const Key('sign-in'),
                      onPressed: widget.controller.busy ? null : _submit,
                      icon: const Icon(Icons.login_rounded),
                      label: Text(widget.controller.busy ? 'Signing in…' : 'Sign in'),
                    ),
                  ),
                ]),
              ),
              const SizedBox(height: 10),
              const Text('HTTPS is the default. Insecure HTTP requires explicit consent saved separately for each server.', style: TextStyle(color: AppPalette.muted, fontSize: 10)),
            ],
          ),
        ),
      );
}

class _PasswordPage extends StatefulWidget {
  const _PasswordPage({required this.controller});
  final AuthController controller;
  @override
  State<_PasswordPage> createState() => _PasswordPageState();
}

class _PasswordPageState extends State<_PasswordPage> {
  final TextEditingController _current = TextEditingController();
  final TextEditingController _next = TextEditingController();
  final TextEditingController _confirm = TextEditingController();
  String? _localMessage;

  @override
  void dispose() {
    _current.dispose();
    _next.dispose();
    _confirm.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_next.text.length < 12) {
      setState(() => _localMessage = 'Use at least 12 characters.');
      return;
    }
    if (_next.text != _confirm.text) {
      setState(() => _localMessage = 'The new passwords do not match.');
      return;
    }
    setState(() => _localMessage = null);
    await widget.controller.changePassword(currentPassword: _current.text, newPassword: _next.text);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const DoseHearthLogo(compact: true)),
        body: SafeArea(
          child: ListView(
            padding: const EdgeInsets.all(18),
            children: <Widget>[
              const Text('Choose your own password', style: TextStyle(fontSize: 26, fontWeight: FontWeight.w900, color: AppPalette.violetDark)),
              const SizedBox(height: 12),
              SoftCard(child: Column(children: <Widget>[
                TextField(key: const Key('current-password'), controller: _current, obscureText: true, decoration: const InputDecoration(labelText: 'Current password')),
                const SizedBox(height: 10),
                TextField(key: const Key('new-password'), controller: _next, obscureText: true, decoration: const InputDecoration(labelText: 'New password')),
                const SizedBox(height: 10),
                TextField(key: const Key('confirm-password'), controller: _confirm, obscureText: true, decoration: const InputDecoration(labelText: 'Confirm new password')),
                if (_localMessage != null || widget.controller.message != null) ...<Widget>[
                  const SizedBox(height: 10),
                  _Message(_localMessage ?? widget.controller.message!),
                ],
                const SizedBox(height: 14),
                SizedBox(width: double.infinity, child: FilledButton(key: const Key('change-password'), onPressed: widget.controller.busy ? null : _submit, child: const Text('Update password'))),
                TextButton(onPressed: widget.controller.busy ? null : widget.controller.logout, child: const Text('Sign out instead')),
              ])),
            ],
          ),
        ),
      );
}

class _SessionRouter extends StatelessWidget {
  const _SessionRouter({required this.controller, required this.store, required this.dataApiFactory, required this.dataRefreshRequest});
  final AuthController controller;
  final SecureKeyValueStore store;
  final DoseHearthDataApiFactory dataApiFactory;
  final int dataRefreshRequest;

  @override
  Widget build(BuildContext context) {
    final AuthSession session = controller.session!;
    final int generation = controller.authorizationGeneration;
    final bool allowed = switch (session.role) {
      'manager' => session.profileScope.householdWide,
      'member' => session.profileScope.mode == ProfileScopeMode.self && session.profileScope.profileIds.length == 1,
      'caregiver' || 'guest' => session.profileScope.mode == ProfileScopeMode.delegated && session.profileScope.profileIds.isNotEmpty,
      _ => false,
    };
    final Widget content = allowed
        ? ServerDrivenHome(
            key: ValueKey<String>('${_scopeKey(session)}:$generation'),
            session: session,
            authorizationGeneration: generation,
            authorizationIsCurrent: controller.isAuthorizationGenerationCurrent,
            secureStore: store,
            dataApiFactory: dataApiFactory,
            authorizationOffline: controller.offline,
            refreshRequest: dataRefreshRequest,
            // A data endpoint has already rejected this bearer. Fail closed
            // immediately instead of relying on a second /auth/me request that
            // could itself be unavailable.
            onAuthorizationRejected: controller.logout,
          )
        : _NoProfileAccess(session: session);
    return Column(children: <Widget>[
      _StatusStrip(session: session, offline: controller.offline),
      Expanded(child: Stack(children: <Widget>[
        Positioned.fill(child: content),
        Positioned(
          right: 14,
          bottom: 14,
          child: FloatingActionButton.small(
            key: const Key('session-menu'),
            tooltip: 'Session',
            onPressed: () => _showSession(context, session),
            child: const Icon(Icons.manage_accounts_outlined),
          ),
        ),
      ])),
    ]);
  }

  Future<void> _showSession(BuildContext context, AuthSession session) async {
    await showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (BuildContext sheetContext) => SafeArea(
        child: Column(mainAxisSize: MainAxisSize.min, children: <Widget>[
          ListTile(title: Text(session.displayName), subtitle: Text('${session.role} · ${session.profileScope.mode.wireName}')),
          ListTile(leading: const Icon(Icons.sync), title: const Text('Refresh access'), onTap: () { Navigator.pop(sheetContext); controller.refreshAuthorization(); }),
          ListTile(key: const Key('sign-out'), leading: const Icon(Icons.logout), title: const Text('Sign out'), onTap: () { Navigator.pop(sheetContext); controller.logout(); }),
        ]),
      ),
    );
  }
}

class _StatusStrip extends StatelessWidget {
  const _StatusStrip({required this.session, required this.offline});
  final AuthSession session;
  final bool offline;
  @override
  Widget build(BuildContext context) => Material(
        color: offline ? AppPalette.orangeSoft : AppPalette.greenSoft,
        child: SafeArea(
          bottom: false,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
            child: Text(
              offline ? 'Offline · verified cached scope for ${session.displayName}' : 'Authenticated as ${session.displayName} · ${session.role} · server-enforced scope',
              style: const TextStyle(fontSize: 9, fontWeight: FontWeight.w700, color: AppPalette.ink),
            ),
          ),
        ),
      );
}

class _NoProfileAccess extends StatelessWidget {
  const _NoProfileAccess({required this.session});
  final AuthSession session;
  @override
  Widget build(BuildContext context) => Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(mainAxisSize: MainAxisSize.min, children: <Widget>[
            const Icon(Icons.lock_person_outlined, color: AppPalette.orange, size: 44),
            const SizedBox(height: 12),
            const Text('No medication profile is assigned', textAlign: TextAlign.center, style: TextStyle(fontSize: 20, fontWeight: FontWeight.w900)),
            const SizedBox(height: 6),
            Text('${session.displayName} can sign in, but the server returned no usable profile scope.', textAlign: TextAlign.center, style: const TextStyle(color: AppPalette.muted)),
          ]),
        ),
      );
}

class _Message extends StatelessWidget {
  const _Message(this.value);
  final String value;
  @override
  Widget build(BuildContext context) => Container(
        width: double.infinity,
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(color: AppPalette.orangeSoft, borderRadius: BorderRadius.circular(12)),
        child: Text(value, style: const TextStyle(fontSize: 10)),
      );
}

String _scopeKey(AuthSession session) {
  final List<String> ids = List<String>.of(session.profileScope.profileIds)..sort();
  return <String>[session.accountId, session.householdId, session.role, session.profileScope.mode.wireName, ...ids].join(':');
}
