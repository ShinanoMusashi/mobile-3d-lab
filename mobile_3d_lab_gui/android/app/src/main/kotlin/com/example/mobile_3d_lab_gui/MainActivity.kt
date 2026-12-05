package com.example.mobile_3d_lab_gui

import android.content.pm.PackageManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.platform.PlatformView
import io.flutter.plugin.platform.PlatformViewFactory
import io.flutter.plugin.common.StandardMessageCodec

class MainActivity : FlutterActivity() {
    var cameraView: ArCoreCameraView? = null
    private var arcoreChannel: MethodChannel? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        flutterEngine.platformViewsController.registry.registerViewFactory(
            VIEW_TYPE,
            ArCoreViewFactory(this),
        )
        val messenger = flutterEngine.dartExecutor.binaryMessenger
        arcoreChannel = MethodChannel(messenger, ARCORE_CHANNEL).also { channel ->
            channel.setMethodCallHandler { call, result ->
                when (call.method) {
                    "checkAvailability" -> result.success(availabilityMap(this))
                    "getPose" -> result.success(cameraView?.pose)
                    else -> result.notImplemented()
                }
            }
        }
        MethodChannel(messenger, RECORDER_CHANNEL).setMethodCallHandler { call, result ->
            val view = cameraView
            try {
                when (call.method) {
                    "start" -> {
                        if (view == null) {
                            result.error("recorder", "The AR camera is not ready.", null)
                        } else {
                            view.startRecording()
                            result.success(null)
                        }
                    }
                    "stop" -> {
                        if (view == null) {
                            result.error("recorder", "The AR camera is not ready.", null)
                        } else {
                            result.success(view.stopRecording())
                        }
                    }
                    else -> result.notImplemented()
                }
            } catch (error: Exception) {
                result.error("recorder", error.localizedMessage, null)
            }
        }
    }

    override fun onResume() {
        super.onResume()
        cameraView?.resume()
    }

    override fun onPause() {
        cameraView?.pause()
        super.onPause()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == CAMERA_PERMISSION_CODE) {
            val granted = grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED
            cameraView?.onPermissionResult(granted)
        }
    }

    fun reportArError(message: String) {
        runOnUiThread { arcoreChannel?.invokeMethod("onError", message) }
    }

    fun reportArReady() {
        runOnUiThread { arcoreChannel?.invokeMethod("onReady", null) }
    }

    companion object {
        const val VIEW_TYPE = "m3l/arcore"
        const val ARCORE_CHANNEL = "m3l/arcore"
        const val RECORDER_CHANNEL = "m3l/recorder"
        const val CAMERA_PERMISSION_CODE = 4101
    }
}

private class ArCoreViewFactory(
    private val activity: MainActivity,
) : PlatformViewFactory(StandardMessageCodec.INSTANCE) {
    override fun create(context: android.content.Context, viewId: Int, args: Any?): PlatformView {
        return ArCoreCameraView(activity)
    }
}
