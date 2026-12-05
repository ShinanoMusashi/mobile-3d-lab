import ARKit
import AVFoundation
import CoreVideo
import Darwin
import UIKit

enum ArFrameRecorderError: LocalizedError {
    case alreadyRecording
    case noSession
    case noFrames
    case writerFailed(String)

    var errorDescription: String? {
        switch self {
        case .alreadyRecording:
            return "Recording is already in progress."
        case .noSession:
            return "The AR camera is not ready."
        case .noFrames:
            return "No camera frames were recorded."
        case .writerFailed(let message):
            return message
        }
    }
}

private struct RecordedFrame: Encodable {
    let timestamp: Double
    let videoTime: Double
    let imageWidth: Int
    let imageHeight: Int
    let intrinsics: [[Float]]
    let cameraToWorld: [[Float]]
    let trackingState: String
    let trackingReason: String?
}

private struct RecordingMetadata: Encodable {
    let schemaVersion = 1
    let coordinateSystem = "arkit-world-y-up-meters"
    let imageCoordinates = "captured-image-pixels"
    let matrixLayout = "row-major"
    let videoTrackTransform: [Double]
    let frames: [RecordedFrame]
}

struct RecordingPaths {
    let videoPath: String
    let metadataPath: String
}

/// Copies each ARKit camera buffer into an H.264 file. The Flutter overlay is not in the video.
final class ArFrameRecorder: NSObject {
    private var displayLink: CADisplayLink?
    private var writer: AVAssetWriter?
    private var input: AVAssetWriterInput?
    private var adaptor: AVAssetWriterInputPixelBufferAdaptor?
    private var sceneView: ARSCNView?
    private var outputURL: URL?
    private var startTimestamp: TimeInterval?
    private var lastTimestamp: TimeInterval?
    private var frameCount = 0
    private var lastPresentationTime: CMTime?
    private var failed: String?
    private var frames: [RecordedFrame] = []
    private var trackTransform: CGAffineTransform = .identity

    func start() throws {
        guard displayLink == nil, writer == nil else {
            throw ArFrameRecorderError.alreadyRecording
        }
        guard let view = findARView() else {
            throw ArFrameRecorderError.noSession
        }
        sceneView = view
        failed = nil
        frameCount = 0
        frames.removeAll()
        lastTimestamp = nil
        lastPresentationTime = nil
        startTimestamp = nil
        let link = CADisplayLink(target: self, selector: #selector(tick))
        link.add(to: .main, forMode: .common)
        displayLink = link
    }

    func stop(completion: @escaping (Result<RecordingPaths, Error>) -> Void) {
        displayLink?.invalidate()
        displayLink = nil
        if let failed {
            cleanupFile()
            reset()
            completion(.failure(ArFrameRecorderError.writerFailed(failed)))
            return
        }
        guard let writer, let input, frameCount > 0, let outputURL else {
            writer?.cancelWriting()
            cleanupFile()
            reset()
            completion(.failure(ArFrameRecorderError.noFrames))
            return
        }
        input.markAsFinished()
        writer.finishWriting {
            DispatchQueue.main.async {
                if writer.status == .completed {
                    do {
                        let metadataURL = outputURL.deletingPathExtension().appendingPathExtension("frames.json")
                        let transform = self.trackTransform
                        let metadata = RecordingMetadata(
                            videoTrackTransform: [
                                Double(transform.a), Double(transform.b), Double(transform.c),
                                Double(transform.d), Double(transform.tx), Double(transform.ty),
                            ],
                            frames: self.frames
                        )
                        let data = try JSONEncoder().encode(metadata)
                        try data.write(to: metadataURL, options: .atomic)
                        completion(.success(RecordingPaths(
                            videoPath: outputURL.path,
                            metadataPath: metadataURL.path
                        )))
                    } catch {
                        try? FileManager.default.removeItem(at: outputURL)
                        completion(.failure(ArFrameRecorderError.writerFailed(
                            "Could not save frame metadata: \(error.localizedDescription)"
                        )))
                    }
                } else {
                    try? FileManager.default.removeItem(at: outputURL)
                    let message = writer.error?.localizedDescription ?? "Could not finish the video."
                    completion(.failure(ArFrameRecorderError.writerFailed(message)))
                }
                self.reset()
            }
        }
    }

    @objc private func tick() {
        guard let sceneView, let frame = sceneView.session.currentFrame else { return }
        if let lastTimestamp, frame.timestamp <= lastTimestamp { return }
        lastTimestamp = frame.timestamp
        // ARKit reuses this buffer on the next frame, so the writer needs its own copy.
        guard let buffer = copyPixelBuffer(frame.capturedImage) else { return }
        if writer == nil {
            do {
                try prepareWriter(with: buffer)
                startTimestamp = frame.timestamp
            } catch {
                failed = error.localizedDescription
                displayLink?.invalidate()
                displayLink = nil
                return
            }
        }
        guard let input, let adaptor, let startTimestamp, input.isReadyForMoreMediaData else { return }
        let seconds = frame.timestamp - startTimestamp
        guard seconds >= 0 else { return }
        let time = CMTime(seconds: seconds, preferredTimescale: 600)
        if let lastPresentationTime, CMTimeCompare(time, lastPresentationTime) <= 0 { return }
        if adaptor.append(buffer, withPresentationTime: time) {
            lastPresentationTime = time
            frameCount += 1
            frames.append(record(frame, videoTime: CMTimeGetSeconds(time)))
        }
    }

    private func prepareWriter(with buffer: CVPixelBuffer) throws {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("m3l-\(UUID().uuidString).mp4")
        if FileManager.default.fileExists(atPath: url.path) {
            try FileManager.default.removeItem(at: url)
        }
        let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        let width = CVPixelBufferGetWidth(buffer)
        let height = CVPixelBufferGetHeight(buffer)
        let settings: [String: Any] = [
            AVVideoCodecKey: AVVideoCodecType.h264,
            AVVideoWidthKey: width,
            AVVideoHeightKey: height,
        ]
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: settings)
        input.expectsMediaDataInRealTime = true
        trackTransform = videoTransform()
        input.transform = trackTransform
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(
            assetWriterInput: input,
            sourcePixelBufferAttributes: [
                kCVPixelBufferPixelFormatTypeKey as String: CVPixelBufferGetPixelFormatType(buffer),
                kCVPixelBufferWidthKey as String: width,
                kCVPixelBufferHeightKey as String: height,
                kCVPixelBufferIOSurfacePropertiesKey as String: [:] as [String: Any],
            ]
        )
        guard writer.canAdd(input) else {
            throw ArFrameRecorderError.writerFailed("Could not add the video track.")
        }
        writer.add(input)
        guard writer.startWriting() else {
            throw writer.error ?? ArFrameRecorderError.writerFailed("Could not start the video writer.")
        }
        writer.startSession(atSourceTime: .zero)
        self.writer = writer
        self.input = input
        self.adaptor = adaptor
        outputURL = url
    }

    /// Intrinsics describe the unrotated captured-image pixels. Matrices are stored by row.
    private func record(_ frame: ARFrame, videoTime: Double) -> RecordedFrame {
        let camera = frame.camera
        let intrinsics = camera.intrinsics
        let transform = camera.transform
        let trackingState: String
        let trackingReason: String?
        switch camera.trackingState {
        case .normal:
            trackingState = "normal"
            trackingReason = nil
        case .notAvailable:
            trackingState = "notAvailable"
            trackingReason = nil
        case .limited(let reason):
            trackingState = "limited"
            switch reason {
            case .initializing: trackingReason = "initializing"
            case .excessiveMotion: trackingReason = "excessiveMotion"
            case .insufficientFeatures: trackingReason = "insufficientFeatures"
            case .relocalizing: trackingReason = "relocalizing"
            @unknown default: trackingReason = "unknown"
            }
        @unknown default:
            trackingState = "unknown"
            trackingReason = nil
        }
        return RecordedFrame(
            timestamp: frame.timestamp,
            videoTime: videoTime,
            imageWidth: CVPixelBufferGetWidth(frame.capturedImage),
            imageHeight: CVPixelBufferGetHeight(frame.capturedImage),
            intrinsics: (0..<3).map { row in
                [intrinsics.columns.0[row], intrinsics.columns.1[row], intrinsics.columns.2[row]]
            },
            cameraToWorld: (0..<4).map { row in
                [transform.columns.0[row], transform.columns.1[row],
                 transform.columns.2[row], transform.columns.3[row]]
            },
            trackingState: trackingState,
            trackingReason: trackingReason
        )
    }

    /// Back-camera buffers are landscape. Rotate the track so portrait playback is upright.
    private func videoTransform() -> CGAffineTransform {
        let orientation = UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .first { $0.activationState == .foregroundActive }?
            .interfaceOrientation ?? .portrait
        switch orientation {
        case .portrait:
            return CGAffineTransform(rotationAngle: .pi / 2)
        case .portraitUpsideDown:
            return CGAffineTransform(rotationAngle: -.pi / 2)
        case .landscapeLeft:
            return CGAffineTransform(rotationAngle: .pi)
        case .landscapeRight:
            return .identity
        default:
            return CGAffineTransform(rotationAngle: .pi / 2)
        }
    }

    private func findARView() -> ARSCNView? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        for scene in scenes {
            for window in scene.windows {
                if let found = findARView(in: window) {
                    return found
                }
            }
        }
        return nil
    }

    private func findARView(in view: UIView) -> ARSCNView? {
        if let sceneView = view as? ARSCNView {
            return sceneView
        }
        for subview in view.subviews {
            if let found = findARView(in: subview) {
                return found
            }
        }
        return nil
    }

    private func copyPixelBuffer(_ source: CVPixelBuffer) -> CVPixelBuffer? {
        let width = CVPixelBufferGetWidth(source)
        let height = CVPixelBufferGetHeight(source)
        let format = CVPixelBufferGetPixelFormatType(source)
        let attributes = [
            kCVPixelBufferIOSurfacePropertiesKey: [:] as CFDictionary,
            kCVPixelBufferMetalCompatibilityKey: true,
        ] as CFDictionary
        var destination: CVPixelBuffer?
        guard CVPixelBufferCreate(
            kCFAllocatorDefault,
            width,
            height,
            format,
            attributes,
            &destination
        ) == kCVReturnSuccess, let destination else {
            return nil
        }

        CVPixelBufferLockBaseAddress(source, .readOnly)
        CVPixelBufferLockBaseAddress(destination, [])
        defer {
            CVPixelBufferUnlockBaseAddress(destination, [])
            CVPixelBufferUnlockBaseAddress(source, .readOnly)
        }

        let planeCount = CVPixelBufferGetPlaneCount(source)
        if planeCount == 0 {
            guard copyPacked(from: source, to: destination, height: height) else { return nil }
            return destination
        }
        for plane in 0..<planeCount {
            guard copyPlane(plane, from: source, to: destination) else { return nil }
        }
        return destination
    }

    private func copyPacked(from source: CVPixelBuffer, to destination: CVPixelBuffer, height: Int) -> Bool {
        guard let sourceAddress = CVPixelBufferGetBaseAddress(source),
              let destinationAddress = CVPixelBufferGetBaseAddress(destination) else {
            return false
        }
        let sourceRow = CVPixelBufferGetBytesPerRow(source)
        let destinationRow = CVPixelBufferGetBytesPerRow(destination)
        let rowBytes = min(sourceRow, destinationRow)
        for row in 0..<height {
            memcpy(
                destinationAddress.advanced(by: row * destinationRow),
                sourceAddress.advanced(by: row * sourceRow),
                rowBytes
            )
        }
        return true
    }

    private func copyPlane(_ plane: Int, from source: CVPixelBuffer, to destination: CVPixelBuffer) -> Bool {
        guard let sourceAddress = CVPixelBufferGetBaseAddressOfPlane(source, plane),
              let destinationAddress = CVPixelBufferGetBaseAddressOfPlane(destination, plane) else {
            return false
        }
        let height = CVPixelBufferGetHeightOfPlane(source, plane)
        let sourceRow = CVPixelBufferGetBytesPerRowOfPlane(source, plane)
        let destinationRow = CVPixelBufferGetBytesPerRowOfPlane(destination, plane)
        let rowBytes = min(sourceRow, destinationRow)
        for row in 0..<height {
            memcpy(
                destinationAddress.advanced(by: row * destinationRow),
                sourceAddress.advanced(by: row * sourceRow),
                rowBytes
            )
        }
        return true
    }

    private func cleanupFile() {
        if let outputURL {
            try? FileManager.default.removeItem(at: outputURL)
        }
    }

    private func reset() {
        writer = nil
        input = nil
        adaptor = nil
        sceneView = nil
        outputURL = nil
        startTimestamp = nil
        lastTimestamp = nil
        lastPresentationTime = nil
        frameCount = 0
        frames.removeAll()
        trackTransform = .identity
        failed = nil
    }
}
