// Administrative records returned by the user's self-hosted DoseHearth server.
// These models display stored data only; they do not calculate or recommend treatment.
import 'model_parsing.dart';
import 'schedule_models.dart';

class MobileProfile {
  const MobileProfile({required this.id, required this.displayName, required this.profileType, this.timezone, this.locale, this.archivedAt});
  factory MobileProfile.fromJson(Map<String, Object?> json) => MobileProfile(id: requiredText(json, 'id'), displayName: requiredText(json, 'display_name'), profileType: requiredText(json, 'profile_type'), timezone: json['timezone']?.toString(), locale: json['locale']?.toString(), archivedAt: optionalDate(json['archived_at']));
  final String id;
  final String displayName;
  final String profileType;
  final String? timezone;
  final String? locale;
  final DateTime? archivedAt;
  bool get isPet => profileType == 'pet';
  bool get isArchived => archivedAt != null;
  Map<String, Object?> toJson() => <String, Object?>{'id': id, 'display_name': displayName, 'profile_type': profileType, 'timezone': timezone, 'locale': locale, if (archivedAt != null) 'archived_at': archivedAt!.toUtc().toIso8601String()};
}

class MobileMedication {
  const MobileMedication({required this.id, required this.exactWording, required this.canonicalUnit, this.activeIngredient, this.strengthValue, this.strengthUnit, this.doseForm});
  factory MobileMedication.fromJson(Map<String, Object?> json) => MobileMedication(id: requiredText(json, 'id'), exactWording: requiredText(json, 'exact_wording'), canonicalUnit: requiredText(json, 'canonical_unit'), activeIngredient: json['active_ingredient']?.toString(), strengthValue: optionalDouble(json['strength_value']), strengthUnit: json['strength_unit']?.toString(), doseForm: json['dose_form']?.toString());
  final String id;
  final String exactWording;
  final String canonicalUnit;
  final String? activeIngredient;
  final double? strengthValue;
  final String? strengthUnit;
  final String? doseForm;
  Map<String, Object?> toJson() => <String, Object?>{'id': id, 'exact_wording': exactWording, 'canonical_unit': canonicalUnit, 'active_ingredient': activeIngredient, 'strength_value': strengthValue, 'strength_unit': strengthUnit, 'dose_form': doseForm};
}

class MobileRegimen {
  const MobileRegimen({
    required this.id,
    required this.profileId,
    required this.medicationId,
    required this.medicationWording,
    required this.status,
    required this.scheduleRule,
    required this.doseQuantity,
    required this.doseUnit,
    required this.homeTimezone,
    required this.timezoneBehavior,
    this.travelContextUnresolved = false,
    this.allowedActions,
    this.schedule = const <String, Object?>{},
    this.reminderPolicy = const MobileReminderPolicy(),
    this.instructionsAsWritten,
    this.startAt,
    this.endAt,
    this.stoppedAt,
  });

  factory MobileRegimen.fromJson(Map<String, Object?> json) {
    final Object? rawSchedule = json['schedule'];
    final Object? rawPolicy = json['reminder_policy'];
    return MobileRegimen(
      id: requiredText(json, 'id'),
      profileId: requiredText(json, 'profile_id'),
      medicationId: requiredText(json, 'medication_id'),
      medicationWording: requiredText(json, 'medication_wording'),
      status: requiredText(json, 'status'),
      scheduleRule: requiredObjectMap(json, 'schedule_rule'),
      schedule: rawSchedule is Map<Object?, Object?>
          ? Map<String, Object?>.from(rawSchedule)
          : const <String, Object?>{},
      doseQuantity: requiredDouble(json, 'dose_quantity'),
      doseUnit: requiredText(json, 'dose_unit'),
      homeTimezone: requiredText(json, 'home_timezone'),
      timezoneBehavior: requiredText(json, 'timezone_behavior'),
      // Absent on a cached snapshot written before this field existed, and
      // on an older server; false is the safe default -- it means "do not
      // claim a travel timezone is missing", never a silently wrong time.
      travelContextUnresolved: json['travel_context_unresolved'] == true,
      allowedActions: (json['allowed_actions'] as List<Object?>?)?.whereType<String>().toList(),
      reminderPolicy: rawPolicy is Map<Object?, Object?>
          ? MobileReminderPolicy.fromJson(Map<String, Object?>.from(rawPolicy))
          : const MobileReminderPolicy(),
      instructionsAsWritten: json['instructions_as_written']?.toString(),
      startAt: requiredDate(json, 'start_at'),
      endAt: optionalDate(json['end_at']),
      stoppedAt: optionalDate(json['stopped_at']),
    );
  }
  final String id;
  final String profileId;
  final String medicationId;
  final String medicationWording;
  final String status;
  final Map<String, Object?> scheduleRule;
  final Map<String, Object?> schedule;
  final double doseQuantity;
  final String doseUnit;
  final String homeTimezone;
  final String timezoneBehavior;

  /// The server's explicit statement that this active travel_local regimen
  /// has no verified travel context covering right now. Never inferred from
  /// an empty occurrence list: a PRN-only or not-yet-due rule also produces
  /// no occurrences and needs no travel context at all.
  final bool travelContextUnresolved;
  final List<String>? allowedActions;

  bool allowsDoseAction(String action) => allowedActions?.contains(action) ?? true;
  final MobileReminderPolicy reminderPolicy;
  final String? instructionsAsWritten;
  final DateTime? startAt;
  final DateTime? endAt;
  final DateTime? stoppedAt;

  bool canRecordPrnAt(DateTime instant) {
    final DateTime moment = instant.toUtc();
    final DateTime? starts = startAt?.toUtc();
    return status == 'active' &&
        allowsDoseAction('taken') &&
        starts != null &&
        !moment.isBefore(starts) &&
        (endAt == null || moment.isBefore(endAt!.toUtc())) &&
        (stoppedAt == null || moment.isBefore(stoppedAt!.toUtc()));
  }

  Map<String, Object?>? get firstPrnRule {
    final List<Map<String, Object?>> rules = prnRules;
    return rules.isNotEmpty ? rules.first : null;
  }

  /// Every PRN rule on this regimen, in schedule order. A caller recording
  /// an as-needed dose must let the person pick among these when there is
  /// more than one: silently defaulting to the first would record the
  /// wrong rule's dose variant and apply the wrong rule's limits whenever
  /// the person actually meant a different one.
  List<Map<String, Object?>> get prnRules {
    final Object? rawRules = schedule['rules'];
    if (rawRules is List<Object?>) {
      return <Map<String, Object?>>[
        for (final Object? raw in rawRules)
          if (raw is Map<Object?, Object?> && raw['kind'] == 'prn')
            Map<String, Object?>.from(raw),
      ];
    }
    return scheduleRule['kind'] == 'prn'
        ? <Map<String, Object?>>[scheduleRule]
        : const <Map<String, Object?>>[];
  }

  /// The dose variant's label for a PRN rule's `dose_variant_id`, or a
  /// generic fallback when the schedule has no matching variant entry.
  String prnRuleLabel(Map<String, Object?> rule) {
    final Object? variantId = rule['dose_variant_id'];
    final Object? rawVariants = schedule['dose_variants'];
    if (variantId != null && rawVariants is List<Object?>) {
      for (final Object? raw in rawVariants) {
        if (raw is Map<Object?, Object?> &&
            raw['variant_id']?.toString() == variantId.toString()) {
          final String? label = raw['label']?.toString();
          if (label != null && label.isNotEmpty) return label;
        }
      }
    }
    return 'As-needed dose';
  }

  String get scheduleSummary {
    final String behavior = timezoneBehavior.replaceAll('_', ' ');
    final Object? rawRules = schedule['rules'];
    final List<Map<String, Object?>> rules = rawRules is List<Object?>
        ? rawRules
            .whereType<Map<Object?, Object?>>()
            .map(Map<String, Object?>.from)
            .toList(growable: false)
        : <Map<String, Object?>>[scheduleRule];
    final List<String> descriptions = rules
        .map(_describeScheduleRule)
        .where((String item) => item.isNotEmpty)
        .toList(growable: false);
    final String rulesText = descriptions.isEmpty
        ? 'Scheduled'
        : descriptions.join(' + ');
    return '$rulesText · $homeTimezone · $behavior';
  }

  Map<String, Object?> toJson() => <String, Object?>{
        'id': id,
        'profile_id': profileId,
        'medication_id': medicationId,
        'medication_wording': medicationWording,
        'status': status,
        'schedule_rule': scheduleRule,
        'schedule': schedule,
        'dose_quantity': doseQuantity,
        'dose_unit': doseUnit,
        'home_timezone': homeTimezone,
        'timezone_behavior': timezoneBehavior,
        'travel_context_unresolved': travelContextUnresolved,
        'allowed_actions': allowedActions,
        'reminder_policy': reminderPolicy.toJson(),
        'instructions_as_written': instructionsAsWritten,
        'start_at': startAt?.toUtc().toIso8601String(),
        'end_at': endAt?.toUtc().toIso8601String(),
        'stopped_at': stoppedAt?.toUtc().toIso8601String(),
      };
}

String _describeScheduleRule(Map<String, Object?> rule) {
  final String kind = rule['kind']?.toString() ?? 'schedule';
  if (kind == 'fixed' || kind == 'calendar') {
    final Object? rawTimes = rule['local_times'];
    final List<String> times = rawTimes is List<Object?>
        ? rawTimes
            .map((Object? item) => item.toString())
            .toList(growable: false)
        : const <String>[];
    final Map<String, Object?> recurrence =
        rule['recurrence'] is Map<Object?, Object?>
            ? Map<String, Object?>.from(
                rule['recurrence']! as Map<Object?, Object?>,
              )
            : rule;
    final String recurrenceText = _describeRecurrence(recurrence);
    final String timeText =
        times.isEmpty ? 'unspecified times' : times.join(', ');
    final String ambiguity =
        rule['ambiguous_time_policy']?.toString() ?? 'earlier';
    final int included = _listLength(rule['included_dates']);
    final int excluded = _listLength(rule['excluded_dates']);
    final String exceptions = included == 0 && excluded == 0
        ? ''
        : ' · $included added / $excluded excluded dates';
    return '$recurrenceText at $timeText$exceptions · DST overlap: $ambiguity';
  }
  if (kind == 'relative') {
    final Map<String, Object?> recurrence =
        rule['recurrence'] is Map<Object?, Object?>
            ? Map<String, Object?>.from(
                rule['recurrence']! as Map<Object?, Object?>,
              )
            : const <String, Object?>{};
    final int offset =
        int.tryParse(rule['offset_minutes']?.toString() ?? '') ?? 0;
    final String relative = offset == 0
        ? 'at routine time'
        : offset < 0
            ? '${offset.abs()} min before routine'
            : '$offset min after routine';
    return '${_describeRecurrence(recurrence)} · $relative';
  }
  if (kind == 'interval' || kind == 'elapsed_interval') {
    final double? minutes = kind == 'interval'
        ? optionalDouble(rule['every_hours']) == null
            ? null
            : optionalDouble(rule['every_hours'])! * 60
        : optionalDouble(rule['every_minutes']);
    final String interval = minutes == null
        ? 'Elapsed interval'
        : minutes % 60 == 0
            ? 'Every ${formatNumber(minutes / 60)} elapsed hours'
            : 'Every ${formatNumber(minutes)} elapsed minutes';
    final String anchor = rule['anchor_utc']?.toString().trim() ?? '';
    return '$interval${anchor.isEmpty ? '' : ' from $anchor'}';
  }
  if (kind == 'prn') {
    final String maxDoses = rule['max_doses']?.toString() ?? '?';
    final double? window = optionalDouble(rule['rolling_window_hours']);
    final double? minimum = optionalDouble(rule['minimum_interval_hours']);
    final String windowText =
        window == null ? '? hours' : '${formatNumber(window)} hours';
    final String minimumText = minimum == null
        ? 'no minimum interval recorded'
        : 'minimum interval ${formatNumber(minimum)} hours';
    return 'As needed · max $maxDoses doses per $windowText · $minimumText';
  }
  return 'Scheduled';
}

String _describeRecurrence(Map<String, Object?> recurrence) {
  final String kind = recurrence['kind']?.toString() ?? 'daily';
  final int interval =
      int.tryParse(recurrence['interval']?.toString() ?? '') ?? 1;
  if (kind == 'weekly' || recurrence.containsKey('weekdays')) {
    final Object? rawWeekdays = recurrence['weekdays'];
    final List<int> weekdays = rawWeekdays is List<Object?>
        ? rawWeekdays
            .map((Object? item) => int.tryParse(item.toString()))
            .whereType<int>()
            .toList(growable: false)
        : List<int>.generate(7, (int index) => index);
    final List<String> dayNames = <String>[
      for (final int day in weekdays)
        if (day >= 0 && day < _weekdayNames.length) _weekdayNames[day],
    ];
    if (dayNames.length == 7 && interval == 1) return 'Daily';
    final String cadence = interval == 1 ? '' : ' every $interval weeks';
    return '${dayNames.join(', ')}$cadence';
  }
  if (kind == 'daily') {
    return interval == 1 ? 'Daily' : 'Every $interval calendar days';
  }
  if (kind == 'specific_dates') {
    final Object? rawDates = recurrence['specific_dates'];
    final List<String> dates = rawDates is List<Object?>
        ? rawDates
            .map((Object? item) => item.toString())
            .toList(growable: false)
        : const <String>[];
    return dates.length <= 4
        ? 'Specific dates: ${dates.join(', ')}'
        : '${dates.length} specific dates';
  }
  if (kind == 'cycle') {
    final String onDays = recurrence['on_days']?.toString() ?? '?';
    final String offDays = recurrence['off_days']?.toString() ?? '?';
    return '$onDays days on / $offDays days off';
  }
  return 'Calendar schedule';
}

int _listLength(Object? value) => value is List<Object?> ? value.length : 0;

const List<String> _weekdayNames = <String>[
  'Mon',
  'Tue',
  'Wed',
  'Thu',
  'Fri',
  'Sat',
  'Sun',
];
