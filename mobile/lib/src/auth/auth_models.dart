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
  const ProfileScope({
    required this.mode,
    required this.profileIds,
    this.capabilities = const <ProfileCapability>[],
  });

  factory ProfileScope.fromJson(Map<String, Object?> json) {
    final Object? rawIds = json['profile_ids'];
    final Object? rawCapabilities = json['capabilities'];
    return ProfileScope(
      mode: ProfileScopeModeWire.parse(json['mode']?.toString() ?? 'none'),
      profileIds: rawIds is List<Object?>
          ? List<String>.unmodifiable(rawIds.map((Object? id) => id.toString()))
          : const <String>[],
      capabilities: rawCapabilities is List<Object?>
          ? List<ProfileCapability>.unmodifiable(
              rawCapabilities.whereType<Map<Object?, Object?>>().map(
                    (Map<Object?, Object?> row) => ProfileCapability.fromJson(
                      Map<String, Object?>.from(row),
                    ),
                  ),
            )
          : const <ProfileCapability>[],
    );
  }

  final ProfileScopeMode mode;
  final List<String> profileIds;
  final List<ProfileCapability> capabilities;

  bool get householdWide => mode == ProfileScopeMode.household;

  Set<String> get profileIdSet => Set<String>.unmodifiable(profileIds);

  bool includesScope(ProfileScope previous) {
    if (householdWide) return true;
    if (previous.householdWide || !profileIdSet.containsAll(previous.profileIdSet)) return false;
    return previous.capabilities.every((ProfileCapability old) => capabilities.any(
      (ProfileCapability next) => next.profileId == old.profileId &&
          next.actions.toSet().containsAll(old.actions) &&
          next.recordCategories.toSet().containsAll(old.recordCategories) &&
          (next.expiresAt == null || (old.expiresAt != null &&
              !next.expiresAt!.isBefore(old.expiresAt!))),
    ));
  }

  /// Stable authorization material used to detect capability-only revocation.
  /// A profile may remain visible while permission to log a dose or read its
  /// documents is removed; that transition must invalidate offline data too.
  String get capabilityFingerprint {
    final List<String> rows = capabilities
        .map((ProfileCapability capability) => jsonEncode(capability.toJson()))
        .toList()
      ..sort();
    return jsonEncode(rows);
  }

  bool allows(String profileId, String action, String recordCategory) {
    if (householdWide) return true;
    return capabilities.any(
      (ProfileCapability capability) =>
          capability.profileId == profileId &&
          capability.actions.contains(action) &&
          capability.recordCategories.contains(recordCategory) &&
          (capability.expiresAt == null ||
              capability.expiresAt!.isAfter(DateTime.now().toUtc())),
    );
  }

  bool allowsAny(String action, String recordCategory) {
    if (householdWide) return true;
    return capabilities.any(
      (ProfileCapability capability) =>
          capability.actions.contains(action) &&
          capability.recordCategories.contains(recordCategory) &&
          (capability.expiresAt == null ||
              capability.expiresAt!.isAfter(DateTime.now().toUtc())),
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
        'mode': mode.wireName,
        'profile_ids': profileIds,
        'capabilities': capabilities
            .map((ProfileCapability capability) => capability.toJson())
            .toList(growable: false),
      };
}

class ProfileCapability {
  const ProfileCapability({
    required this.profileId,
    required this.actions,
    required this.recordCategories,
    this.expiresAt,
  });

  factory ProfileCapability.fromJson(Map<String, Object?> json) {
    List<String> strings(Object? value) => value is List<Object?>
        ? List<String>.unmodifiable(value.map((Object? item) => item.toString()))
        : const <String>[];

    final String? rawExpiry = json['expires_at']?.toString();
    return ProfileCapability(
      profileId: json['profile_id']?.toString() ?? '',
      actions: strings(json['actions']),
      recordCategories: strings(json['record_categories']),
      expiresAt: rawExpiry == null || rawExpiry.isEmpty
          ? null
          : DateTime.parse(rawExpiry).toUtc(),
    );
  }

  final String profileId;
  final List<String> actions;
  final List<String> recordCategories;
  final DateTime? expiresAt;

  Map<String, Object?> toJson() => <String, Object?>{
        'profile_id': profileId,
        'actions': List<String>.of(actions)..sort(),
        'record_categories': List<String>.of(recordCategories)..sort(),
        'expires_at': expiresAt?.toUtc().toIso8601String(),
      };
}

class AuthSession {
  const AuthSession({
    required this.serverUrl,
    required this.accessToken,
    required this.expiresAt,
    required this.accountId,
    required this.householdId,
    this.householdSlug = '',
    required this.loginName,
    required this.displayName,
    required this.role,
    required this.passwordResetRequired,
    required this.profileScope,
  });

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
      householdSlug: json['household_slug']?.toString() ?? '',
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
      householdSlug: json['household_slug']?.toString() ?? '',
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

  final String serverUrl;
  final String accessToken;
  final DateTime expiresAt;
  final String accountId;
  final String householdId;
  final String householdSlug;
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
      householdSlug: principal.householdSlug,
      loginName: principal.loginName,
      displayName: principal.displayName,
      role: principal.role,
      passwordResetRequired: principal.passwordResetRequired,
      profileScope: principal.profileScope,
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
        'server_url': serverUrl,
        'access_token': accessToken,
        'expires_at': expiresAt.toUtc().toIso8601String(),
        'account_id': accountId,
        'household_id': householdId,
        'household_slug': householdSlug,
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
    this.householdSlug = '',
    required this.loginName,
    required this.displayName,
    required this.role,
    required this.passwordResetRequired,
    required this.profileScope,
  });

  factory PrincipalSnapshot.fromJson(Map<String, Object?> json) {
    return PrincipalSnapshot(
      accountId: json['account_id']!.toString(),
      householdId: json['household_id']!.toString(),
      householdSlug: json['household_slug']?.toString() ?? '',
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

  final String accountId;
  final String householdId;
  final String householdSlug;
  final String loginName;
  final String displayName;
  final String role;
  final bool passwordResetRequired;
  final ProfileScope profileScope;
}
