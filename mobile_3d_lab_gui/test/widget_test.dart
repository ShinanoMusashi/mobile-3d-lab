import 'package:flutter_test/flutter_test.dart';

import 'package:mobile_3d_lab_gui/main.dart';

void main() {
  testWidgets('home screen shows gyroscope status', (WidgetTester tester) async {
    await tester.pumpWidget(const Mobile3dLabApp());

    expect(find.text('Gyroscope'), findsOneWidget);
    expect(find.text('iOS only'), findsOneWidget);
    expect(
      find.textContaining('Open this screen on an iOS device'),
      findsOneWidget,
    );
  });
}
