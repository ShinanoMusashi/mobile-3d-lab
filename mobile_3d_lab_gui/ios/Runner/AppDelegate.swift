import Flutter
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  private let frameRecorder = ArFrameRecorder()

  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
    let channel = FlutterMethodChannel(
      name: "m3l/recorder",
      binaryMessenger: engineBridge.applicationRegistrar.messenger()
    )
    channel.setMethodCallHandler { [weak self] call, result in
      guard let self else {
        result(FlutterError(code: "recorder", message: "The recorder is gone.", details: nil))
        return
      }
      switch call.method {
      case "start":
        do {
          try self.frameRecorder.start()
          result(nil)
        } catch {
          result(FlutterError(code: "recorder", message: error.localizedDescription, details: nil))
        }
      case "stop":
        self.frameRecorder.stop { stopResult in
          switch stopResult {
          case .success(let paths):
            result(["videoPath": paths.videoPath, "metadataPath": paths.metadataPath])
          case .failure(let error):
            result(FlutterError(code: "recorder", message: error.localizedDescription, details: nil))
          }
        }
      default:
        result(FlutterMethodNotImplemented)
      }
    }
  }
}
