import 'dart:convert';

import 'package:dio/dio.dart';

import 'config.dart';
import 'motion_clip.dart';

class ScanCreated {
  const ScanCreated({
    required this.id,
    required this.durationSec,
    required this.sampleCount,
    required this.videoUrl,
    required this.motionUrl,
  });

  final String id;
  final double durationSec;
  final int sampleCount;
  final String videoUrl;
  final String motionUrl;

  factory ScanCreated.fromJson(Map<String, dynamic> json) {
    return ScanCreated(
      id: json['id'] as String,
      durationSec: (json['durationSec'] as num).toDouble(),
      sampleCount: json['sampleCount'] as int,
      videoUrl: json['videoUrl'] as String,
      motionUrl: json['motionUrl'] as String,
    );
  }
}

class ScanApi {
  ScanApi({Dio? dio, String? baseUrl})
    : _dio =
          dio ??
          Dio(
            BaseOptions(
              baseUrl: _trim(baseUrl ?? apiBaseUrl),
              connectTimeout: const Duration(seconds: 10),
              sendTimeout: const Duration(minutes: 5),
              receiveTimeout: const Duration(seconds: 30),
            ),
          );

  final Dio _dio;

  void setBaseUrl(String url) {
    _dio.options.baseUrl = _trim(url);
  }

  static String _trim(String url) {
    return url.endsWith('/') ? url.substring(0, url.length - 1) : url;
  }

  Future<ScanCreated> uploadScan({
    required String videoPath,
    required MotionClip motion,
    String? metadataPath,
    void Function(int sent, int total)? onProgress,
  }) async {
    final form = FormData.fromMap({
      'video': await MultipartFile.fromFile(
        videoPath,
        filename: 'scan.mp4',
        contentType: DioMediaType('video', 'mp4'),
      ),
      'motion': jsonEncode(motion.toJson()),
      if (metadataPath != null)
        'frame_metadata': await MultipartFile.fromFile(
          metadataPath,
          filename: 'frame_metadata.json',
          contentType: DioMediaType('application', 'json'),
        ),
    });
    final response = await _dio.post<dynamic>(
      '/api/scans',
      data: form,
      onSendProgress: onProgress,
    );
    final data = response.data;
    if (data is! Map) {
      throw StateError('Upload returned an empty response.');
    }
    return ScanCreated.fromJson(Map<String, dynamic>.from(data));
  }
}
