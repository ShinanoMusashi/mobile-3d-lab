import 'package:flutter/services.dart';

/// Writes ARKit `capturedImage` buffers to an mp4 on iOS.
class ArFrameRecorder {
  static const _channel = MethodChannel('m3l/recorder');

  Future<void> start() {
    return _channel.invokeMethod<void>('start');
  }

  Future<String> stop() async {
    final path = await _channel.invokeMethod<String>('stop');
    if (path == null || path.isEmpty) {
      throw StateError('Recorder did not return a video path.');
    }
    return path;
  }
}
