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
    this.canManage = false,
    this.proposalProfileIds = const <String>{},
    this.capture,
  });

  final DoseHearthDocumentApi api;
  final String accessToken;
  final List<MobileProfile> profiles;
  final bool canManage;
  final Set<String> proposalProfileIds;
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
  MobileOcrScript? _recognizedScript;
  CapturedMobileDocument? _document;
  String? _storedDocumentId;
  String? _storedProposalId;
  Map<String, Object?>? _settings;
  String _scanTask = 'none';
  bool _scanFailed = false;
  bool _settingsFailed = false;
  bool _working = false;
  String? _error;

  bool get _canPropose =>
      widget.canManage || widget.proposalProfileIds.contains(_profileId);

  @override
  void initState() {
    super.initState();
    _capture = widget.capture ?? MobileDocumentCapture();
    _localeController = TextEditingController();
    _ocrController = TextEditingController();
    _profileId = widget.profiles.first.id;
    if (widget.canManage) _loadSettings();
    WidgetsBinding.instance.addPostFrameCallback((_) => _recoverInterrupted());
  }

  Future<void> _loadSettings() async {
    try {
      final Map<String, Object?> settings =
          await widget.api.scanSettings(widget.accessToken);
      if (mounted) setState(() => _settings = settings);
    } on Object {
      if (mounted) setState(() => _settingsFailed = true);
    }
  }

  Map<String, String> get _scanOptions {
    final Map<String, Object?>? settings = _settings;
    if (settings == null || settings['provider_allowed'] != true ||
        settings['configured'] != true || settings['updated_at'] is! String) {
      return <String, String>{};
    }
    final bool image = const <String>{'image/jpeg', 'image/png'}.contains(_document?.mediaType);
    return <String, String>{
      if (image && settings['vision_model'] != null)
        'vision': 'Image to fields · ${settings['vision_model']}',
      if (image && settings['ocr_model'] != null)
        'ocr': 'Transcribe image · ${settings['ocr_model']}',
      if (_document?.supportsOnDeviceOcr == true && settings['text_model'] != null)
        'text': 'Phone text to fields · ${settings['text_model']}',
    };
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
      if (recovered != null && !_working && _document == null) await _accept(recovered);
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
      _storedProposalId = null;
      _scanTask = 'none';
      _scanFailed = false;
      _recognizedScript = null;
      _ocrController.clear();
    });
    if (_canPropose && document.supportsOnDeviceOcr) await _recognize();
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
        _recognizedScript = _script;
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
    final String proposal = _canPropose ? _ocrController.text.trim() : '';
    if (proposal.length > 200000) {
      setState(() => _error =
          'The phone text is too long. Review the text or clear it to upload the original only.');
      return;
    }
    if (_scanTask == 'text' && proposal.isEmpty) {
      setState(() => _error = 'Enter phone text or choose another scan option.');
      return;
    }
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
      if (!mounted) return;
      if (proposal.isNotEmpty && _storedProposalId == null) {
        _storedProposalId = await widget.api.addOnDeviceOcrProposal(
          widget.accessToken,
          documentId: documentId,
          text: proposal,
          script: (_recognizedScript ?? _script).label,
        );
      }
      if (!mounted) return;
      if (_scanTask != 'none') {
        _scanFailed = true;
        final String? warning = await widget.api.scanDocument(
          widget.accessToken,
          documentId: documentId,
          task: _scanTask,
          settingsUpdatedAt: _settings!['updated_at']! as String,
          sourceFieldId: _scanTask == 'text' ? _storedProposalId : null,
        );
        if (mounted) {
          Navigator.of(context).pop(warning == null
            ? 'Scan ready. Review the proposed fields in web admin → Records.'
            : 'Original and text saved for review. $warning');
        }
        return;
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
          _error = _scanFailed
              ? 'The original is saved. Retry the scan or review it in web admin. $caught'
              : _storedDocumentId == null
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
                Text(
                  _canPropose
                      ? 'The original and editable phone text stay local until you upload. '
                          'A manager reviews each proposal before it can affect a regimen.'
                      : 'You can upload the original for manager review. '
                          'Adding phone text also requires permission to view documents for this profile.',
                  style: const TextStyle(color: AppPalette.muted),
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
                          if (value == null) return;
                          final bool couldPropose = _canPropose;
                          setState(() => _profileId = value);
                          if (!couldPropose && _canPropose && _ocrController.text.isEmpty) {
                            _recognize();
                          }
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
                  if (_canPropose && _document!.supportsOnDeviceOcr) ...<Widget>[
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
                            onChanged: _working || _storedProposalId != null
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
                          onPressed: _working || _storedProposalId != null ? null : _recognize,
                          icon: const Icon(Icons.document_scanner_outlined),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      key: const Key('document-ocr-proposal'),
                      controller: _ocrController,
                      enabled: !_working && _storedProposalId == null,
                      minLines: 4,
                      maxLines: 10,
                      decoration: const InputDecoration(
                        labelText: 'Editable OCR proposal',
                        alignLabelWithHint: true,
                      ),
                    ),
                  ],
                  if (widget.canManage) ...<Widget>[
                    const SizedBox(height: 16),
                    if (_scanOptions.isNotEmpty) ...<Widget>[
                      DropdownButtonFormField<String>(
                        key: const Key('document-server-scan'),
                        initialValue: _scanTask,
                        isExpanded: true,
                        decoration: const InputDecoration(labelText: 'Optional model scan'),
                        items: <DropdownMenuItem<String>>[
                          const DropdownMenuItem<String>(
                            value: 'none', child: Text('Upload without a model'),
                          ),
                          for (final MapEntry<String, String> option in _scanOptions.entries)
                            DropdownMenuItem<String>(
                              value: option.key,
                              child: Text(option.value, overflow: TextOverflow.ellipsis),
                            ),
                        ],
                        onChanged: _working ? null : (String? next) {
                          if (next != null) setState(() {
                            _scanTask = next;
                            _scanFailed = false;
                          });
                        },
                      ),
                      if (_scanTask != 'none')
                        Text('After upload, the household server will send '
                          '${_scanTask == "text" ? "the phone text" : "the original image"} '
                          'to ${_settings!["base_url"]}. Verify the proposal in web admin.'),
                    ] else if (_settingsFailed)
                      const Text('Scan settings unavailable. You can still upload for review.')
                    else if (_settings?['provider_allowed'] == false)
                      const Text('This server uses local OCR and manual review only.')
                    else if (_settings != null)
                      const Text('No model assigned for this file. In web admin, open Records → Configure models.'),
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
              _scanFailed ? 'Retry scan' : _storedDocumentId == null
                  ? (_scanTask == 'none' ? 'Upload for review' : 'Upload and scan')
                  : _storedProposalId == null && _ocrController.text.trim().isNotEmpty
                      ? 'Retry proposal' : 'Continue',
            ),
          ),
        ],
      );
}
