import 'package:dosehearth_mobile/src/data/models/core_models.dart';
import 'package:dosehearth_mobile/src/data/models/schedule_models.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('only due and overdue scheduled doses can be snoozed', () {
    MobileScheduledDose dose(String status) => MobileScheduledDose(
          occurrenceId: 'occurrence-1',
          regimenId: 'regimen-1',
          profileId: 'profile-1',
          profileName: 'Member',
          medicationId: 'medication-1',
          medicationWording: 'Medicine',
          scheduledAt: DateTime.utc(2026, 9, 27),
          doseQuantity: 1,
          doseUnit: 'tablet',
          status: status,
        );

    expect(dose('upcoming').canSnooze, isFalse);
    expect(dose('due').canSnooze, isTrue);
    expect(dose('overdue').canSnooze, isTrue);
    expect(dose('missed').canSnooze, isFalse);
  });

  test(
    'PRN recording requires an active regimen inside its effective period',
    () {
      final DateTime starts = DateTime.utc(2026, 9, 27, 8);
      final DateTime ends = DateTime.utc(2026, 9, 27, 20);
      final MobileRegimen regimen = MobileRegimen(
        id: 'regimen-1',
        profileId: 'profile-1',
        medicationId: 'medication-1',
        medicationWording: 'Medicine',
        status: 'active',
        scheduleRule: const <String, Object?>{'kind': 'prn'},
        doseQuantity: 1,
        doseUnit: 'tablet',
        homeTimezone: 'UTC',
        timezoneBehavior: 'home',
        allowedActions: const <String>['taken'],
        startAt: starts,
        endAt: ends,
      );

      expect(regimen.canRecordPrnAt(starts), isTrue);
      expect(regimen.canRecordPrnAt(ends), isFalse);
      expect(
        regimen.canRecordPrnAt(starts.subtract(const Duration(seconds: 1))),
        isFalse,
      );
      expect(regimen.canRecordPrnAt(DateTime.utc(2026, 9, 27, 12)), isTrue);
    },
  );
}
