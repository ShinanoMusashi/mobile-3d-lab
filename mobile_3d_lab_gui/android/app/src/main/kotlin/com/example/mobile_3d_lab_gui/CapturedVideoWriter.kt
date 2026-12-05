package com.example.mobile_3d_lab_gui

import android.graphics.Rect
import android.media.Image
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaMuxer
import android.os.Build
import java.io.File

/**
 * Encodes unrotated camera images. The MP4 track orientation is metadata only,
 * so the stored pixels stay aligned with the camera intrinsics.
 */
internal class CapturedVideoWriter private constructor(
    private val codec: MediaCodec,
    private val muxer: MediaMuxer,
    val width: Int,
    val height: Int,
    val transform: List<Double>,
) {
    private val bufferInfo = MediaCodec.BufferInfo()
    private var trackIndex = -1
    private var muxerStarted = false
    private var muxerStopped = false
    private var released = false
    private var queued = 0
    private var written = 0

    fun write(image: Image, presentationTimeUs: Long): Boolean {
        check(!released)
        drain(0L)
        val index = codec.dequeueInputBuffer(0)
        if (index < 0) return false
        try {
            val encoderImage = codec.getInputImage(index)
                ?: throw IllegalStateException("This phone cannot encode the camera image.")
            copyYuv(image, encoderImage, width, height)
            codec.queueInputBuffer(index, 0, width * height * 3 / 2, presentationTimeUs, 0)
            queued += 1
        } catch (error: Exception) {
            try {
                codec.queueInputBuffer(index, 0, 0, presentationTimeUs, 0)
            } catch (_: Exception) {
            }
            throw error
        }
        drain(0L)
        return true
    }

    fun finish() {
        if (released) throw IllegalStateException("Could not finish the video.")
        var failure: Exception? = null
        try {
            val index = codec.dequeueInputBuffer(100_000)
            if (index < 0) throw IllegalStateException("Could not finish the video.")
            codec.queueInputBuffer(index, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
            val deadline = System.nanoTime() + 5_000_000_000L
            var endOfStream = false
            while (!endOfStream && System.nanoTime() < deadline) {
                endOfStream = drain(10_000L)
            }
            if (!endOfStream || written != queued || written == 0) {
                throw IllegalStateException("Could not finish the video ($written of $queued frames).")
            }
            muxer.stop()
            muxerStopped = true
        } catch (error: Exception) {
            failure = error
        } finally {
            release()
        }
        if (failure != null) {
            if (failure is IllegalStateException) throw failure
            throw IllegalStateException(failure.message ?: "Could not finish the video.")
        }
    }

    fun abandon() {
        release()
    }

    private fun drain(waitUs: Long): Boolean {
        while (true) {
            val index = codec.dequeueOutputBuffer(bufferInfo, waitUs)
            if (index == MediaCodec.INFO_TRY_AGAIN_LATER) return false
            if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                if (muxerStarted) throw IllegalStateException("Encoder format changed twice.")
                trackIndex = muxer.addTrack(codec.outputFormat)
                muxer.start()
                muxerStarted = true
                continue
            }
            if (index < 0) return false
            val endOfStream = bufferInfo.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0
            val config = bufferInfo.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0
            try {
                if (!config && bufferInfo.size > 0) {
                    if (!muxerStarted) throw IllegalStateException("Encoder produced data before the format.")
                    val encoded = codec.getOutputBuffer(index)
                        ?: throw IllegalStateException("Missing encoder buffer.")
                    encoded.position(bufferInfo.offset)
                    encoded.limit(bufferInfo.offset + bufferInfo.size)
                    muxer.writeSampleData(trackIndex, encoded, bufferInfo)
                    written += 1
                }
            } finally {
                codec.releaseOutputBuffer(index, false)
            }
            if (endOfStream) return true
        }
    }

    private fun release() {
        if (released) return
        released = true
        try {
            codec.stop()
        } catch (_: Exception) {
        }
        codec.release()
        try {
            if (muxerStarted && !muxerStopped) muxer.stop()
        } catch (_: Exception) {
        }
        muxer.release()
    }

    companion object {
        fun start(file: File, width: Int, height: Int, orientationHint: Int): CapturedVideoWriter {
            if (width <= 0 || height <= 0 || width % 2 != 0 || height % 2 != 0) {
                throw IllegalArgumentException("Camera image dimensions must be even.")
            }
            val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
            try {
                configure(codec, width, height)
                codec.start()
                val muxer = MediaMuxer(file.absolutePath, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
                try {
                    muxer.setOrientationHint(orientationHint)
                } catch (error: Exception) {
                    muxer.release()
                    throw error
                }
                return CapturedVideoWriter(
                    codec,
                    muxer,
                    width,
                    height,
                    videoTrackTransform(orientationHint, width, height),
                )
            } catch (error: Exception) {
                try {
                    codec.release()
                } catch (_: Exception) {
                }
                file.delete()
                throw error
            }
        }

        private fun configure(codec: MediaCodec, width: Int, height: Int) {
            val format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height).apply {
                setInteger(
                    MediaFormat.KEY_COLOR_FORMAT,
                    MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible,
                )
                setInteger(MediaFormat.KEY_BIT_RATE, (width * height * 4).coerceIn(2_000_000, 12_000_000))
                setInteger(MediaFormat.KEY_FRAME_RATE, 30)
                setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
                setInteger(MediaFormat.KEY_PRIORITY, 0)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    setInteger(MediaFormat.KEY_LATENCY, 1)
                }
            }
            try {
                val baseline = MediaFormat(format)
                baseline.setInteger(
                    MediaFormat.KEY_PROFILE,
                    MediaCodecInfo.CodecProfileLevel.AVCProfileBaseline,
                )
                codec.configure(baseline, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            } catch (_: Exception) {
                codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            }
        }
    }
}

private fun copyYuv(source: Image, target: Image, width: Int, height: Int) {
    if (source.planes.size < 3 || target.planes.size < 3) {
        throw IllegalStateException("Expected a YUV420 camera image.")
    }
    target.cropRect = Rect(0, 0, width, height)
    copyPlane(source.planes[0], target.planes[0], width, height)
    copyPlane(source.planes[1], target.planes[1], width / 2, height / 2)
    copyPlane(source.planes[2], target.planes[2], width / 2, height / 2)
}

private fun copyPlane(source: Image.Plane, target: Image.Plane, width: Int, height: Int) {
    if (source.rowStride < width * source.pixelStride || target.rowStride < width * target.pixelStride) {
        throw IllegalStateException("Camera image row stride is shorter than its width.")
    }
    val sourceBuffer = source.buffer.duplicate()
    val targetBuffer = target.buffer.duplicate()
    val sourceBase = sourceBuffer.position()
    val sourceLimit = sourceBuffer.limit()
    val targetBase = targetBuffer.position()
    val targetCapacity = targetBuffer.capacity()
    if (source.pixelStride == 1 && target.pixelStride == 1) {
        for (row in 0 until height) {
            val sourceStart = sourceBase + row * source.rowStride
            val sourceEnd = sourceStart + width
            val targetStart = targetBase + row * target.rowStride
            if (sourceEnd > sourceLimit || targetStart + width > targetCapacity) {
                throw IllegalStateException("Camera image row runs past the end of its buffer.")
            }
            sourceBuffer.limit(sourceEnd)
            sourceBuffer.position(sourceStart)
            targetBuffer.limit(targetCapacity)
            targetBuffer.position(targetStart)
            targetBuffer.put(sourceBuffer)
        }
        return
    }
    for (row in 0 until height) {
        val sourceRow = sourceBase + row * source.rowStride
        val targetRow = targetBase + row * target.rowStride
        for (column in 0 until width) {
            targetBuffer.put(
                targetRow + column * target.pixelStride,
                sourceBuffer.get(sourceRow + column * source.pixelStride),
            )
        }
    }
}
