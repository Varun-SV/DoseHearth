import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';
import 'package:image_picker/image_picker.dart';

const int mobileDocumentMaximumBytes = 25 * 1024 * 1024;

enum MobileOcrScript { latin, chinese, devanagari, japanese, korean }

extension MobileOcrScriptLabel on MobileOcrScript {
  String get label => switch (this) {
        MobileOcrScript.latin => 'Latin',
        MobileOcrScript.chinese => 'Chinese',
        MobileOcrScript.devanagari => 'Devanagari',
        MobileOcrScript.japanese => 'Japanese',
        MobileOcrScript.korean => 'Korean',
      };

  TextRecognitionScript get pluginValue => switch (this) {
        MobileOcrScript.latin => TextRecognitionScript.latin,
        MobileOcrScript.chinese => TextRecognitionScript.chinese,
        // The upstream API intentionally spells this enum value "devanagiri".
        MobileOcrScript.devanagari => TextRecognitionScript.devanagiri,
        MobileOcrScript.japanese => TextRecognitionScript.japanese,
        MobileOcrScript.korean => TextRecognitionScript.korean,
      };
}

class CapturedMobileDocument {
  const CapturedMobileDocument({
    required this.filename,
    required this.mediaType,
    required this.bytes,
    this.localPath,
  });

  final String filename;
  final String mediaType;
  final Uint8List bytes;
  final String? localPath;

  bool get supportsOnDeviceOcr =>
      mediaType.startsWith('image/') && localPath != null;
}

class MobileDocumentCapture {
  MobileDocumentCapture({ImagePicker? imagePicker})
      : _imagePicker = imagePicker ?? ImagePicker();

  final ImagePicker _imagePicker;

  Future<CapturedMobileDocument?> takePhoto() async => _fromXFile(
        await _imagePicker.pickImage(
          source: ImageSource.camera,
          imageQuality: 100,
          requestFullMetadata: false,
        ),
      );

  Future<CapturedMobileDocument?> chooseImage() async => _fromXFile(
        await _imagePicker.pickImage(
          source: ImageSource.gallery,
          imageQuality: 100,
          requestFullMetadata: false,
        ),
      );

  Future<CapturedMobileDocument?> recoverInterruptedImageSelection() async {
    final LostDataResponse response = await _imagePicker.retrieveLostData();
    if (response.isEmpty) return null;
    if (response.exception != null) {
      throw StateError('The interrupted image selection could not be recovered.');
    }
    final List<XFile>? files = response.files;
    if (files == null || files.isEmpty) return null;
    return _fromXFile(files.first);
  }

  Future<CapturedMobileDocument?> chooseFile() async {
    final FilePickerResult? result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: const <String>[
        'pdf',
        'jpg',
        'jpeg',
        'png',
        'heic',
        'heif',
        'tif',
        'tiff',
        'txt',
      ],
    );
    if (result == null || result.files.isEmpty) return null;
    final PlatformFile file = result.files.single;
    _validateSize(file.size);
    final Uint8List bytes;
    if (file.bytes != null) {
      bytes = file.bytes!;
    } else if (file.path != null) {
      bytes = await XFile(file.path!).readAsBytes();
    } else {
      throw StateError('The selected document bytes are unavailable.');
    }
    _validateSize(bytes.length);
    return CapturedMobileDocument(
      filename: file.name,
      mediaType: _mediaType(file.name),
      bytes: bytes,
      localPath: file.path,
    );
  }

  Future<String> recognizeText(
    CapturedMobileDocument document,
    MobileOcrScript script,
  ) async {
    final String? path = document.localPath;
    if (!document.supportsOnDeviceOcr || path == null) {
      throw StateError('On-device OCR is available only for local image files.');
    }
    final TextRecognizer recognizer = TextRecognizer(script: script.pluginValue);
    try {
      final RecognizedText result = await recognizer.processImage(
        InputImage.fromFilePath(path),
      );
      return result.text.trim();
    } finally {
      await recognizer.close();
    }
  }

  Future<CapturedMobileDocument?> _fromXFile(XFile? file) async {
    if (file == null) return null;
    _validateSize(await file.length());
    final Uint8List bytes = await file.readAsBytes();
    _validateSize(bytes.length);
    return CapturedMobileDocument(
      filename: file.name,
      mediaType: file.mimeType ?? _mediaType(file.name),
      bytes: bytes,
      localPath: file.path,
    );
  }

  void _validateSize(int size) {
    if (size == 0) throw StateError('The selected document is empty.');
    if (size > mobileDocumentMaximumBytes) {
      throw StateError('Documents must be 25 MB or smaller.');
    }
  }

  String _mediaType(String nameOrExtension) {
    final String extension = nameOrExtension
        .split('.')
        .last
        .trim()
        .toLowerCase();
    return switch (extension) {
      'pdf' => 'application/pdf',
      'jpg' || 'jpeg' => 'image/jpeg',
      'png' => 'image/png',
      'heic' => 'image/heic',
      'heif' => 'image/heif',
      'tif' || 'tiff' => 'image/tiff',
      'txt' => 'text/plain',
      _ => throw StateError('This document type is not supported.'),
    };
  }
}
