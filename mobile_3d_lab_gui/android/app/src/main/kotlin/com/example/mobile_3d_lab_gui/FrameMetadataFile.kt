package com.example.mobile_3d_lab_gui

import org.json.JSONArray
import org.json.JSONObject
import java.io.File

internal fun writeFrameMetadata(destination: File, transform: List<Double>, frames: List<RecordedFrame>) {
    require(frames.isNotEmpty())
    val root = JSONObject()
    root.put("schemaVersion", 1)
    root.put("coordinateSystem", "arcore-world-y-up-meters")
    root.put("imageCoordinates", "captured-image-pixels")
    root.put("matrixLayout", "row-major")
    root.put("videoTrackTransform", jsonDoubles(transform))
    val encodedFrames = JSONArray()
    for (frame in frames) {
        val item = JSONObject()
        item.put("timestamp", frame.timestamp)
        item.put("videoTime", frame.videoTime)
        item.put("imageWidth", frame.imageWidth)
        item.put("imageHeight", frame.imageHeight)
        item.put("intrinsics", jsonMatrix(frame.intrinsics))
        item.put("cameraToWorld", jsonMatrix(frame.cameraToWorld))
        item.put("trackingState", frame.trackingState)
        item.put("trackingReason", frame.trackingReason ?: JSONObject.NULL)
        encodedFrames.put(item)
    }
    root.put("frames", encodedFrames)
    val partial = File(destination.parentFile, "${destination.name}.partial")
    partial.writeText(root.toString(), Charsets.UTF_8)
    if (destination.exists() && !destination.delete()) {
        partial.delete()
        throw IllegalStateException("Could not save frame metadata.")
    }
    if (!partial.renameTo(destination)) {
        partial.delete()
        throw IllegalStateException("Could not save frame metadata.")
    }
}

private fun jsonDoubles(values: List<Double>): JSONArray {
    val array = JSONArray()
    for (value in values) array.put(value)
    return array
}

private fun jsonMatrix(rows: List<List<Double>>): JSONArray {
    val array = JSONArray()
    for (row in rows) array.put(jsonDoubles(row))
    return array
}
