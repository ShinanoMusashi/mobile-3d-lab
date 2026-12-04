import 'package:material_ui/material_ui.dart';

import 'home_screen.dart';

void main() {
  runApp(const Mobile3dLabApp());
}

class Mobile3dLabApp extends StatelessWidget {
  const Mobile3dLabApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Mobile 3D Lab',
      theme: ThemeData(
        colorScheme: .fromSeed(seedColor: Colors.deepPurple),
      ),
      home: const HomeScreen(),
    );
  }
}
