package com.example.mobile_3d_lab_gui

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.graphics.SurfaceTexture
import android.net.Uri
import android.opengl.GLES20
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.view.Surface
import android.view.TextureView
import android.view.View
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import com.google.ar.core.ArCoreApk
import com.google.ar.core.Config
import com.google.ar.core.Frame
import com.google.ar.core.RecordingConfig
import com.google.ar.core.Session
import com.google.ar.core.TrackingFailureReason
import com.google.ar.core.TrackingState
import com.google.ar.core.exceptions.CameraNotAvailableException
import com.google.ar.core.exceptions.UnavailableException
import io.flutter.plugin.platform.PlatformView
import java.io.File
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.asin
import kotlin.math.atan2

class ArCoreCameraView(
    private val activity: MainActivity,
) : PlatformView, TextureView.SurfaceTextureListener {
    private val textureView = TextureView(activity)
    private val background = CameraBackground()
    private val sessionLock = Any()
    private var session: Session? = null
    private var resumed = false
    private var viewportChanged = true
    private var width = 1
    private var height = 1

    @Volatile
    private var displayRotation = 0

    private var installRequested = false
    private var permissionRequestInFlight = false
    private var recording = false
    private var recordingFile: File? = null
    private var pausedRecordingPath: String? = null
    private var reportedReady = false
    private var renderRunning = false
    private var renderThread: HandlerThread? = null
    private var renderHandler: Handler? = null
    private var egl: EglCore? = null
    private var windowSurface: Surface? = null

    @Volatile
    var pose: Map<String, Any?>? = null

    init {
        activity.cameraView = this
        textureView.isOpaque = true
        textureView.surfaceTextureListener = this
        textureView.post { resume() }
    }

    override fun getView(): View = textureView

    override fun dispose() {
        if (activity.cameraView === this) activity.cameraView = null
        pause()
        stopRender()
        synchronized(sessionLock) {
            session?.close()
            session = null
        }
    }

    fun resume() {
        val blocked = prepareSession()
        if (blocked != null) {
            activity.reportArError(blocked)
            return
        }
        synchronized(sessionLock) {
            if (resumed) return
            try {
                if (session == null) {
                    session = Session(activity).also { created ->
                        created.configure(
                            Config(created).apply {
                                updateMode = Config.UpdateMode.LATEST_CAMERA_IMAGE
                                focusMode = Config.FocusMode.AUTO
                                lightEstimationMode = Config.LightEstimationMode.DISABLED
                            },
                        )
                    }
                }
                session?.resume()
                resumed = true
                viewportChanged = true
                displayRotation = currentRotation()
                activity.reportArReady()
            } catch (error: CameraNotAvailableException) {
                activity.reportArError("The camera is in use.")
            } catch (error: UnavailableException) {
                activity.reportArError(error.localizedMessage ?: "ARCore is unavailable.")
            } catch (error: Exception) {
                Log.e(TAG, "resume", error)
                activity.reportArError(error.localizedMessage ?: "ARCore could not start.")
            }
        }
    }

    fun pause() {
        synchronized(sessionLock) {
            if (recording) {
                try {
                    session?.stopRecording()
                } catch (error: Exception) {
                    Log.e(TAG, "stop recording on pause", error)
                }
                recording = false
                pausedRecordingPath = recordingFile?.absolutePath
            }
            if (resumed) {
                session?.pause()
                resumed = false
            }
        }
    }

    fun onPermissionResult(granted: Boolean) {
        permissionRequestInFlight = false
        if (granted) {
            resume()
        } else {
            activity.reportArError("Camera permission is required.")
        }
    }

    fun startRecording() {
        synchronized(sessionLock) {
            val current = session ?: throw IllegalStateException("The AR camera is not ready.")
            if (!resumed) throw IllegalStateException("The AR camera is not ready.")
            if (recording) throw IllegalStateException("Recording is already in progress.")
            val file = File(activity.cacheDir, "m3l-${UUID.randomUUID()}.mp4")
            current.startRecording(
                RecordingConfig(current)
                    .setMp4DatasetUri(Uri.fromFile(file))
                    .setAutoStopOnPause(false),
            )
            recordingFile = file
            pausedRecordingPath = null
            recording = true
        }
    }

    fun stopRecording(): String {
        synchronized(sessionLock) {
            pausedRecordingPath?.let { path ->
                pausedRecordingPath = null
                return path
            }
            val current = session ?: throw IllegalStateException("The AR camera is not ready.")
            val file = recordingFile ?: throw IllegalStateException("Recording has not started.")
            if (recording) {
                current.stopRecording()
                recording = false
            }
            if (!file.exists() || file.length() == 0L) {
                throw IllegalStateException("No camera frames were recorded.")
            }
            return file.absolutePath
        }
    }

    override fun onSurfaceTextureAvailable(surface: SurfaceTexture, width: Int, height: Int) {
        this.width = width
        this.height = height
        viewportChanged = true
        surface.setDefaultBufferSize(width, height)
        startRender(surface)
        resume()
    }

    override fun onSurfaceTextureSizeChanged(surface: SurfaceTexture, width: Int, height: Int) {
        this.width = width
        this.height = height
        displayRotation = currentRotation()
        viewportChanged = true
        surface.setDefaultBufferSize(width, height)
    }

    override fun onSurfaceTextureDestroyed(surface: SurfaceTexture): Boolean {
        stopRender()
        return true
    }

    override fun onSurfaceTextureUpdated(surface: SurfaceTexture) = Unit

    private fun startRender(texture: SurfaceTexture) {
        stopRender()
        renderRunning = true
        val thread = HandlerThread("arcore-render")
        thread.start()
        val handler = Handler(thread.looper)
        renderThread = thread
        renderHandler = handler
        handler.post {
            if (!renderRunning) return@post
            val window = Surface(texture)
            val core = EglCore()
            try {
                core.init(window)
                core.makeCurrent()
            } catch (error: Exception) {
                Log.e(TAG, "egl", error)
                window.release()
                activity.reportArError(error.message ?: "The camera surface failed.")
                return@post
            }
            windowSurface = window
            egl = core
            background.createOnGlThread()
            drawAndSchedule()
        }
    }

    private fun drawAndSchedule() {
        if (!renderRunning) return
        try {
            drawFrame()
            egl?.swap()
        } catch (error: Exception) {
            Log.e(TAG, "frame", error)
        }
        renderHandler?.postDelayed({ drawAndSchedule() }, FRAME_DELAY_MS)
    }

    private fun drawFrame() {
        GLES20.glViewport(0, 0, width, height)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT or GLES20.GL_DEPTH_BUFFER_BIT)
        if (background.textureId < 0 || width <= 0 || height <= 0) return
        val frame = synchronized(sessionLock) {
            if (!resumed) return
            val current = session ?: return
            current.setCameraTextureName(background.textureId)
            if (viewportChanged) {
                current.setDisplayGeometry(displayRotation, width, height)
                viewportChanged = false
            }
            current.update()
        }
        background.draw(frame)
        publishPose(frame)
    }

    private fun publishPose(frame: Frame) {
        val camera = frame.camera
        val translation = camera.displayOrientedPose.translation
        val euler = quaternionToEuler(camera.displayOrientedPose.rotationQuaternion)
        pose = mapOf(
            "x" to translation[0].toDouble(),
            "y" to translation[1].toDouble(),
            "z" to translation[2].toDouble(),
            "pitch" to euler[0],
            "yaw" to euler[1],
            "roll" to euler[2],
            "tracking" to when (camera.trackingState) {
                TrackingState.TRACKING -> "normal"
                TrackingState.PAUSED -> "limited"
                TrackingState.STOPPED -> "notAvailable"
            },
            "reason" to trackingReason(camera.trackingState, camera.trackingFailureReason),
        )
        if (!reportedReady && camera.trackingState != TrackingState.STOPPED) {
            reportedReady = true
            activity.reportArReady()
        }
    }

    private fun stopRender() {
        renderRunning = false
        val handler = renderHandler
        val thread = renderThread
        renderHandler = null
        renderThread = null
        if (handler == null || thread == null) return
        val finished = CountDownLatch(1)
        handler.post {
            egl?.release()
            egl = null
            windowSurface?.release()
            windowSurface = null
            finished.countDown()
        }
        finished.await(1, TimeUnit.SECONDS)
        thread.quitSafely()
    }

    private fun prepareSession(): String? {
        if (ContextCompat.checkSelfPermission(activity, Manifest.permission.CAMERA)
            != PackageManager.PERMISSION_GRANTED
        ) {
            if (!permissionRequestInFlight) {
                permissionRequestInFlight = true
                ActivityCompat.requestPermissions(
                    activity,
                    arrayOf(Manifest.permission.CAMERA),
                    MainActivity.CAMERA_PERMISSION_CODE,
                )
            }
            return "Camera permission is required."
        }
        permissionRequestInFlight = false
        return try {
            when (ArCoreApk.getInstance().requestInstall(activity, !installRequested)) {
                ArCoreApk.InstallStatus.INSTALL_REQUESTED -> {
                    installRequested = true
                    "Install Google Play Services for AR, then return to the app."
                }
                ArCoreApk.InstallStatus.INSTALLED -> null
            }
        } catch (error: UnavailableException) {
            error.localizedMessage ?: "This phone does not support ARCore."
        }
    }

    @Suppress("DEPRECATION")
    private fun currentRotation(): Int = activity.windowManager.defaultDisplay.rotation

    private fun trackingReason(state: TrackingState, reason: TrackingFailureReason): String? {
        if (state == TrackingState.TRACKING) return null
        return when (reason) {
            TrackingFailureReason.NONE -> null
            TrackingFailureReason.BAD_STATE -> "bad state"
            TrackingFailureReason.INSUFFICIENT_LIGHT -> "not enough light"
            TrackingFailureReason.EXCESSIVE_MOTION -> "too much motion"
            TrackingFailureReason.INSUFFICIENT_FEATURES -> "not enough features"
            TrackingFailureReason.CAMERA_UNAVAILABLE -> "camera unavailable"
        }
    }

    private fun quaternionToEuler(q: FloatArray): DoubleArray {
        val x = q[0].toDouble()
        val y = q[1].toDouble()
        val z = q[2].toDouble()
        val w = q[3].toDouble()
        val pitch = asin((2.0 * (w * x - z * y)).coerceIn(-1.0, 1.0))
        val yaw = atan2(2.0 * (w * y + x * z), 1.0 - 2.0 * (x * x + y * y))
        val roll = atan2(2.0 * (w * z + y * x), 1.0 - 2.0 * (z * z + x * x))
        return doubleArrayOf(pitch, yaw, roll)
    }

    companion object {
        private const val TAG = "ArCoreCameraView"
        private const val FRAME_DELAY_MS = 16L
    }
}

fun availabilityMap(activity: Activity): Map<String, Boolean> {
    val availability = ArCoreApk.getInstance().checkAvailability(activity)
    return mapOf(
        "supported" to (availability.isSupported || availability.isTransient),
        "installed" to (availability == ArCoreApk.Availability.SUPPORTED_INSTALLED),
    )
}
