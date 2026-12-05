package com.example.mobile_3d_lab_gui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class FrameGeometryTest {
    @Test
    fun portraitBackCameraUsesTheSameQuarterTurnAsIos() {
        assertEquals(90, orientationHint(sensorOrientation = 90, displayRotationDegrees = 0))
        assertEquals(
            listOf(0.0, 1.0, -1.0, 0.0, 1080.0, 0.0),
            videoTrackTransform(90, width = 1920, height = 1080),
        )
    }

    @Test
    fun upsideDownAndLandscapeRotationsStayOnQuarterTurns() {
        assertEquals(270, orientationHint(sensorOrientation = 90, displayRotationDegrees = 180))
        assertEquals(
            listOf(0.0, -1.0, 1.0, 0.0, 0.0, 1920.0),
            videoTrackTransform(270, width = 1920, height = 1080),
        )
        assertEquals(0, orientationHint(sensorOrientation = 90, displayRotationDegrees = 90))
        assertEquals(
            listOf(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
            videoTrackTransform(0, width = 1920, height = 1080),
        )
        assertEquals(180, orientationHint(sensorOrientation = 90, displayRotationDegrees = 270))
        assertEquals(
            listOf(-1.0, 0.0, 0.0, -1.0, 1920.0, 1080.0),
            videoTrackTransform(180, width = 1920, height = 1080),
        )
    }

    @Test
    fun rowMajorMatrixKeepsTranslationInTheLastColumn() {
        val columnMajor = FloatArray(16) { index -> index.toFloat() }
        val rows = rowMajorCameraToWorld(columnMajor)
        assertEquals(listOf(0.0, 4.0, 8.0, 12.0), rows[0])
        assertEquals(listOf(1.0, 5.0, 9.0, 13.0), rows[1])
        assertEquals(listOf(3.0, 7.0, 11.0, 15.0), rows[3])
    }

    @Test
    fun intrinsicsUseTheSensorPixelOrigin() {
        assertEquals(
            listOf(
                listOf(1100.0, 0.0, 960.0),
                listOf(0.0, 1100.0, 540.0),
                listOf(0.0, 0.0, 1.0),
            ),
            intrinsicsMatrix(fx = 1100f, fy = 1100f, cx = 960f, cy = 540f),
        )
    }

    @Test
    fun videoTimeUsesTheSame600HzTimescaleAsIos() {
        assertEquals(0L, videoTicks(0))
        assertEquals(600L, videoTicks(1_000_000_000L))
        assertEquals(0L, presentationTimeUs(0))
        assertEquals(1_000_000L, presentationTimeUs(600))
    }

    @Test
    fun rejectsOrientationsThatAreNotQuarterTurns() {
        assertThrows(IllegalArgumentException::class.java) {
            orientationHint(sensorOrientation = 45, displayRotationDegrees = 0)
        }
        assertThrows(IllegalArgumentException::class.java) {
            videoTrackTransform(45, width = 640, height = 480)
        }
    }
}
