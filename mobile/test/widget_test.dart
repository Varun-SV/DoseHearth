import 'package:dosehearth_mobile/main.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('overview labels the build and uses synthetic records', (WidgetTester tester) async {
    await tester.pumpWidget(const DoseHearthApp());

    expect(find.text('DoseHearth'), findsOneWidget);
    expect(find.textContaining('synthetic records only'), findsOneWidget);
    expect(find.byIcon(Icons.medication_outlined), findsWidgets);
  });
}
