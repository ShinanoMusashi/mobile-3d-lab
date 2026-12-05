import 'package:flutter_test/flutter_test.dart';
import 'package:mobile_3d_lab_gui/server_address.dart';

void main() {
  test('adds http and keeps only the origin', () {
    expect(
      ServerAddress.normalize('192.168.1.10:8000/api/scans'),
      'http://192.168.1.10:8000',
    );
  });

  test('keeps an explicit address without a trailing slash', () {
    expect(
      ServerAddress.normalize('http://10.0.0.4:8000/'),
      'http://10.0.0.4:8000',
    );
  });

  test('empty input uses the compiled default', () {
    expect(ServerAddress.normalize('  '), 'http://127.0.0.1:8000');
  });

  test('rejects an address with no host', () {
    expect(() => ServerAddress.normalize('http://'), throwsFormatException);
  });
}
