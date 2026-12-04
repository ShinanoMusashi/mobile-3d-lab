import 'dart:async';
import 'dart:math' as math;

import 'package:arkit_plugin/arkit_plugin.dart';
import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sensors_plus/sensors_plus.dart';

/// Home screen for live device motion.
///
/// Orientation and position come from the ARKit camera. Acceleration and
/// rotation rate come from Core Motion.
class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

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

  bool get _isIos => defaultTargetPlatform == .iOS;

  @override
  void initState() {
    super.initState();
    if (_isIos) {
      _checkingSupport = true;
      unawaited(_checkSupport());
      _listenToMotion();
    }
  }

  void _listenToMotion() {
    const period = SensorInterval.uiInterval;
    _motionSubscriptions.addAll([
      gyroscopeEventStream(samplingPeriod: period).listen(
        (event) {
          _rotationRateX = event.x;
          _rotationRateY = event.y;
          _rotationRateZ = event.z;
          _publishMotion();
        },
        onError: _onMotionError,
      ),
      accelerometerEventStream(samplingPeriod: period).listen(
        (event) {
          _accelX = event.x;
          _accelY = event.y;
          _accelZ = event.z;
          _publishMotion();
        },
        onError: _onMotionError,
      ),
      userAccelerometerEventStream(samplingPeriod: period).listen(
        (event) {
          _linearX = event.x;
          _linearY = event.y;
          _linearZ = event.z;
          _publishMotion();
        },
        onError: _onMotionError,
      ),
    ]);
  }

  void _onMotionError(Object _) {
    if (!mounted) {
      return;
    }
    setState(() => _error ??= 'Motion sensors are unavailable.');
  }

  void _publishMotion() {
    if (!mounted) {
      return;
    }
    final now = DateTime.now();
    if (now.difference(_lastMotionPaint) < const Duration(milliseconds: 100)) {
      return;
    }
    _lastMotionPaint = now;
    setState(() {});
  }

  void _retrySupportCheck() {
    setState(() {
      _checkingSupport = true;
      _error = null;
    });
    unawaited(_checkSupport());
  }

  Future<void> _checkSupport() async {
    try {
      final supported = await ARKitPlugin.checkConfiguration(
        .worldTracking,
      );
      if (!mounted) {
        return;
      }
      setState(() {
        _worldTrackingSupported = supported;
        _checkingSupport = false;
        _error = null;
      });
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(() {
        _checkingSupport = false;
        _error = 'Could not check the motion session.';
      });
    }
  }

  void _onARKitViewCreated(ARKitController controller) {
    _controller = controller;
    controller.onError = (message) {
      if (!mounted) {
        return;
      }
      setState(() => _error = message ?? 'ARKit session failed.');
    };
    controller.onCameraDidChangeTrackingState = (state, reason) {
      if (!mounted) {
        return;
      }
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
      if (!mounted || session != _session) {
        return;
      }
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

  @override
  void dispose() {
    _session++;
    _controller?.updateAtTime = null;
    _controller?.onCameraDidChangeTrackingState = null;
    _controller?.onError = null;
    for (final subscription in _motionSubscriptions) {
      unawaited(subscription.cancel());
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        backgroundColor: Theme.of(context).colorScheme.inversePrimary,
        title: const Text('Motion'),
      ),
      body: SafeArea(
        child: _isIos ? _iosBody(context) : const _UnavailableMessage(),
      ),
    );
  }

  Widget _iosBody(BuildContext context) {
    if (_checkingSupport ||
        (_worldTrackingSupported == null && _error == null)) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null && _worldTrackingSupported != true) {
      return _StatusMessage(
        title: 'Unavailable',
        detail: _error!,
        onRetry: _retrySupportCheck,
      );
    }

    final showCamera = _worldTrackingSupported == true;
    return Column(
      crossAxisAlignment: .stretch,
      children: [
        Expanded(
          child: ListView(
            padding: const .fromLTRB(20, 20, 20, 12),
            children: [
              _StatusBadge(
                label: _statusLabel,
                active: _trackingState == .normal,
              ),
              if (_error != null) ...[
                const SizedBox(height: 12),
                Text(
                  _error!,
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              ],
              const SizedBox(height: 16),
              _MotionSection(
                title: 'Orientation',
                unit: '°',
                x: _degrees(_pitch),
                y: _degrees(_yaw),
                z: _degrees(_roll),
                labels: const ('Pitch', 'Yaw', 'Roll'),
              ),
              _MotionSection(
                title: 'Rotation rate',
                unit: '°/s',
                x: _degrees(_rotationRateX),
                y: _degrees(_rotationRateY),
                z: _degrees(_rotationRateZ),
              ),
              _MotionSection(
                title: 'Acceleration',
                unit: 'm/s²',
                x: _accelX,
                y: _accelY,
                z: _accelZ,
              ),
              _MotionSection(
                title: 'Linear acceleration',
                unit: 'm/s²',
                x: _linearX,
                y: _linearY,
                z: _linearZ,
              ),
              if (showCamera)
                _MotionSection(
                  title: 'Position',
                  unit: 'm',
                  x: _positionX,
                  y: _positionY,
                  z: _positionZ,
                ),
              const SizedBox(height: 8),
              Text(
                'Acceleration includes gravity. Linear acceleration is the change in motion. Rotation rate and orientation use the gyroscope.',
                style: Theme.of(context).textTheme.bodyMedium,
              ),
              if (!showCamera) ...[
                const SizedBox(height: 12),
                Text(
                  'This device cannot start world tracking, so camera position stays hidden.',
                  style: Theme.of(context).textTheme.bodyMedium,
                ),
              ],
            ],
          ),
        ),
        if (showCamera)
          SizedBox(
            height: 220,
            child: Padding(
              padding: const .fromLTRB(20, 0, 20, 20),
              child: ClipRRect(
                borderRadius: .circular(16),
                child: ARKitSceneView(onARKitViewCreated: _onARKitViewCreated),
              ),
            ),
          ),
      ],
    );
  }

  double? _degrees(double? radians) =>
      radians == null ? null : radians * 180 / math.pi;

  String get _statusLabel {
    switch (_trackingState) {
      case .normal:
        return 'Tracking';
      case .limited:
        return 'Limited · ${_reasonLabel(_trackingReason)}';
      case .notAvailable:
        return 'Sensor unavailable';
      case null:
        return 'Starting';
    }
  }

  String _reasonLabel(ARTrackingStateReason? reason) {
    switch (reason) {
      case .initializing:
        return 'initializing';
      case .relocalizing:
        return 'relocalizing';
      case .excessiveMotion:
        return 'too much motion';
      case .insufficientFeatures:
        return 'not enough features';
      case .unknown:
      case null:
        return 'limited';
    }
  }
}

class _UnavailableMessage extends StatelessWidget {
  const _UnavailableMessage();

  @override
  Widget build(BuildContext context) {
    return const _StatusMessage(
      title: 'iOS only',
      detail:
          'Open this screen on an iOS device to see live acceleration, rotation, and orientation.',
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

class _StatusBadge extends StatelessWidget {
  const _StatusBadge({required this.label, required this.active});

  final String label;
  final bool active;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final color = active ? scheme.primary : scheme.secondary;
    return Align(
      alignment: .centerLeft,
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: color.withValues(alpha: 0.14),
          borderRadius: .circular(20),
        ),
        child: Padding(
          padding: const .symmetric(horizontal: 14, vertical: 8),
          child: Text(
            label,
            style: Theme.of(context).textTheme.titleMedium?.copyWith(
              color: color,
              fontWeight: .w600,
            ),
          ),
        ),
      ),
    );
  }
}

class _MotionSection extends StatelessWidget {
  const _MotionSection({
    required this.title,
    required this.unit,
    required this.x,
    required this.y,
    required this.z,
    this.labels = const ('X', 'Y', 'Z'),
  });

  final String title;
  final String unit;
  final double? x;
  final double? y;
  final double? z;
  final (String, String, String) labels;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const .only(bottom: 16),
      child: Column(
        crossAxisAlignment: .stretch,
        children: [
          Text(title, style: theme.textTheme.titleMedium),
          const SizedBox(height: 6),
          Row(
            children: [
              _AxisValue(label: labels.$1, value: x),
              _AxisValue(label: labels.$2, value: y),
              _AxisValue(label: labels.$3, value: z),
              Text(unit, style: theme.textTheme.bodySmall),
            ],
          ),
        ],
      ),
    );
  }
}

class _AxisValue extends StatelessWidget {
  const _AxisValue({required this.label, required this.value});

  final String label;
  final double? value;

  @override
  Widget build(BuildContext context) {
    final text = value == null ? '—' : value!.toStringAsFixed(2);
    return Expanded(
      child: Text.rich(
        TextSpan(
          children: [
            TextSpan(
              text: '$label  ',
              style: Theme.of(context).textTheme.bodyMedium,
            ),
            TextSpan(
              text: text,
              style: Theme.of(context).textTheme.titleMedium?.copyWith(
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
