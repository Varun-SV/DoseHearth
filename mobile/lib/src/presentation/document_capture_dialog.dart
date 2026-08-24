import 'package:flutter/material.dart';

import '../data/mobile_api.dart';
import '../data/mobile_models.dart';
import '../documents/mobile_document_capture.dart';
import 'ui.dart';

class MobileDocumentCaptureDialog extends StatefulWidget {
  const MobileDocumentCaptureDialog({
    super.key,
    required this.api,
    required this.accessToken,
    required this.profiles,
    this.capture,
  });

  final DoseHearthDocumentApi api;
  final String accessToken;
  final List<MobileProfile> profiles;
  final MobileDocumentCapture? capture;

  @override
  State<MobileDocumentCaptureDialog> createState() =>
      _MobileDocumentCaptureDialogState();
}

class _MobileDocumentCaptureDialogState
    extends State<MobileDocumentCaptureDialog> {
  late final MobileDocumentCapture _capture;
  late final TextEditingController _localeController;
  late final TextEditingController _ocrController;
  late String _profileId;
  String _documentType = 'prescription';
  MobileOcrScript _script = MobileOcrScript.latin;
  CapturedMobileDocument? _document;
  String? _storedDocumentId;
  bool _working = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _capture = widget.capture ?? MobileDocumentCapture();
    _localeController = TextEditingController();
    _ocrController = TextEditingController();
    _profileId = widget.profiles.first.id;
    WidgetsBinding.instance.addPostFrameCallback((_) => _recoverInterrupted());
  }

  @override
  void dispose() {
    _localeController.dispose();
    _ocrController.dispose();
    super.dispose();
  }

  Future<void> _recoverInterrupted() async {
    try {
      final CapturedMobileDocument? recovered =
          await _capture.recoverInterruptedImageSelection();
      if (recovered != null) await _accept(recovered);
    } on Object catch (caught) {
      if (mounted) setState(() => _error = caught.toString());
    }
  }

  Future<void> _select(
    Future<CapturedMobileDocument?> Function() operation,
  ) async {
    setState(() {
      _working = true;
      _error = null;
    });
    try {
      final CapturedMobileDocument? selected = await operation();
      if (selected != null) await _accept(selected);
    } on Object catch (caught) {
      if (mounted) setState(() => _error = caught.toString());
    } finally {
      if (mounted) setState(() => _working = false);
    }
  }

  Future<void> _accept(CapturedMobileDocument document) async {
    if (!mounted) return;
    setState(() {
      _document = document;
      _storedDocumentId = null;
      _ocrController.clear();
    });
    if (document.supportsOnDeviceOcr) await _recognize();
  }

  Future<void> _recognize() async {
    final CapturedMobileDocument? document = _document;
    if (document == null || !document.supportsOnDeviceOcr) return;
    setState(() {
      _working = true;
      _error = null;
    });
    try {
      final String text = await _capture.recognizeText(document, _script);
      if (mounted) {
        _ocrController.text = text;
        setState(() {});
      }
    } on Object catch (caught) {
      if (mounted) {
        setState(() {
          _error = 'On-device OCR could not read this image. '
              'You can still upload the original or try another script. '
              '${caught.toString()}';
        });
      }
    } finally {
      if (mounted) setState(() => _working = false);
    }
  }

  Future<void> _upload() async {
    final CapturedMobileDocument? document = _document;
    if (document == null) return;
    setState(() {
      _working = true;
      _error = null;
    });
    try {
      String? documentId = _storedDocumentId;
      if (documentId == null) {
        final MobileDocumentRecord stored = await widget.api.uploadDocument(
          widget.accessToken,
          profileId: _profileId,
          documentType: _documentType,
          filename: document.filename,
          mediaType: document.mediaType,
          bytes: document.bytes,
          locale: _localeController.text.trim(),
        );
        documentId = stored.id;
        _storedDocumentId = stored.id;
      }
      final String proposal = _ocrController.text.trim();
      if (proposal.isNotEmpty) {
        await widget.api.addOnDeviceOcrProposal(
          widget.accessToken,
          documentId: documentId,
          text: proposal,
          script: _script.label,
        );
      }
      if (mounted) {
        Navigator.of(context).pop(
          proposal.isEmpty
              ? 'Encrypted original uploaded for manager review.'
              : 'Encrypted original and on-device OCR proposal uploaded for manager review.',
        );
      }
    } on Object catch (caught) {
      if (mounted) {
        setState(() {
          _error = _storedDocumentId == null
              ? caught.toString()
              : 'The encrypted original was uploaded, but its OCR proposal '
                  'was not. Press Retry proposal or finish the review in the '
                  'web admin. ${caught.toString()}';
        });
      }
    } finally {
      if (mounted) setState(() => _working = false);
    }
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
        title: const Text('Capture a document'),
        content: SizedBox(
          width: 560,
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                const Text(
                  'OCR runs on this device. The original and editable text '
                  'proposal stay local until you press Upload. A manager must '
                  'review every proposal before it can affect a regimen.',
                  style: TextStyle(color: AppPalette.muted),
                ),
                const SizedBox(height: 16),
                DropdownButtonFormField<String>(
                  key: const Key('document-profile'),
                  initialValue: _profileId,
                  decoration: const InputDecoration(labelText: 'Profile'),
                  items: <DropdownMenuItem<String>>[
                    for (final MobileProfile profile in widget.profiles)
                      DropdownMenuItem<String>(
                        value: profile.id,
                        child: Text(profile.displayName),
                      ),
                  ],
                  onChanged: _working || _storedDocumentId != null
                      ? null
                      : (String? value) {
                          if (value != null) setState(() => _profileId = value);
                        },
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  key: const Key('document-type'),
                  initialValue: _documentType,
                  decoration: const InputDecoration(labelText: 'Document type'),
                  items: const <DropdownMenuItem<String>>[
                    DropdownMenuItem(value: 'prescription', child: Text('Prescription')),
                    DropdownMenuItem(value: 'packaging_label', child: Text('Packaging label')),
                    DropdownMenuItem(value: 'discharge_instruction', child: Text('Discharge instruction')),
                    DropdownMenuItem(value: 'lab_report', child: Text('Lab report')),
                    DropdownMenuItem(value: 'general_record', child: Text('General record')),
                    DropdownMenuItem(value: 'other', child: Text('Other')),
                  ],
                  onChanged: _working || _storedDocumentId != null
                      ? null
                      : (String? value) {
                          if (value != null) setState(() => _documentType = value);
                        },
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _localeController,
                  enabled: !_working && _storedDocumentId == null,
                  decoration: const InputDecoration(
                    labelText: 'Locale (optional)',
                    hintText: 'en-IN',
                  ),
                ),
                const SizedBox(height: 16),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: <Widget>[
                    OutlinedButton.icon(
                      key: const Key('take-document-photo'),
                      onPressed: _working ? null : () => _select(_capture.takePhoto),
                      icon: const Icon(Icons.photo_camera_outlined),
                      label: const Text('Take photo'),
                    ),
                    OutlinedButton.icon(
                      key: const Key('choose-document-image'),
                      onPressed: _working ? null : () => _select(_capture.chooseImage),
                      icon: const Icon(Icons.photo_library_outlined),
                      label: const Text('Choose image'),
                    ),
                    OutlinedButton.icon(
                      key: const Key('choose-document-file'),
                      onPressed: _working ? null : () => _select(_capture.chooseFile),
                      icon: const Icon(Icons.upload_file_outlined),
                      label: const Text('Choose PDF or file'),
                    ),
                  ],
                ),
                if (_document != null) ...<Widget>[
                  const SizedBox(height: 16),
                  Text(
                    '${_document!.filename} · '
                    '${(_document!.bytes.length / (1024 * 1024)).toStringAsFixed(1)} MB',
                    style: const TextStyle(fontWeight: FontWeight.w800),
                  ),
                  if (_document!.supportsOnDeviceOcr) ...<Widget>[
                    const SizedBox(height: 12),
                    Row(
                      children: <Widget>[
                        Expanded(
                          child: DropdownButtonFormField<MobileOcrScript>(
                            key: const Key('document-ocr-script'),
                            initialValue: _script,
                            decoration: const InputDecoration(labelText: 'OCR script'),
                            items: <DropdownMenuItem<MobileOcrScript>>[
                              for (final MobileOcrScript script in MobileOcrScript.values)
                                DropdownMenuItem<MobileOcrScript>(
                                  value: script,
                                  child: Text(script.label),
                                ),
                            ],
                            onChanged: _working
                                ? null
                                : (MobileOcrScript? value) {
                                    if (value != null) setState(() => _script = value);
                                  },
                          ),
                        ),
                        const SizedBox(width: 8),
                        IconButton.filledTonal(
                          key: const Key('rerun-document-ocr'),
                          tooltip: 'Run OCR with selected script',
                          onPressed: _working ? null : _recognize,
                          icon: const Icon(Icons.document_scanner_outlined),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      key: const Key('document-ocr-proposal'),
                      controller: _ocrController,
                      enabled: !_working,
                      minLines: 4,
                      maxLines: 10,
                      decoration: const InputDecoration(
                        labelText: 'Editable OCR proposal',
                        alignLabelWithHint: true,
                      ),
                    ),
                  ],
                ],
                if (_working) ...<Widget>[
                  const SizedBox(height: 16),
                  const LinearProgressIndicator(),
                ],
                if (_error != null) ...<Widget>[
                  const SizedBox(height: 12),
                  Text(
                    _error!,
                    key: const Key('document-capture-error'),
                    style: TextStyle(color: Theme.of(context).colorScheme.error),
                  ),
                ],
              ],
            ),
          ),
        ),
        actions: <Widget>[
          TextButton(
            onPressed: _working ? null : () => Navigator.of(context).pop(),
            child: const Text('Cancel'),
          ),
          FilledButton.icon(
            key: const Key('upload-captured-document'),
            onPressed: _working || _document == null ? null : _upload,
            icon: const Icon(Icons.lock_outline_rounded),
            label: Text(
              _storedDocumentId == null ? 'Upload for review' : 'Retry proposal',
            ),
          ),
        ],
      );
}
