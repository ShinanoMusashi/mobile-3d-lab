package com.example.mobile_3d_lab_gui

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.graphics.ImageFormat
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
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
import com.google.ar.core.Session
import com.google.ar.core.TrackingFailureReason
import com.google.ar.core.TrackingState
import com.google.ar.core.exceptions.CameraNotAvailableException
import com.google.ar.core.exceptions.DeadlineExceededException
import com.google.ar.core.exceptions.NotYetAvailableException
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
    private var metadataFile: File? = null
    private var writer: CapturedVideoWriter? = null
    private val recordedFrames = ArrayList<RecordedFrame>()
    private var startTimestampNs = -1L
    private var lastTimestampNs = -1L
    private var lastVideoTick = -1L
    private var recordingError: String? = null
    private var pausedRecording: Map<String, String>? = null
    private var pendingStopError: String? = null
    private var sensorOrientation: Int? = null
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
            if (recording || writer != null || recordingError != null) {
                try {
                    pausedRecording = finishRecording()
                } catch (error: Exception) {
                    Log.e(TAG, "stop recording on pause", error)
                    pendingStopError = error.message ?: "Could not finish the video."
                }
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
            if (session == null || !resumed) throw IllegalStateException("The AR camera is not ready.")
            if (recording) throw IllegalStateException("Recording is already in progress.")
            val video = File(activity.cacheDir, "m3l-${UUID.randomUUID()}.mp4")
            recordingFile = video
            metadataFile = File(video.parentFile, "${video.nameWithoutExtension}.frames.json")
            writer?.abandon()
            writer = null
            recordedFrames.clear()
            startTimestampNs = -1L
            lastTimestampNs = -1L
            lastVideoTick = -1L
            recordingError = null
            pausedRecording = null
            pendingStopError = null
            recording = true
        }
    }

    fun stopRecording(): Map<String, String> {
        synchronized(sessionLock) {
            pausedRecording?.let { finished ->
                pausedRecording = null
                return finished
            }
            pendingStopError?.let { message ->
                pendingStopError = null
                throw IllegalStateException(message)
            }
            if (!recording && writer == null && recordingError == null) {
                throw IllegalStateException("Recording has not started.")
            }
            return finishRecording()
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
            val updated = current.update()
            if (recording) captureFrame(updated)
            updated
        }
        background.draw(frame)
        publishPose(frame)
    }

    /**
     * Caller holds [sessionLock]. Records the physical camera pose and the unrotated
     * CPU image. Motion samples still use the display-oriented pose.
     */
    private fun captureFrame(frame: Frame) {
        if (recordingError != null) return
        val timestampNs = frame.timestamp
        if (timestampNs <= lastTimestampNs) return
        val image = try {
            frame.acquireCameraImage()
        } catch (_: NotYetAvailableException) {
            return
        } catch (_: DeadlineExceededException) {
            return
        } catch (error: Exception) {
            failRecording(error)
            return
        }
        try {
            if (image.format != ImageFormat.YUV_420_888) {
                throw IllegalStateException("Camera image is not YUV420.")
            }
            val crop = image.cropRect
            if (crop.left != 0 || crop.top != 0 || crop.width() != image.width || crop.height() != image.height) {
                throw IllegalStateException("Camera image crop is not the full frame.")
            }
            val imageWidth = image.width
            val imageHeight = image.height
            if (imageWidth % 2 != 0 || imageHeight % 2 != 0) {
                throw IllegalStateException("Camera image dimensions must be even.")
            }
            val active = writer ?: startWriter(imageWidth, imageHeight, timestampNs)
            if (imageWidth != active.width || imageHeight != active.height) {
                throw IllegalStateException("Camera image size changed during recording.")
            }
            val elapsedNs = timestampNs - startTimestampNs
            if (elapsedNs < 0L) return
            val ticks = videoTicks(elapsedNs)
            if (ticks <= lastVideoTick) return
            val metadata = frameMetadata(frame, imageWidth, imageHeight, ticks, timestampNs) ?: return
            if (!active.write(image, presentationTimeUs(ticks))) return
            lastTimestampNs = timestampNs
            lastVideoTick = ticks
            recordedFrames.add(metadata)
        } catch (error: Exception) {
            failRecording(error)
        } finally {
            image.close()
        }
    }

    private fun startWriter(imageWidth: Int, imageHeight: Int, timestampNs: Long): CapturedVideoWriter {
        val video = recordingFile ?: throw IllegalStateException("Recording has not started.")
        val sensor = sensorOrientation ?: backCameraSensorOrientation().also { sensorOrientation = it }
        val created = CapturedVideoWriter.start(
            video,
            imageWidth,
            imageHeight,
            orientationHint(sensor, displayRotationDegrees()),
        )
        writer = created
        startTimestampNs = timestampNs
        return created
    }

    private fun frameMetadata(
        frame: Frame,
        imageWidth: Int,
        imageHeight: Int,
        ticks: Long,
        timestampNs: Long,
    ): RecordedFrame? {
        val camera = frame.camera
        val intrinsics = camera.imageIntrinsics
        val dimensions = intrinsics.imageDimensions
        if (dimensions[0] != imageWidth || dimensions[1] != imageHeight) {
            throw IllegalStateException("Intrinsics do not match the camera image.")
        }
        val focal = intrinsics.focalLength
        val principal = intrinsics.principalPoint
        if (focal.size < 2 || principal.size < 2 || focal[0] <= 0f || focal[1] <= 0f) {
            throw IllegalStateException("Camera intrinsics are not valid.")
        }
        val matrix = FloatArray(16)
        camera.pose.toMatrix(matrix, 0)
        if (matrix.any { !it.isFinite() }) return null
        val (state, reason) = frameTracking(camera.trackingState, camera.trackingFailureReason)
        return RecordedFrame(
            timestamp = timestampNs / 1_000_000_000.0,
            videoTime = ticks / 600.0,
            imageWidth = imageWidth,
            imageHeight = imageHeight,
            intrinsics = intrinsicsMatrix(focal[0], focal[1], principal[0], principal[1]),
            cameraToWorld = rowMajorCameraToWorld(matrix),
            trackingState = state,
            trackingReason = reason,
        )
    }

    private fun finishRecording(): Map<String, String> {
        val error = recordingError
        val video = recordingFile
        val metadata = metadataFile
        val currentWriter = writer
        val frames = recordedFrames.toList()
        recording = false
        recordingError = null
        writer = null
        recordingFile = null
        metadataFile = null
        recordedFrames.clear()
        startTimestampNs = -1L
        lastTimestampNs = -1L
        lastVideoTick = -1L
        try {
            if (error != null) throw IllegalStateException(error)
            if (currentWriter == null || frames.isEmpty() || video == null || metadata == null) {
                throw IllegalStateException("No camera frames were recorded.")
            }
            currentWriter.finish()
            writeFrameMetadata(metadata, currentWriter.transform, frames)
            if (!video.exists() || video.length() == 0L || !metadata.exists()) {
                throw IllegalStateException("No camera frames were recorded.")
            }
            return mapOf(
                "videoPath" to video.absolutePath,
                "metadataPath" to metadata.absolutePath,
            )
        } catch (failure: Exception) {
            currentWriter?.abandon()
            video?.delete()
            metadata?.delete()
            if (failure is IllegalStateException) throw failure
            throw IllegalStateException(failure.message ?: "Could not finish the video.")
        }
    }

    private fun failRecording(error: Exception) {
        Log.e(TAG, "record frame", error)
        recordingError = error.message ?: "Could not record a camera frame."
        recording = false
    }

    private fun displayRotationDegrees(): Int = when (displayRotation) {
        Surface.ROTATION_90 -> 90
        Surface.ROTATION_180 -> 180
        Surface.ROTATION_270 -> 270
        else -> 0
    }

    private fun backCameraSensorOrientation(): Int {
        val manager = activity.getSystemService(CameraManager::class.java)
        val backCamera = manager.cameraIdList.firstOrNull { id ->
            manager.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING) ==
                CameraCharacteristics.LENS_FACING_BACK
        }
        return backCamera?.let { id ->
            manager.getCameraCharacteristics(id).get(CameraCharacteristics.SENSOR_ORIENTATION)
        } ?: 90
    }

    private fun frameTracking(state: TrackingState, reason: TrackingFailureReason): Pair<String, String?> {
        return when (state) {
            TrackingState.TRACKING -> "normal" to null
            TrackingState.STOPPED -> "notAvailable" to null
            TrackingState.PAUSED -> "limited" to when (reason) {
                TrackingFailureReason.EXCESSIVE_MOTION -> "excessiveMotion"
                TrackingFailureReason.INSUFFICIENT_FEATURES -> "insufficientFeatures"
                TrackingFailureReason.INSUFFICIENT_LIGHT -> "insufficientLight"
                TrackingFailureReason.BAD_STATE -> "unknown"
                TrackingFailureReason.CAMERA_UNAVAILABLE -> "unknown"
                TrackingFailureReason.NONE -> null
            }
        }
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
