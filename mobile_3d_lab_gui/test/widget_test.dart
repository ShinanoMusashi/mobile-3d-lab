import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:mobile_3d_lab_gui/main.dart';

void main() {
  testWidgets('desktop asks for a phone', (WidgetTester tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);

    await tester.pumpWidget(const Mobile3dLabApp());

    expect(find.text('Phone only'), findsOneWidget);
    expect(find.textContaining('Android uses ARCore'), findsOneWidget);
  });
}
