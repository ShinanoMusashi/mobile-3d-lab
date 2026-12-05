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
    private var failed: String?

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
        lastTimestamp = nil
        startTimestamp = nil
        let link = CADisplayLink(target: self, selector: #selector(tick))
        link.add(to: .main, forMode: .common)
        displayLink = link
    }

    func stop(completion: @escaping (Result<String, Error>) -> Void) {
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
                    completion(.success(outputURL.path))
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
        if lastTimestamp == frame.timestamp { return }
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
        if adaptor.append(buffer, withPresentationTime: time) {
            frameCount += 1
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
        input.transform = videoTransform()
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
        frameCount = 0
        failed = nil
    }
}
