/// One scan's motion, aligned to seconds from the start of the recording.
///
/// Position is Y-up meters. iPhone uses ARKit and Android uses ARCore.
/// Orientation is radians.
class Vec3 {
  const Vec3(this.x, this.y, this.z);

  final double x;
  final double y;
  final double z;

  Map<String, double> toJson() => {'x': x, 'y': y, 'z': z};
}

class PoseOrientation {
  const PoseOrientation({
    required this.pitch,
    required this.yaw,
    required this.roll,
  });

  final double pitch;
  final double yaw;
  final double roll;

  Map<String, double> toJson() => {'pitch': pitch, 'yaw': yaw, 'roll': roll};
}

class MotionSample {
  const MotionSample({
    required this.t,
    this.position,
    this.orientation,
    this.rotationRate,
    this.acceleration,
    this.linearAcceleration,
    this.tracking,
  });

  final double t;
  final Vec3? position;
  final PoseOrientation? orientation;
  final Vec3? rotationRate;
  final Vec3? acceleration;
  final Vec3? linearAcceleration;
  final String? tracking;

  Map<String, Object?> toJson() => {
    't': t,
    'position': position?.toJson(),
    'orientation': orientation?.toJson(),
    'rotationRate': rotationRate?.toJson(),
    'acceleration': acceleration?.toJson(),
    'linearAcceleration': linearAcceleration?.toJson(),
    'tracking': tracking,
  };
}

class MotionClip {
  const MotionClip({
    required this.startedAt,
    required this.endedAt,
    required this.samples,
    this.coordinateSystem = 'arkit-world-y-up-meters',
  });

  final DateTime startedAt;
  final DateTime endedAt;
  final String coordinateSystem;
  final List<MotionSample> samples;

  Map<String, Object?> toJson() => {
    'startedAt': startedAt.toUtc().toIso8601String(),
    'endedAt': endedAt.toUtc().toIso8601String(),
    'coordinateSystem': coordinateSystem,
    'samples': [for (final sample in samples) sample.toJson()],
  };
}
