import 'package:shared_preferences/shared_preferences.dart';

import 'config.dart';

/// The upload origin typed in the app. A saved value wins over [apiBaseUrl].
class ServerAddress {
  static const _key = 'api_base_url';

  static Future<String> load() async {
    final prefs = await SharedPreferences.getInstance();
    final saved = prefs.getString(_key);
    if (saved == null || saved.trim().isEmpty) return apiBaseUrl;
    return normalize(saved);
  }

  static Future<String> save(String raw) async {
    final prefs = await SharedPreferences.getInstance();
    if (raw.trim().isEmpty) {
      await prefs.remove(_key);
      return apiBaseUrl;
    }
    final url = normalize(raw);
    await prefs.setString(_key, url);
    return url;
  }

  /// Accepts `192.168.1.10:8000` or a full URL, and keeps only the origin.
  static String normalize(String raw) {
    final trimmed = raw.trim();
    if (trimmed.isEmpty) return apiBaseUrl;
    final withScheme = trimmed.contains('://') ? trimmed : 'http://$trimmed';
    final uri = Uri.tryParse(withScheme);
    if (uri == null || !uri.hasScheme || uri.host.isEmpty) {
      throw const FormatException(
        'Enter a server address like http://192.168.1.10:8000',
      );
    }
    if (uri.scheme != 'http' && uri.scheme != 'https') {
      throw const FormatException(
        'Enter a server address like http://192.168.1.10:8000',
      );
    }
    return Uri(
      scheme: uri.scheme,
      host: uri.host,
      port: uri.hasPort ? uri.port : null,
    ).toString();
  }
}
