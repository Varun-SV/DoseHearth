import 'dart:typed_data';

import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:dosehearth_mobile/src/data/mobile_models.dart';
import 'package:dosehearth_mobile/src/documents/mobile_document_capture.dart';
import 'package:dosehearth_mobile/src/presentation/document_capture_dialog.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _Capture extends Fake implements MobileDocumentCapture {
  @override
  Future<CapturedMobileDocument?> recoverInterruptedImageSelection() async =>
      null;

  @override
  Future<CapturedMobileDocument?> chooseImage() async => CapturedMobileDocument(
        bytes: Uint8List.fromList(<int>[1, 2]),
        filename: 'scan.png',
        mediaType: 'image/png',
        localPath: 'fixture.png',
      );

  @override
  Future<String> recognizeText(
    CapturedMobileDocument document,
    MobileOcrScript script,
  ) async =>
      'Synthetic OCR';
}

class _Documents extends Fake implements DoseHearthDocumentApi {
  int uploads = 0;
  int probes = 0;
  int scans = 0;
  int proposals = 0;

  @override
  Future<String> addOnDeviceOcrProposal(
    String accessToken, {
    required String documentId,
    required String text,
    required String script,
  }) async {
    proposals++;
    expect(text, 'Synthetic OCR');
    return 'proposal';
  }

  @override
  Future<Map<String, Object?>> scanSettings(String accessToken) async {
    probes++;
    return <String, Object?>{
      'provider_allowed': true,
      'configured': true,
      'base_url': 'http://localhost:11434/v1',
      'vision_model': 'image-reader',
      'updated_at': 'time',
    };
  }

  @override
  Future<MobileDocumentRecord> uploadDocument(
    String accessToken, {
    required String profileId,
    required String documentType,
    required String filename,
    required String mediaType,
    required Uint8List bytes,
    String? locale,
  }) async {
    uploads++;
    return MobileDocumentRecord(
      id: 'doc',
      profileId: profileId,
      documentType: documentType,
      status: 'uploaded',
      originalFilename: filename,
      mediaType: mediaType,
      sha256: 'test',
      sizeBytes: 2,
      createdAt: DateTime.utc(2026),
    );
  }

  @override
  Future<String?> scanDocument(
    String accessToken, {
    required String documentId,
    required String task,
    required String settingsUpdatedAt,
    String? sourceFieldId,
  }) async {
    scans++;
    if (scans == 1) throw StateError('model offline');
    return null;
  }
}

void main() {
  for (final bool manager in <bool>[true, false]) {
    testWidgets(
        'document capture, manager=$manager, never retries the original',
        (WidgetTester tester) async {
      final _Documents api = _Documents();
      await tester.pumpWidget(MaterialApp(
          home: Scaffold(
              body: Builder(
        builder: (BuildContext context) => TextButton(
            onPressed: () {
              showDialog<void>(
                  context: context,
                  builder: (_) => MobileDocumentCaptureDialog(
                        api: api,
                        accessToken: 'test',
                        canManage: manager,
                        capture: _Capture(),
                        profiles: const <MobileProfile>[
                          MobileProfile(
                              id: 'p',
                              displayName: 'Test',
                              profileType: 'adult')
                        ],
                      ));
            },
            child: const Text('Open')),
      ))));
      await tester.tap(find.text('Open'));
      await tester.pumpAndSettle();
      await tester
          .ensureVisible(find.byKey(const Key('choose-document-image')));
      await tester.tap(find.byKey(const Key('choose-document-image')));
      await tester.pumpAndSettle();
      expect(api.probes, manager ? 1 : 0);
      expect(api.scans, 0);
      expect(find.byKey(const Key('document-ocr-proposal')),
          manager ? findsOneWidget : findsNothing);
      if (manager) {
        final Finder select = find.byKey(const Key('document-server-scan'));
        await tester.ensureVisible(select);
        await tester.pumpAndSettle();
        await tester.tap(select);
        await tester.pumpAndSettle();
        await tester.tap(find.textContaining('image-reader').last);
        await tester.pumpAndSettle();
        expect(
            find.textContaining('http://localhost:11434/v1'), findsOneWidget);
        final Finder choose = find.byKey(const Key('choose-document-image'));
        await tester.ensureVisible(choose);
        await tester.pumpAndSettle();
        await tester.tap(choose);
        await tester.pumpAndSettle();
        await tester.ensureVisible(select);
        await tester.pumpAndSettle();
        expect(tester.state<FormFieldState<String>>(select).value, 'none');
        expect(find.textContaining('http://localhost:11434/v1'), findsNothing);
        await tester.tap(select);
        await tester.pumpAndSettle();
        await tester.tap(find.textContaining('image-reader').last);
        await tester.pumpAndSettle();
      } else {
        expect(find.byKey(const Key('document-server-scan')), findsNothing);
      }
      await tester.tap(find.byKey(const Key('upload-captured-document')));
      await tester.pumpAndSettle();
      if (manager) {
        expect(find.textContaining('model offline'), findsOneWidget);
        await tester.tap(find.text('Retry scan'));
        await tester.pumpAndSettle();
      }
      expect(api.uploads, 1);
      expect(api.proposals, manager ? 1 : 0);
      expect(api.scans, manager ? 2 : 0);
      expect(find.byType(MobileDocumentCaptureDialog), findsNothing);
    });
  }
}
