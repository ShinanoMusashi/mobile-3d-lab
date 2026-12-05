import 'package:flutter_test/flutter_test.dart';
import 'package:mobile_3d_lab_gui/motion_clip.dart';

void main() {
  test('motion clip uses one scan document', () {
    final clip = MotionClip(
      startedAt: DateTime.utc(2026, 12, 5, 3),
      endedAt: DateTime.utc(2026, 12, 5, 3, 0, 1),
      samples: const [
        MotionSample(
          t: 0.1,
          position: Vec3(0.2, 0, -0.4),
          orientation: PoseOrientation(pitch: 0.1, yaw: 0.2, roll: 0),
          rotationRate: Vec3(0, 0, 0),
          acceleration: Vec3(0, 9.8, 0),
          linearAcceleration: Vec3(0, 0, 0),
          tracking: 'normal',
        ),
      ],
    );

    final json = clip.toJson();
    expect(json['coordinateSystem'], 'arkit-world-y-up-meters');
    expect(json['startedAt'], '2026-12-05T03:00:00.000Z');
    final sample = (json['samples'] as List).single as Map<String, Object?>;
    expect(sample['t'], 0.1);
    expect(sample['position'], {'x': 0.2, 'y': 0.0, 'z': -0.4});
    expect(sample['orientation'], {'pitch': 0.1, 'yaw': 0.2, 'roll': 0.0});
    expect(sample['tracking'], 'normal');
  });
}
