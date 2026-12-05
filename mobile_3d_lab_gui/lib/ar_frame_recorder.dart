import 'package:flutter/services.dart';

class RecordedScan {
  const RecordedScan({required this.videoPath, this.metadataPath});

  final String videoPath;
  final String? metadataPath;
}

/// Records AR camera frames to an mp4 and, on iOS, a frame metadata sidecar.
class ArFrameRecorder {
  static const _channel = MethodChannel('m3l/recorder');

  Future<void> start() {
    return _channel.invokeMethod<void>('start');
  }

  Future<RecordedScan> stop() async {
    final result = await _channel.invokeMethod<dynamic>('stop');
    // Android and older native recorders return only the video path.
    if (result is String && result.isNotEmpty) {
      return RecordedScan(videoPath: result);
    }
    if (result is Map) {
      final videoPath = result['videoPath'];
      final metadataPath = result['metadataPath'];
      if (videoPath is String &&
          videoPath.isNotEmpty &&
          metadataPath is String &&
          metadataPath.isNotEmpty) {
        return RecordedScan(videoPath: videoPath, metadataPath: metadataPath);
      }
    }
    throw StateError('Recorder did not return a valid recording.');
  }
}
