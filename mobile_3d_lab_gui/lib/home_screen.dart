import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:arkit_plugin/arkit_plugin.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sensors_plus/sensors_plus.dart';

import 'ar_frame_recorder.dart';
import 'arcore_camera.dart';
import 'config.dart';
import 'motion_clip.dart';
import 'scan_api.dart';
import 'server_address.dart';

/// Full-screen camera with a motion overlay, then an automatic upload.
class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

enum _CapturePhase { idle, recording, saving, uploading, uploaded, failed }

class _HomeScreenState extends State<HomeScreen> {
  ARKitController? _controller;
  bool _checkingSupport = false;
  bool? _worldTrackingSupported;
  String? _error;
  ARTrackingState? _trackingState;
  ARTrackingStateReason? _trackingReason;
  double? _pitch;
  double? _yaw;
  double? _roll;
  double? _positionX;
  double? _positionY;
  double? _positionZ;
  double? _rotationRateX;
  double? _rotationRateY;
  double? _rotationRateZ;
  double? _accelX;
  double? _accelY;
  double? _accelZ;
  double? _linearX;
  double? _linearY;
  double? _linearZ;
  int _session = 0;
  bool _readingPose = false;
  DateTime _lastPoseSample = DateTime.fromMillisecondsSinceEpoch(0);
  DateTime _lastMotionPaint = DateTime.fromMillisecondsSinceEpoch(0);
  final List<StreamSubscription<dynamic>> _motionSubscriptions = [];
  Timer? _poseTimer;
  String? _trackingCode;
  String? _trackingDetail;

  final ArFrameRecorder _recorder = ArFrameRecorder();
  final ScanApi _api = ScanApi();
  final TextEditingController _serverController = TextEditingController(
    text: apiBaseUrl,
  );
  bool _serverReady = false;
  _CapturePhase _phase = .idle;
  DateTime? _recordStarted;
  Timer? _sampleTimer;
  final List<MotionSample> _samples = [];
  String? _pendingVideo;
  String? _pendingMetadata;
  MotionClip? _pendingClip;
  String? _statusMessage;
  String? _scanId;
  double? _uploadProgress;

  bool get _isIos => defaultTargetPlatform == .iOS;

  bool get _isAndroid => defaultTargetPlatform == .android;

  bool get _cameraReady =>
      (_isIos || _isAndroid) && _worldTrackingSupported == true;

  @override
  void initState() {
    super.initState();
    if (_isIos || _isAndroid) {
      _checkingSupport = true;
      unawaited(_isIos ? _checkSupport() : _checkArCore());
      _listenToMotion();
      unawaited(_loadServer());
    }
    if (_isAndroid) {
      ArCoreCamera.listen((message) {
        if (!mounted) return;
        setState(() => _error = message);
      });
      _poseTimer = Timer.periodic(const Duration(milliseconds: 100), (_) {
        unawaited(_readArCorePose());
      });
    }
  }

  Future<void> _loadServer() async {
    final edited = _serverController.text != apiBaseUrl;
    try {
      final url = await ServerAddress.load();
      if (!mounted) return;
      if (!edited) {
        _serverController.text = url;
        _api.setBaseUrl(url);
      }
    } catch (_) {
      // Keep the compiled default when storage is unavailable.
    }
    if (mounted) setState(() => _serverReady = true);
  }

  Future<bool> _commitServer() async {
    if (!_serverReady) await _loadServer();
    try {
      final url = await ServerAddress.save(_serverController.text);
      _api.setBaseUrl(url);
      if (_serverController.text != url) _serverController.text = url;
      return true;
    } on FormatException catch (error) {
      if (mounted) setState(() => _statusMessage = error.message);
      return false;
    }
  }

  void _listenToMotion() {
    const period = SensorInterval.uiInterval;
    _motionSubscriptions.addAll([
      gyroscopeEventStream(samplingPeriod: period).listen((event) {
        _rotationRateX = event.x;
        _rotationRateY = event.y;
        _rotationRateZ = event.z;
        _publishMotion();
      }, onError: _onMotionError),
      accelerometerEventStream(samplingPeriod: period).listen((event) {
        _accelX = event.x;
        _accelY = event.y;
        _accelZ = event.z;
        _publishMotion();
      }, onError: _onMotionError),
      userAccelerometerEventStream(samplingPeriod: period).listen((event) {
        _linearX = event.x;
        _linearY = event.y;
        _linearZ = event.z;
        _publishMotion();
      }, onError: _onMotionError),
    ]);
  }

  void _onMotionError(Object _) {
    if (!mounted) return;
    setState(() => _error ??= 'Motion sensors are unavailable.');
  }

  void _publishMotion() {
    if (!mounted || _phase == .recording) return;
    final now = DateTime.now();
    if (now.difference(_lastMotionPaint) < const Duration(milliseconds: 100)) {
      return;
    }
    _lastMotionPaint = now;
    setState(() {});
  }

  Future<void> _checkArCore() async {
    try {
      final supported = await ArCoreCamera.checkAvailability();
      if (!mounted) return;
      setState(() {
        _worldTrackingSupported = supported;
        _checkingSupport = false;
        _error = supported ? null : 'This phone does not support ARCore.';
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _checkingSupport = false;
        _error = 'Could not check ARCore.';
      });
    }
  }

  Future<void> _readArCorePose() async {
    if (_readingPose) return;
    _readingPose = true;
    try {
      final pose = await ArCoreCamera.getPose();
      if (!mounted || pose == null) return;
      setState(() {
        _positionX = pose.x;
        _positionY = pose.y;
        _positionZ = pose.z;
        _pitch = pose.pitch;
        _yaw = pose.yaw;
        _roll = pose.roll;
        _trackingCode = pose.tracking;
        _trackingDetail = pose.reason;
      });
    } catch (_) {
      // The session can drop a frame while it is starting.
    } finally {
      _readingPose = false;
    }
  }

  Future<void> _checkSupport() async {
    try {
      final supported = await ARKitPlugin.checkConfiguration(.worldTracking);
      if (!mounted) return;
      setState(() {
        _worldTrackingSupported = supported;
        _checkingSupport = false;
        _error = null;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _checkingSupport = false;
        _error = 'Could not check the motion session.';
      });
    }
  }

  void _onARKitViewCreated(ARKitController controller) {
    _controller = controller;
    controller.onError = (message) {
      if (!mounted) return;
      setState(() => _error = message ?? 'ARKit session failed.');
    };
    controller.onCameraDidChangeTrackingState = (state, reason) {
      if (!mounted) return;
      setState(() {
        _trackingState = state;
        _trackingReason = reason;
      });
    };
    controller.updateAtTime = _onFrame;
  }

  void _onFrame(double _) {
    final now = DateTime.now();
    if (_readingPose ||
        now.difference(_lastPoseSample) < const Duration(milliseconds: 100)) {
      return;
    }
    _lastPoseSample = now;
    _readingPose = true;
    final session = _session;
    unawaited(_readPose(session));
  }

  Future<void> _readPose(int session) async {
    try {
      final angles = await _controller?.getCameraEulerAngles();
      final position = await _controller?.cameraPosition();
      if (!mounted || session != _session) return;
      setState(() {
        if (angles != null) {
          _pitch = angles.x;
          _yaw = angles.y;
          _roll = angles.z;
        }
        if (position != null) {
          _positionX = position.x;
          _positionY = position.y;
          _positionZ = position.z;
        }
      });
    } catch (_) {
      // The session can drop a frame while it is starting or pausing.
    } finally {
      _readingPose = false;
    }
  }

  Future<void> _startRecording() async {
    if (_phase == .recording || _phase == .saving || _phase == .uploading) {
      return;
    }
    try {
      await _recorder.start();
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _phase = .failed;
        _statusMessage = _errorText(error, 'Could not start recording.');
      });
      return;
    }
    if (!mounted) {
      unawaited(_discardRecording());
      return;
    }
    setState(() {
      _phase = .recording;
      _recordStarted = DateTime.now();
      _samples.clear();
      _statusMessage = null;
      _scanId = null;
      _pendingVideo = null;
      _pendingMetadata = null;
      _pendingClip = null;
      _uploadProgress = null;
    });
    _captureSample();
    _sampleTimer = Timer.periodic(const Duration(milliseconds: 100), (_) {
      _captureSample();
      if (mounted) setState(() {});
    });
  }

  Future<void> _stopAndUpload() async {
    if (_phase != .recording) return;
    _sampleTimer?.cancel();
    _sampleTimer = null;
    _captureSample();
    final started = _recordStarted ?? DateTime.now();
    final samples = List<MotionSample>.of(_samples);
    setState(() => _phase = .saving);
    try {
      final recording = await _recorder.stop();
      _pendingVideo = recording.videoPath;
      _pendingMetadata = recording.metadataPath;
      _pendingClip = MotionClip(
        startedAt: started.toUtc(),
        endedAt: DateTime.now().toUtc(),
        coordinateSystem: _isAndroid
            ? 'arcore-world-y-up-meters'
            : 'arkit-world-y-up-meters',
        samples: samples.isEmpty
            ? [MotionSample(t: 0, tracking: _trackingName)]
            : samples,
      );
      await _upload();
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _phase = .failed;
        _statusMessage = _errorText(error, 'Could not save the recording.');
      });
    }
  }

  Future<void> _upload() async {
    final video = _pendingVideo;
    final clip = _pendingClip;
    if (video == null || clip == null) return;
    if (!await _commitServer()) {
      if (!mounted) return;
      setState(() => _phase = .failed);
      return;
    }
    setState(() {
      _phase = .uploading;
      _uploadProgress = 0;
      _statusMessage = null;
    });
    try {
      final created = await _api.uploadScan(
        videoPath: video,
        motion: clip,
        metadataPath: _pendingMetadata,
        onProgress: (sent, total) {
          if (!mounted || total <= 0) return;
          setState(() => _uploadProgress = sent / total);
        },
      );
      try {
        await File(video).delete();
      } catch (_) {}
      final metadata = _pendingMetadata;
      if (metadata != null) {
        try {
          await File(metadata).delete();
        } catch (_) {}
      }
      if (!mounted) return;
      setState(() {
        _phase = .uploaded;
        _scanId = created.id;
        _pendingVideo = null;
        _pendingMetadata = null;
        _pendingClip = null;
        _statusMessage = 'Uploaded';
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _phase = .failed;
        _statusMessage = 'Upload failed. The recording is still on this phone.';
      });
    }
  }

  Future<void> _discardRecording() async {
    try {
      final recording = await _recorder.stop();
      try {
        await File(recording.videoPath).delete();
      } catch (_) {}
      final metadata = recording.metadataPath;
      if (metadata != null) {
        await File(metadata).delete();
      }
    } catch (_) {}
  }

  void _captureSample() {
    final started = _recordStarted;
    if (started == null) return;
    final t = DateTime.now().difference(started).inMicroseconds / 1000000;
    _samples.add(
      MotionSample(
        t: t < 0 ? 0 : t,
        position: _vec(_positionX, _positionY, _positionZ),
        orientation: _orientation(),
        rotationRate: _vec(_rotationRateX, _rotationRateY, _rotationRateZ),
        acceleration: _vec(_accelX, _accelY, _accelZ),
        linearAcceleration: _vec(_linearX, _linearY, _linearZ),
        tracking: _trackingName,
      ),
    );
  }

  Vec3? _vec(double? x, double? y, double? z) {
    if (x == null || y == null || z == null) return null;
    return Vec3(x, y, z);
  }

  PoseOrientation? _orientation() {
    if (_pitch == null || _yaw == null || _roll == null) return null;
    return PoseOrientation(pitch: _pitch!, yaw: _yaw!, roll: _roll!);
  }

  String _errorText(Object error, String fallback) {
    if (error is PlatformException && error.message != null) {
      return error.message!;
    }
    return fallback;
  }

  @override
  void dispose() {
    _sampleTimer?.cancel();
    _poseTimer?.cancel();
    final recording = _phase == .recording;
    _session++;
    _controller?.updateAtTime = null;
    _controller?.onCameraDidChangeTrackingState = null;
    _controller?.onError = null;
    for (final subscription in _motionSubscriptions) {
      unawaited(subscription.cancel());
    }
    if (recording) unawaited(_discardRecording());
    _serverController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: _cameraReady ? Colors.black : null,
      body: _cameraReady ? _cameraBody() : SafeArea(child: _fallback(context)),
    );
  }

  Widget _fallback(BuildContext context) {
    if (!_isIos && !_isAndroid) return const _PhoneOnlyMessage();
    if (_checkingSupport ||
        (_worldTrackingSupported == null && _error == null)) {
      return const Center(child: CircularProgressIndicator());
    }
    return _StatusMessage(
      title: 'Unavailable',
      detail: _error ?? 'This device cannot start world tracking.',
      onRetry: () {
        setState(() {
          _checkingSupport = true;
          _error = null;
        });
        unawaited(_checkSupport());
      },
    );
  }

  Widget _cameraBody() {
    return Stack(
      fit: .expand,
      children: [
        Positioned.fill(
          child: _isAndroid
              ? const AndroidView(viewType: ArCoreCamera.viewType)
              : ARKitSceneView(onARKitViewCreated: _onARKitViewCreated),
        ),
        SafeArea(
          child: Column(
            crossAxisAlignment: .stretch,
            children: [_overlay(), const Spacer(), _controls()],
          ),
        ),
      ],
    );
  }

  Widget _overlay() {
    return Padding(
      padding: const .fromLTRB(16, 12, 16, 0),
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: Colors.black.withValues(alpha: 0.55),
          borderRadius: .circular(16),
        ),
        child: Padding(
          padding: const .fromLTRB(14, 10, 14, 8),
          child: Column(
            crossAxisAlignment: .stretch,
            mainAxisSize: .min,
            children: [
              Text(
                _statusLabel,
                style: const TextStyle(color: Colors.white, fontWeight: .w600),
              ),
              _metricRow('Position', 'm', _positionX, _positionY, _positionZ),
              _metricRow(
                'Orientation',
                '°',
                _degrees(_pitch),
                _degrees(_yaw),
                _degrees(_roll),
              ),
              _metricRow(
                'Rotation',
                '°/s',
                _degrees(_rotationRateX),
                _degrees(_rotationRateY),
                _degrees(_rotationRateZ),
              ),
              _metricRow('Accel', 'm/s²', _accelX, _accelY, _accelZ),
              _metricRow('Linear', 'm/s²', _linearX, _linearY, _linearZ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _metricRow(
    String title,
    String unit,
    double? x,
    double? y,
    double? z,
  ) {
    const style = TextStyle(
      color: Colors.white,
      fontFeatures: [FontFeature.tabularFigures()],
    );
    String text(double? value) =>
        value == null ? '—' : value.toStringAsFixed(2);
    return Padding(
      padding: const .only(top: 4),
      child: Text(
        '$title  ${text(x)}  ${text(y)}  ${text(z)}  $unit',
        style: style,
      ),
    );
  }

  Widget _controls() {
    final recording = _phase == .recording;
    final busy = _phase == .saving || _phase == .uploading;
    final message = _statusMessage ?? _error;
    final percent = ((_uploadProgress ?? 0) * 100).round();
    return DecoratedBox(
      decoration: BoxDecoration(
        color: Colors.black.withValues(alpha: 0.45),
        borderRadius: const .vertical(top: .circular(20)),
      ),
      child: Padding(
        padding: const .fromLTRB(20, 12, 20, 16),
        child: Column(
          children: [
            if (message != null)
              Text(
                message,
                textAlign: .center,
                style: const TextStyle(color: Colors.white),
              ),
            if (_scanId != null)
              Text(
                _scanId!,
                textAlign: .center,
                style: const TextStyle(color: Colors.white70, fontSize: 12),
              ),
            if (_phase == .uploading) ...[
              const SizedBox(height: 8),
              LinearProgressIndicator(value: _uploadProgress),
              const SizedBox(height: 6),
              Text(
                'Uploading $percent%',
                style: const TextStyle(color: Colors.white),
              ),
            ] else if (recording)
              Text(
                _elapsedLabel,
                style: const TextStyle(color: Colors.white, fontSize: 18),
              ),
            const SizedBox(height: 10),
            _serverField(enabled: !busy && !recording),
            const SizedBox(height: 10),
            SizedBox(
              width: 76,
              height: 76,
              child: FilledButton(
                style: FilledButton.styleFrom(
                  backgroundColor: recording
                      ? Colors.white
                      : const Color(0xFFE53935),
                  foregroundColor: recording ? Colors.black : Colors.white,
                  disabledBackgroundColor: Colors.white24,
                  shape: const CircleBorder(),
                  padding: .zero,
                ),
                onPressed: busy
                    ? null
                    : (recording ? _stopAndUpload : _startRecording),
                child: Icon(
                  recording ? Icons.stop : Icons.fiber_manual_record,
                  size: 36,
                ),
              ),
            ),
            const SizedBox(height: 6),
            Text(
              recording ? 'Stop' : 'Record',
              style: const TextStyle(color: Colors.white),
            ),
            if (_phase == .failed && _pendingClip != null) ...[
              const SizedBox(height: 8),
              TextButton(onPressed: _upload, child: const Text('Retry upload')),
            ],
          ],
        ),
      ),
    );
  }

  Widget _serverField({required bool enabled}) {
    return TextField(
      controller: _serverController,
      enabled: enabled,
      keyboardType: TextInputType.url,
      textInputAction: TextInputAction.done,
      autocorrect: false,
      enableSuggestions: false,
      style: const TextStyle(color: Colors.white, fontSize: 14),
      cursorColor: Colors.white,
      decoration: InputDecoration(
        isDense: true,
        labelText: 'Server',
        hintText: '192.168.1.10:8000',
        labelStyle: const TextStyle(color: Colors.white70),
        hintStyle: TextStyle(color: Colors.white.withValues(alpha: 0.38)),
        filled: true,
        fillColor: Colors.white.withValues(alpha: 0.08),
        contentPadding: const .symmetric(horizontal: 12, vertical: 10),
        enabledBorder: OutlineInputBorder(
          borderRadius: .circular(12),
          borderSide: BorderSide(color: Colors.white.withValues(alpha: 0.24)),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: .circular(12),
          borderSide: const BorderSide(color: Colors.white),
        ),
        disabledBorder: OutlineInputBorder(
          borderRadius: .circular(12),
          borderSide: BorderSide(color: Colors.white.withValues(alpha: 0.12)),
        ),
      ),
      onSubmitted: (_) => unawaited(_commitServer()),
      onTapOutside: (_) {
        FocusManager.instance.primaryFocus?.unfocus();
        unawaited(_commitServer());
      },
    );
  }

  String get _elapsedLabel {
    final started = _recordStarted;
    if (started == null) return '00:00';
    final elapsed = DateTime.now().difference(started);
    final minutes = elapsed.inMinutes.remainder(60).toString().padLeft(2, '0');
    final seconds = elapsed.inSeconds.remainder(60).toString().padLeft(2, '0');
    return '$minutes:$seconds';
  }

  double? _degrees(double? radians) =>
      radians == null ? null : radians * 180 / math.pi;

  String? get _trackingName {
    if (_isAndroid) return _trackingCode;
    return switch (_trackingState) {
      .normal => 'normal',
      .limited => 'limited',
      .notAvailable => 'notAvailable',
      null => null,
    };
  }

  String get _statusLabel {
    if (_isAndroid) {
      return switch (_trackingCode) {
        'normal' => 'Tracking',
        'limited' => 'Limited · ${_trackingDetail ?? 'limited'}',
        'notAvailable' => 'Sensor unavailable',
        _ => 'Starting',
      };
    }
    return switch (_trackingState) {
      .normal => 'Tracking',
      .limited => 'Limited · ${_reasonLabel(_trackingReason)}',
      .notAvailable => 'Sensor unavailable',
      null => 'Starting',
    };
  }

  String _reasonLabel(ARTrackingStateReason? reason) {
    return switch (reason) {
      .initializing => 'initializing',
      .relocalizing => 'relocalizing',
      .excessiveMotion => 'too much motion',
      .insufficientFeatures => 'not enough features',
      .unknown || null => 'limited',
    };
  }
}

class _PhoneOnlyMessage extends StatelessWidget {
  const _PhoneOnlyMessage();

  @override
  Widget build(BuildContext context) {
    return const _StatusMessage(
      title: 'Phone only',
      detail: 'Open this screen on a phone. iPhone uses ARKit and Android uses ARCore.',
    );
  }
}

class _StatusMessage extends StatelessWidget {
  const _StatusMessage({
    required this.title,
    required this.detail,
    this.onRetry,
  });

  final String title;
  final String detail;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const .all(32),
        child: Column(
          mainAxisAlignment: .center,
          children: [
            Text(title, style: Theme.of(context).textTheme.headlineSmall),
            const SizedBox(height: 12),
            Text(detail, textAlign: .center),
            if (onRetry != null) ...[
              const SizedBox(height: 20),
              FilledButton(onPressed: onRetry, child: const Text('Try again')),
            ],
          ],
        ),
      ),
    );
  }
}
