import 'dart:async';
import 'dart:math' as math;

import 'package:arkit_plugin/arkit_plugin.dart';
import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';

/// Home screen that shows live device orientation from ARKit.
///
/// ARKit's camera euler angles are the pitch, yaw, and roll the session
/// maintains with the gyroscope and camera. Tracking state is the sensor status.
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
  int _session = 0;
  bool _readingAngles = false;
  DateTime _lastSample = DateTime.fromMillisecondsSinceEpoch(0);

  bool get _isIos => defaultTargetPlatform == .iOS;

  @override
  void initState() {
    super.initState();
    if (_isIos) {
      _checkingSupport = true;
      unawaited(_checkSupport());
    }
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
        _error = 'Could not check the gyroscope session.';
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
    if (_readingAngles ||
        now.difference(_lastSample) < const Duration(milliseconds: 100)) {
      return;
    }
    _lastSample = now;
    _readingAngles = true;
    final session = _session;
    unawaited(_readAngles(session));
  }

  Future<void> _readAngles(int session) async {
    try {
      final angles = await _controller?.getCameraEulerAngles();
      if (!mounted || session != _session || angles == null) {
        return;
      }
      setState(() {
        _pitch = angles.x;
        _yaw = angles.y;
        _roll = angles.z;
      });
    } catch (_) {
      // The session can drop a frame while it is starting or pausing.
    } finally {
      _readingAngles = false;
    }
  }

  @override
  void dispose() {
    _session++;
    _controller?.updateAtTime = null;
    _controller?.onCameraDidChangeTrackingState = null;
    _controller?.onError = null;
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        backgroundColor: Theme.of(context).colorScheme.inversePrimary,
        title: const Text('Gyroscope'),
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
    if (_worldTrackingSupported != true) {
      return const _StatusMessage(
        title: 'Not supported',
        detail:
            'This device cannot start an ARKit world-tracking session, so gyroscope orientation is unavailable.',
      );
    }

    return Column(
      crossAxisAlignment: .stretch,
      children: [
        Padding(
          padding: const .all(20),
          child: Column(
            crossAxisAlignment: .stretch,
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
              const SizedBox(height: 20),
              _AxisReadout(label: 'Pitch', radians: _pitch),
              _AxisReadout(label: 'Yaw', radians: _yaw),
              _AxisReadout(label: 'Roll', radians: _roll),
              const SizedBox(height: 8),
              Text(
                'Live camera rotation from ARKit, driven by the gyroscope.',
                style: Theme.of(context).textTheme.bodyMedium,
              ),
            ],
          ),
        ),
        Expanded(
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
          'ARKit reads the gyroscope on iPhone and iPad. Open this screen on an iOS device to see live pitch, yaw, and roll.',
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

class _AxisReadout extends StatelessWidget {
  const _AxisReadout({required this.label, required this.radians});

  final String label;
  final double? radians;

  @override
  Widget build(BuildContext context) {
    final value = radians == null
        ? '—'
        : '${(radians! * 180 / math.pi).toStringAsFixed(1)}°';
    return Padding(
      padding: const .symmetric(vertical: 6),
      child: Row(
        children: [
          Expanded(
            child: Text(label, style: Theme.of(context).textTheme.titleLarge),
          ),
          Text(
            value,
            style: Theme.of(context).textTheme.headlineSmall?.copyWith(
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
        ],
      ),
    );
  }
}
