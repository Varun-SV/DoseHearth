import 'package:flutter_test/flutter_test.dart';
import 'package:dosehearth_mobile/src/domain/dose_event.dart';
import 'package:dosehearth_mobile/src/sync/offline_outbox.dart';

void main() {
  DoseEvent event({required String id, required int sequence}) => DoseEvent(
        eventId: id,
        deviceId: 'device-a',
        deviceSequence: sequence,
        occurrenceId: 'occurrence-a',
        resolution: DoseResolution.taken,
        occurredAt: DateTime.utc(2026, 8, 1, 12),
      );

  test('outbox orders events and acknowledges them by event ID', () {
    final OfflineOutbox outbox = OfflineOutbox()
      ..append(event(id: 'later', sequence: 2))
      ..append(event(id: 'earlier', sequence: 1));

    expect(outbox.pending.map((DoseEvent item) => item.eventId), <String>['earlier', 'later']);
    outbox.acknowledge(<String>['earlier']);
    expect(outbox.pending.single.eventId, 'later');
  });

  test('duplicate device sequence is rejected', () {
    final OfflineOutbox outbox = OfflineOutbox()..append(event(id: 'first', sequence: 1));
    expect(
      () => outbox.append(event(id: 'duplicate', sequence: 1)),
      throwsA(isA<DuplicateOutboxEvent>()),
    );
  });

  test('only taken consumes inventory by default', () {
    expect(DoseResolution.taken.consumesInventory, isTrue);
    expect(DoseResolution.snoozed.consumesInventory, isFalse);
    expect(DoseResolution.skipped.consumesInventory, isFalse);
  });
}
