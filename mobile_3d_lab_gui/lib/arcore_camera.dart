import 'package:flutter/services.dart';

/// ARCore camera pose. Position is meters in a Y-up world; angles are radians.
class ArCorePose {
  const ArCorePose({
    required this.x,
    required this.y,
    required this.z,
    required this.pitch,
    required this.yaw,
    required this.roll,
    required this.tracking,
    this.reason,
  });

  final double x;
  final double y;
  final double z;
  final double pitch;
  final double yaw;
  final double roll;
  final String? tracking;
  final String? reason;
}

class ArCoreCamera {
  static const viewType = 'm3l/arcore';
  static const _channel = MethodChannel('m3l/arcore');

  static void listen(void Function(String? message) onStatus) {
    _channel.setMethodCallHandler((call) async {
      if (call.method == 'onError' && call.arguments is String) {
        onStatus(call.arguments as String);
      } else if (call.method == 'onReady') {
        onStatus(null);
      }
    });
  }

  static Future<bool> checkAvailability() async {
    try {
      final result = await _channel.invokeMapMethod<String, Object?>(
        'checkAvailability',
      );
      return result?['supported'] == true;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<ArCorePose?> getPose() async {
    final result = await _channel.invokeMapMethod<String, Object?>('getPose');
    if (result == null) return null;
    double? number(Object? value) => value is num ? value.toDouble() : null;
    final x = number(result['x']);
    final y = number(result['y']);
    final z = number(result['z']);
    final pitch = number(result['pitch']);
    final yaw = number(result['yaw']);
    final roll = number(result['roll']);
    if (x == null ||
        y == null ||
        z == null ||
        pitch == null ||
        yaw == null ||
        roll == null) {
      return null;
    }
    return ArCorePose(
      x: x,
      y: y,
      z: z,
      pitch: pitch,
      yaw: yaw,
      roll: roll,
      tracking: result['tracking'] as String?,
      reason: result['reason'] as String?,
    );
  }
}
