/// Default backend origin. The in-app server field overrides this.
/// `flutter run --dart-define=API_BASE_URL=http://192.168.1.10:8000`
const apiBaseUrl = String.fromEnvironment(
  'API_BASE_URL',
  defaultValue: 'https://m3l.sblz.dev',
);
