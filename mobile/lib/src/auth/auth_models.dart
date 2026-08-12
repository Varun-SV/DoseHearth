import 'dart:convert';

enum ProfileScopeMode { household, self, delegated, none }

extension ProfileScopeModeWire on ProfileScopeMode {
  String get wireName => name;

  static ProfileScopeMode parse(String value) {
    return ProfileScopeMode.values.firstWhere(
      (ProfileScopeMode item) => item.wireName == value,
      orElse: () => ProfileScopeMode.none,
    );
  }
}

class ProfileScope {
  const ProfileScope({required this.mode, required this.profileIds});

  final ProfileScopeMode mode;
  final List<String> profileIds;

  bool get householdWide => mode == ProfileScopeMode.household;

  Set<String> get profileIdSet => Set<String>.unmodifiable(profileIds);

  factory ProfileScope.fromJson(Map<String, Object?> json) {
    final Object? rawIds = json['profile_ids'];
    return ProfileScope(
      mode: ProfileScopeModeWire.parse(json['mode']?.toString() ?? 'none'),
      profileIds: rawIds is List<Object?>
          ? List<String>.unmodifiable(rawIds.map((Object? id) => id.toString()))
          : const <String>[],
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
        'mode': mode.wireName,
        'profile_ids': profileIds,
      };
}

class AuthSession {
  const AuthSession({
    required this.serverUrl,
    required this.accessToken,
    required this.expiresAt,
    required this.accountId,
    required this.householdId,
    required this.loginName,
    required this.displayName,
    required this.role,
    required this.passwordResetRequired,
    required this.profileScope,
  });

  final String serverUrl;
  final String accessToken;
  final DateTime expiresAt;
  final String accountId;
  final String householdId;
  final String loginName;
  final String displayName;
  final String role;
  final bool passwordResetRequired;
  final ProfileScope profileScope;

  bool get isExpired => !expiresAt.toUtc().isAfter(DateTime.now().toUtc());

  AuthSession withPrincipal(PrincipalSnapshot principal) {
    return AuthSession(
      serverUrl: serverUrl,
      accessToken: accessToken,
      expiresAt: expiresAt,
      accountId: principal.accountId,
      householdId: principal.householdId,
      loginName: principal.loginName,
      displayName: principal.displayName,
      role: principal.role,
      passwordResetRequired: principal.passwordResetRequired,
      profileScope: principal.profileScope,
    );
  }

  factory AuthSession.fromLoginJson({
    required String serverUrl,
    required String loginName,
    required Map<String, Object?> json,
  }) {
    return AuthSession(
      serverUrl: serverUrl,
      accessToken: json['access_token']?.toString() ?? '',
      expiresAt: DateTime.parse(json['expires_at']!.toString()).toUtc(),
      accountId: json['account_id']!.toString(),
      householdId: json['household_id']!.toString(),
      loginName: loginName,
      displayName: json['display_name']?.toString() ?? loginName,
      role: json['role']?.toString() ?? 'unknown',
      passwordResetRequired: json['password_reset_required'] == true,
      profileScope: ProfileScope.fromJson(
        Map<String, Object?>.from(
          json['profile_scope'] as Map? ?? const <String, Object?>{},
        ),
      ),
    );
  }

  factory AuthSession.fromJson(Map<String, Object?> json) {
    return AuthSession(
      serverUrl: json['server_url']!.toString(),
      accessToken: json['access_token']!.toString(),
      expiresAt: DateTime.parse(json['expires_at']!.toString()).toUtc(),
      accountId: json['account_id']!.toString(),
      householdId: json['household_id']!.toString(),
      loginName: json['login_name']?.toString() ?? '',
      displayName: json['display_name']?.toString() ?? '',
      role: json['role']?.toString() ?? 'unknown',
      passwordResetRequired: json['password_reset_required'] == true,
      profileScope: ProfileScope.fromJson(
        Map<String, Object?>.from(
          json['profile_scope'] as Map? ?? const <String, Object?>{},
        ),
      ),
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
        'server_url': serverUrl,
        'access_token': accessToken,
        'expires_at': expiresAt.toUtc().toIso8601String(),
        'account_id': accountId,
        'household_id': householdId,
        'login_name': loginName,
        'display_name': displayName,
        'role': role,
        'password_reset_required': passwordResetRequired,
        'profile_scope': profileScope.toJson(),
      };

  String encode() => jsonEncode(toJson());

  static AuthSession decode(String value) => AuthSession.fromJson(
        Map<String, Object?>.from(jsonDecode(value) as Map),
      );
}

class PrincipalSnapshot {
  const PrincipalSnapshot({
    required this.accountId,
    required this.householdId,
    required this.loginName,
    required this.displayName,
    required this.role,
    required this.passwordResetRequired,
    required this.profileScope,
  });

  final String accountId;
  final String householdId;
  final String loginName;
  final String displayName;
  final String role;
  final bool passwordResetRequired;
  final ProfileScope profileScope;

  factory PrincipalSnapshot.fromJson(Map<String, Object?> json) {
    return PrincipalSnapshot(
      accountId: json['account_id']!.toString(),
      householdId: json['household_id']!.toString(),
      loginName: json['login_name']?.toString() ?? '',
      displayName: json['display_name']?.toString() ?? '',
      role: json['role']?.toString() ?? 'unknown',
      passwordResetRequired: json['password_reset_required'] == true,
      profileScope: ProfileScope.fromJson(
        Map<String, Object?>.from(
          json['profile_scope'] as Map? ?? const <String, Object?>{},
        ),
      ),
    );
  }
}
