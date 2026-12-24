import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:dosehearth_mobile/src/data/mobile_api.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('Unicode uploads and scan options use the household server API',
      () async {
    final HttpServer server =
        await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    addTearDown(() => server.close(force: true));
    final List<String> paths = <String>[];
    server.listen((HttpRequest request) async {
      paths.add(request.uri.path);
      final List<int> body = await request
          .fold<List<int>>(<int>[], (List<int> a, List<int> b) => a..addAll(b));
      if (request.uri.path.endsWith('/documents')) {
        expect(request.headers.value('x-dosehearth-filename-utf8'),
            '%E5%87%A6%E6%96%B9.png');
        expect(body, <int>[1, 2]);
        request.response.write(jsonEncode(<String, Object?>{
          'id': 'doc',
          'profile_id': 'p',
          'document_type': 'prescription',
          'status': 'uploaded',
          'original_filename': 'test.png',
          'media_type': 'image/png',
          'sha256': 'a',
          'size_bytes': 2,
          'created_at': '2026-03-01T00:00:00Z',
        }));
      } else if (request.uri.path.endsWith('/extract')) {
        final Map<String, Object?> data =
            jsonDecode(utf8.decode(body)) as Map<String, Object?>;
        expect(data['model_task'], 'text');
        expect(data['source_field_id'], 'source');
        expect(data['settings_updated_at'], 'time');
        request.response
            .write('{"status":"succeeded","error_detail":"OCR fallback"}');
      } else {
        request.response.write('{"vision_model":"example"}');
      }
      await request.response.close();
    });
    final IoDoseHearthDataApi api = IoDoseHearthDataApi(
      'http://127.0.0.1:${server.port}',
      allowInsecureHttp: true,
    );
    await api.uploadDocument('token',
        profileId: 'p',
        documentType: 'prescription',
        filename: '処方.png',
        mediaType: 'image/png',
        bytes: Uint8List.fromList(<int>[1, 2]));
    expect((await api.scanSettings('token'))['vision_model'], 'example');
    expect(
        await api.scanDocument('token',
            documentId: 'doc',
            task: 'text',
            sourceFieldId: 'source',
            settingsUpdatedAt: 'time'),
        'OCR fallback');
    expect(paths, <String>[
      '/api/v1/documents',
      '/api/v1/settings/ai',
      '/api/v1/documents/doc/extract'
    ]);
  });
}
