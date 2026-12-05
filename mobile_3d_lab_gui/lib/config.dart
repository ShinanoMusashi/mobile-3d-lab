/// Default backend origin. The in-app server field overrides this.
/// `flutter run --dart-define=API_BASE_URL=http://192.168.1.10:8000`
const apiBaseUrl = String.fromEnvironment(
  'API_BASE_URL',
  defaultValue: 'http://127.0.0.1:8000',
);
