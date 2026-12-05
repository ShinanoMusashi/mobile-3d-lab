package com.example.mobile_3d_lab_gui

/**
 * Shared frame-metadata geometry.
 *
 * World axes match ARKit and ARCore: Y up, meters. The camera looks along -Z, with
 * +X to the right and +Y up in the unrotated image. [videoTrackTransform] uses the
 * same quarter-turns as the MP4 track matrix and the depth script.
 */
internal data class RecordedFrame(
    val timestamp: Double,
    val videoTime: Double,
    val imageWidth: Int,
    val imageHeight: Int,
    val intrinsics: List<List<Double>>,
    val cameraToWorld: List<List<Double>>,
    val trackingState: String,
    val trackingReason: String?,
)

internal fun orientationHint(sensorOrientation: Int, displayRotationDegrees: Int): Int {
    val hint = ((sensorOrientation - displayRotationDegrees) % 360 + 360) % 360
    if (hint != 0 && hint != 90 && hint != 180 && hint != 270) {
        throw IllegalArgumentException("Camera orientation $hint is not a quarter turn.")
    }
    return hint
}

/** Clockwise display rotation stored like a CGAffineTransform: a, b, c, d, tx, ty. */
internal fun videoTrackTransform(orientationHint: Int, width: Int, height: Int): List<Double> {
    val imageWidth = width.toDouble()
    val imageHeight = height.toDouble()
    return when (orientationHint) {
        0 -> listOf(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        90 -> listOf(0.0, 1.0, -1.0, 0.0, imageHeight, 0.0)
        180 -> listOf(-1.0, 0.0, 0.0, -1.0, imageWidth, imageHeight)
        270 -> listOf(0.0, -1.0, 1.0, 0.0, 0.0, imageWidth)
        else -> throw IllegalArgumentException("Camera orientation $orientationHint is not a quarter turn.")
    }
}

/** ARCore Pose.toMatrix is column-major camera-to-world. */
internal fun rowMajorCameraToWorld(columnMajor: FloatArray): List<List<Double>> {
    require(columnMajor.size >= 16)
    return List(4) { row ->
        List(4) { column -> columnMajor[column * 4 + row].toDouble() }
    }
}

internal fun intrinsicsMatrix(fx: Float, fy: Float, cx: Float, cy: Float): List<List<Double>> {
    return listOf(
        listOf(fx.toDouble(), 0.0, cx.toDouble()),
        listOf(0.0, fy.toDouble(), cy.toDouble()),
        listOf(0.0, 0.0, 1.0),
    )
}

/** Quantize an elapsed camera timestamp onto the 1/600 s video timescale. */
internal fun videoTicks(elapsedNs: Long): Long {
    require(elapsedNs >= 0L)
    return (elapsedNs * 600L + 500_000_000L) / 1_000_000_000L
}

internal fun presentationTimeUs(ticks: Long): Long {
    require(ticks >= 0L)
    return (ticks * 1_000_000L + 300L) / 600L
}
