import 'package:flutter/material.dart';

import '../auth/auth_api.dart';
import '../auth/auth_controller.dart';
import '../auth/auth_models.dart';
import '../auth/auth_storage.dart';
import '../platform/secure_local_store.dart';
import 'home_shell.dart';
import 'role_preview.dart';
import 'ui.dart';

class AuthGate extends StatefulWidget {
  const AuthGate({
    super.key,
    this.secureStore,
    this.apiFactory,
  });

  final SecureKeyValueStore? secureStore;
  final DoseHearthAuthApiFactory? apiFactory;

  @override
  State<AuthGate> createState() => _AuthGateState();
}

class _AuthGateState extends State<AuthGate> with WidgetsBindingObserver {
  late final AuthController _controller;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    final SecureKeyValueStore store =
        widget.secureStore ?? MethodChannelSecureKeyValueStore();
    _controller = AuthController(
      persistence: SecureAuthSessionPersistence(store),
      cachePruner: SecureProfileCachePruner(store),
      apiFactory: widget.apiFactory ??
          (String serverUrl) => IoDoseHearthAuthApi(serverUrl),
    );
    _controller.initialize();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _controller.refreshAuthorization();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: _controller,
      builder: (BuildContext context, Widget? child) {
        return switch (_controller.phase) {
          AuthPhase.booting => const _AuthBootPage(),
          AuthPhase.signedOut => RealLoginPage(controller: _controller),
          AuthPhase.passwordChangeRequired =>
            PasswordChangePage(controller: _controller),
          AuthPhase.signedIn => _SessionRouter(controller: _controller),
        };
      },
    );
  }
}

class _AuthBootPage extends StatelessWidget {
  const _AuthBootPage();

  @override
  Widget build(BuildContext context) {
    return const Scaffold(
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            DoseHearthLogo(),
            SizedBox(height: 18),
            CircularProgressIndicator(),
            SizedBox(height: 10),
            Text(
              'Checking encrypted session…',
              style: TextStyle(color: AppPalette.muted, fontSize: 11),
            ),
          ],
        ),
      ),
    );
  }
}

class RealLoginPage extends StatefulWidget {
  const RealLoginPage({super.key, required this.controller});

  final AuthController controller;

  @override
  State<RealLoginPage> createState() => _RealLoginPageState();
}

class _RealLoginPageState extends State<RealLoginPage> {
  late final TextEditingController _serverController;
  final TextEditingController _loginController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  bool _obscurePassword = true;

  @override
  void initState() {
    super.initState();
    _serverController = TextEditingController(
      text: widget.controller.serverUrl ?? 'https://',
    );
  }

  @override
  void dispose() {
    _serverController.dispose();
    _loginController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  Future<void> _signIn() async {
    FocusScope.of(context).unfocus();
    if (_loginController.text.trim().isEmpty ||
        _passwordController.text.isEmpty) {
      return;
    }
    await widget.controller.login(
      serverUrl: _serverController.text,
      loginName: _loginController.text,
      password: _passwordController.text,
    );
    if (mounted && widget.controller.phase != AuthPhase.signedOut) {
      _passwordController.clear();
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        toolbarHeight: 72,
        titleSpacing: 18,
        title: const DoseHearthLogo(compact: true),
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(18, 18, 18, 30),
          children: <Widget>[
            const Text(
              'Sign in to your household',
              style: TextStyle(
                color: AppPalette.violetDark,
                fontSize: 29,
                fontWeight: FontWeight.w900,
              ),
            ),
            const SizedBox(height: 7),
            const Text(
              'DoseHearth asks the server for your role and exact profile scope. There is no client-side role selector.',
              style: TextStyle(color: AppPalette.muted, fontSize: 13, height: 1.35),
            ),
            const SizedBox(height: 18),
            SoftCard(
              background: const Color(0xFFF8F6FF),
              borderColor: const Color(0xFFE2DAFF),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  const Row(
                    children: <Widget>[
                      Icon(Icons.dns_outlined, color: AppPalette.violetDark),
                      SizedBox(width: 9),
                      Text(
                        'Household server',
                        style: TextStyle(
                          color: AppPalette.ink,
                          fontWeight: FontWeight.w900,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    key: const Key('server-url'),
                    controller: _serverController,
                    keyboardType: TextInputType.url,
                    autocorrect: false,
                    enableSuggestions: false,
                    decoration: const InputDecoration(
                      labelText: 'HTTPS server URL',
                      hintText: 'https://dosehearth.example.com',
                      prefixIcon: Icon(Icons.lock_outline_rounded),
                    ),
                  ),
                  const SizedBox(height: 8),
                  const Text(
                    'TLS certificates are verified normally. The app does not bypass certificate errors or accept clear-text HTTP.',
                    style: TextStyle(color: AppPalette.muted, fontSize: 9, height: 1.35),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 14),
            SoftCard(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  const Text(
                    'Account',
                    style: TextStyle(
                      color: AppPalette.ink,
                      fontSize: 16,
                      fontWeight: FontWeight.w900,
                    ),
                  ),
                  const SizedBox(height: 14),
                  TextField(
                    key: const Key('login-name'),
                    controller: _loginController,
                    textInputAction: TextInputAction.next,
                    autocorrect: false,
                    decoration: const InputDecoration(
                      labelText: 'Login name',
                      prefixIcon: Icon(Icons.person_outline_rounded),
                    ),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    key: const Key('login-password'),
                    controller: _passwordController,
                    obscureText: _obscurePassword,
                    onSubmitted: (_) => _signIn(),
                    decoration: InputDecoration(
                      labelText: 'Password',
                      prefixIcon: const Icon(Icons.password_rounded),
                      suffixIcon: IconButton(
                        tooltip: _obscurePassword ? 'Show password' : 'Hide password',
                        onPressed: () {
                          setState(() => _obscurePassword = !_obscurePassword);
                        },
                        icon: Icon(
                          _obscurePassword
                              ? Icons.visibility_outlined
                              : Icons.visibility_off_outlined,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 14),
                  const _AccessScopeCallout(),
                  if (widget.controller.message != null) ...<Widget>[
                    const SizedBox(height: 12),
                    _InlineMessage(widget.controller.message!),
                  ],
                  const SizedBox(height: 16),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton.icon(
                      key: const Key('sign-in'),
                      onPressed: widget.controller.busy ? null : _signIn,
                      icon: widget.controller.busy
                          ? const SizedBox.square(
                              dimension: 18,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : const Icon(Icons.login_rounded),
                      label: Text(widget.controller.busy ? 'Signing in…' : 'Sign in'),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _AccessScopeCallout extends StatelessWidget {
  const _AccessScopeCallout();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: const Color(0xFFF2FAF7),
        borderRadius: BorderRadius.circular(15),
        border: Border.all(color: const Color(0xFFCDEBE1)),
      ),
      child: const Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(Icons.shield_outlined, color: AppPalette.green, size: 19),
          SizedBox(width: 9),
          Expanded(
            child: Text(
              'The server enforces profile access. A normal member receives only their linked profile; caregiver and guest accounts receive only explicit grants.',
              style: TextStyle(
                color: AppPalette.ink,
                fontSize: 10,
                fontWeight: FontWeight.w600,
                height: 1.35,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class PasswordChangePage extends StatefulWidget {
  const PasswordChangePage({super.key, required this.controller});

  final AuthController controller;

  @override
  State<PasswordChangePage> createState() => _PasswordChangePageState();
}

class _PasswordChangePageState extends State<PasswordChangePage> {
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
    final String next = _next.text;
    if (next.length < 12) {
      setState(() => _localMessage = 'Use at least 12 characters for the new password.');
      return;
    }
    if (next != _confirm.text) {
      setState(() => _localMessage = 'The new passwords do not match.');
      return;
    }
    if (_current.text == next) {
      setState(() => _localMessage = 'The new password must be different.');
      return;
    }
    setState(() => _localMessage = null);
    await widget.controller.changePassword(
      currentPassword: _current.text,
      newPassword: next,
    );
    if (mounted && widget.controller.phase == AuthPhase.signedIn) {
      _current.clear();
      _next.clear();
      _confirm.clear();
    }
  }

  @override
  Widget build(BuildContext context) {
    final AuthSession? session = widget.controller.session;
    return Scaffold(
      appBar: AppBar(title: const DoseHearthLogo(compact: true)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(18),
          children: <Widget>[
            const Text(
              'Choose your own password',
              style: TextStyle(
                color: AppPalette.violetDark,
                fontSize: 27,
                fontWeight: FontWeight.w900,
              ),
            ),
            const SizedBox(height: 7),
            Text(
              '${session?.displayName ?? 'This account'} is using a manager-issued handover password. Medication data stays locked until you replace it.',
              style: const TextStyle(color: AppPalette.muted, fontSize: 12, height: 1.4),
            ),
            const SizedBox(height: 18),
            SoftCard(
              child: Column(
                children: <Widget>[
                  TextField(
                    key: const Key('current-password'),
                    controller: _current,
                    obscureText: true,
                    decoration: const InputDecoration(labelText: 'Current password'),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    key: const Key('new-password'),
                    controller: _next,
                    obscureText: true,
                    decoration: const InputDecoration(labelText: 'New password'),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    key: const Key('confirm-password'),
                    controller: _confirm,
                    obscureText: true,
                    decoration: const InputDecoration(labelText: 'Confirm new password'),
                  ),
                  if (_localMessage != null || widget.controller.message != null) ...<Widget>[
                    const SizedBox(height: 12),
                    _InlineMessage(_localMessage ?? widget.controller.message!),
                  ],
                  const SizedBox(height: 16),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton(
                      key: const Key('change-password'),
                      onPressed: widget.controller.busy ? null : _submit,
                      child: Text(widget.controller.busy ? 'Updating…' : 'Update password'),
                    ),
                  ),
                  const SizedBox(height: 8),
                  TextButton(
                    onPressed: widget.controller.busy ? null : widget.controller.logout,
                    child: const Text('Sign out instead'),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _SessionRouter extends StatelessWidget {
  const _SessionRouter({required this.controller});

  final AuthController controller;

  @override
  Widget build(BuildContext context) {
    final AuthSession session = controller.session!;
    final Widget dashboard = switch (session.role) {
      'manager' when session.profileScope.householdWide => const HouseholdHomeShell(),
      'member'
          when session.profileScope.mode == ProfileScopeMode.self &&
              session.profileScope.profileIds.length == 1 =>
        const MemberHomeShell(),
      'caregiver' || 'guest'
          when session.profileScope.mode == ProfileScopeMode.delegated &&
              session.profileScope.profileIds.isNotEmpty =>
        _DelegatedAccessPage(session: session),
      _ => _NoProfileAccessPage(session: session),
    };

    return Stack(
      children: <Widget>[
        Column(
          children: <Widget>[
            _AuthenticatedStatusStrip(session: session, offline: controller.offline),
            Expanded(child: dashboard),
          ],
        ),
        Positioned(
          right: 14,
          bottom: 88,
          child: SafeArea(
            child: FloatingActionButton.small(
              heroTag: 'dosehearth-session-menu',
              tooltip: 'Session',
              onPressed: () => _showSessionSheet(context, session),
              child: const Icon(Icons.manage_accounts_outlined),
            ),
          ),
        ),
      ],
    );
  }

  Future<void> _showSessionSheet(BuildContext context, AuthSession session) async {
    await showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (BuildContext context) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                session.displayName,
                style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w900),
              ),
              const SizedBox(height: 4),
              Text(
                '${session.role} · ${session.profileScope.mode.wireName}',
                style: const TextStyle(color: AppPalette.muted),
              ),
              const SizedBox(height: 3),
              Text(
                session.serverUrl,
                style: const TextStyle(color: AppPalette.muted, fontSize: 11),
              ),
              const SizedBox(height: 14),
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: const Icon(Icons.sync_rounded),
                title: const Text('Refresh access'),
                subtitle: const Text('Re-check role and delegated profiles now.'),
                onTap: () {
                  Navigator.of(context).pop();
                  controller.refreshAuthorization();
                },
              ),
              ListTile(
                key: const Key('sign-out'),
                contentPadding: EdgeInsets.zero,
                leading: const Icon(Icons.logout_rounded),
                title: const Text('Sign out'),
                subtitle: const Text('Clears the encrypted session and profile-scoped cache.'),
                onTap: () {
                  Navigator.of(context).pop();
                  controller.logout();
                },
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _AuthenticatedStatusStrip extends StatelessWidget {
  const _AuthenticatedStatusStrip({required this.session, required this.offline});

  final AuthSession session;
  final bool offline;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: offline ? AppPalette.orangeSoft : const Color(0xFFF2FAF7),
      child: SafeArea(
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          child: Row(
            children: <Widget>[
              Icon(
                offline ? Icons.cloud_off_outlined : Icons.verified_user_outlined,
                size: 15,
                color: offline ? AppPalette.orange : AppPalette.green,
              ),
              const SizedBox(width: 7),
              Expanded(
                child: Text(
                  offline
                      ? 'Offline · using the last non-expired verified scope for ${session.displayName}'
                      : 'Authenticated as ${session.displayName} · ${session.role} · server-enforced scope',
                  style: const TextStyle(
                    color: AppPalette.ink,
                    fontSize: 9,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _DelegatedAccessPage extends StatelessWidget {
  const _DelegatedAccessPage({required this.session});

  final AuthSession session;

  @override
  Widget build(BuildContext context) {
    final bool caregiver = session.role == 'caregiver';
    return Scaffold(
      appBar: AppBar(title: const DoseHearthLogo(compact: true)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(18),
          children: <Widget>[
            Text(
              caregiver ? 'Caregiver access' : 'Guest access',
              style: const TextStyle(
                color: AppPalette.violetDark,
                fontSize: 26,
                fontWeight: FontWeight.w900,
              ),
            ),
            const SizedBox(height: 8),
            Text(
              '${session.profileScope.profileIds.length} profile${session.profileScope.profileIds.length == 1 ? '' : 's'} delegated by the household manager.',
              style: const TextStyle(color: AppPalette.muted, fontSize: 12),
            ),
            const SizedBox(height: 16),
            SoftCard(
              background: const Color(0xFFF2FAF7),
              borderColor: const Color(0xFFCDEBE1),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  const Icon(Icons.shield_outlined, color: AppPalette.green),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      caregiver
                          ? 'Only explicitly delegated profiles will be synced. Caregiver dose actions remain subject to server permissions.'
                          : 'Guest access is read-only and limited to explicitly delegated profiles.',
                      style: const TextStyle(color: AppPalette.ink, fontSize: 11, height: 1.4),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 14),
            const Text(
              'Profile names and medication data will appear here in the next real-data sync slice; this screen intentionally does not invent household records.',
              style: TextStyle(color: AppPalette.muted, fontSize: 10, height: 1.4),
            ),
          ],
        ),
      ),
    );
  }
}

class _NoProfileAccessPage extends StatelessWidget {
  const _NoProfileAccessPage({required this.session});

  final AuthSession session;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const DoseHearthLogo(compact: true)),
      body: Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              const Icon(Icons.lock_person_outlined, color: AppPalette.orange, size: 44),
              const SizedBox(height: 14),
              const Text(
                'No medication profile is assigned',
                textAlign: TextAlign.center,
                style: TextStyle(
                  color: AppPalette.ink,
                  fontSize: 20,
                  fontWeight: FontWeight.w900,
                ),
              ),
              const SizedBox(height: 8),
              Text(
                '${session.displayName} can sign in, but the server returned no accessible profile. Ask a household manager to link or delegate the correct profile.',
                textAlign: TextAlign.center,
                style: const TextStyle(color: AppPalette.muted, fontSize: 11, height: 1.4),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _InlineMessage extends StatelessWidget {
  const _InlineMessage(this.message);

  final String message;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: AppPalette.orangeSoft,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Text(
        message,
        style: const TextStyle(color: AppPalette.ink, fontSize: 10, height: 1.35),
      ),
    );
  }
}
