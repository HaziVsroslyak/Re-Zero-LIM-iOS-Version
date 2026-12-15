import SwiftUI
import UIKit
import AVFoundation
import Capacitor

public struct CapacitorView: UIViewControllerRepresentable {
    public func makeUIViewController(context: Context) -> CAPBridgeViewController {
        RezelosBridgeViewController()
    }

    public func updateUIViewController(_ vc: CAPBridgeViewController, context: Context) {}
}

public class RezelosBridgeViewController: CAPBridgeViewController {
    override open func capacitorDidLoad() {
        super.capacitorDidLoad()
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.playback, mode: .default, options: [.mixWithOthers])
            try session.setActive(true)
        } catch {
            CAPLog.print("⚡️ AVAudioSession setup error: \(error)")
        }
        bridge?.registerPluginInstance(NativeMoviePlugin())
    }
}

private final class MovieOverlayView: UIView {
    let playerLayer: AVPlayerLayer
    let skipButton: UIButton

    init(frame: CGRect, player: AVPlayer, onSkip: @escaping () -> Void) {
        self.playerLayer = AVPlayerLayer(player: player)
        self.skipButton = UIButton(type: .system)
        super.init(frame: frame)

        backgroundColor = .black
        autoresizingMask = [.flexibleWidth, .flexibleHeight]

        playerLayer.videoGravity = .resizeAspect
        playerLayer.frame = bounds
        layer.addSublayer(playerLayer)

        if #available(iOS 15.0, *) {
            var config = UIButton.Configuration.filled()
            config.title = "Пропустить ▸▸"
            config.baseForegroundColor = .white
            config.baseBackgroundColor = UIColor(white: 0.1, alpha: 0.72)
            config.cornerStyle = .capsule
            config.contentInsets = NSDirectionalEdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16)
            config.background.strokeColor = UIColor(white: 1.0, alpha: 0.35)
            config.background.strokeWidth = 1
            skipButton.configuration = config
        } else {
            skipButton.setTitle("Пропустить ▸▸", for: .normal)
            skipButton.setTitleColor(.white, for: .normal)
            skipButton.titleLabel?.font = UIFont.systemFont(ofSize: 15, weight: .semibold)
            skipButton.backgroundColor = UIColor(white: 0.1, alpha: 0.72)
            skipButton.layer.cornerRadius = 18
            skipButton.layer.borderWidth = 1
            skipButton.layer.borderColor = UIColor(white: 1.0, alpha: 0.35).cgColor
        }
        skipButton.translatesAutoresizingMaskIntoConstraints = false
        skipButton.addAction(UIAction { _ in onSkip() }, for: .touchUpInside)
        addSubview(skipButton)

        NSLayoutConstraint.activate([
            skipButton.trailingAnchor.constraint(equalTo: safeAreaLayoutGuide.trailingAnchor, constant: -16),
            skipButton.bottomAnchor.constraint(equalTo: safeAreaLayoutGuide.bottomAnchor, constant: -18)
        ])
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func layoutSubviews() {
        super.layoutSubviews()
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        playerLayer.frame = bounds
        CATransaction.commit()
    }
}

@objc(NativeMoviePlugin)
public final class NativeMoviePlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "NativeMoviePlugin"
    public let jsName = "NativeMovie"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "play", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "stop", returnType: CAPPluginReturnPromise)
    ]

    private var player: AVPlayer?
    private var overlayView: MovieOverlayView?
    private var pendingCall: CAPPluginCall?
    private var endObserver: NSObjectProtocol?
    private var failObserver: NSObjectProtocol?
    private var statusObservation: NSKeyValueObservation?
    private var timeObserver: Any?

    private func resolveMovieURL(name: String, preferredExt: String) -> URL? {
        let cleanExt = preferredExt.hasPrefix(".") ? String(preferredExt.dropFirst()) : preferredExt
        var exts: [String] = []
        for e in [cleanExt, "mp4", "m4v", "mov", "webm"] where !e.isEmpty && !exts.contains(e) {
            exts.append(e)
        }
        for e in exts {
            if let u = Bundle.main.url(forResource: name, withExtension: e, subdirectory: "public/movie") {
                return u
            }
            if let res = Bundle.main.resourceURL {
                let candidate = res.appendingPathComponent("public/movie/\(name).\(e)")
                if FileManager.default.fileExists(atPath: candidate.path) {
                    return candidate
                }
            }
        }
        return nil
    }

    private func teardown(reason: String) {
        if let obs = timeObserver, let p = player {
            p.removeTimeObserver(obs)
        }
        timeObserver = nil

        if let obs = endObserver { NotificationCenter.default.removeObserver(obs) }
        endObserver = nil

        if let obs = failObserver { NotificationCenter.default.removeObserver(obs) }
        failObserver = nil

        statusObservation?.invalidate()
        statusObservation = nil

        player?.pause()
        player?.replaceCurrentItem(with: nil)
        player = nil

        overlayView?.removeFromSuperview()
        overlayView = nil

        if let call = pendingCall {
            pendingCall = nil
            call.resolve(["ended": true, "reason": reason])
        }
    }

    @objc public func play(_ call: CAPPluginCall) {
        guard let name = call.getString("name"), !name.isEmpty else {
            call.resolve(["ended": true, "reason": "empty"])
            return
        }
        let ext = call.getString("ext") ?? "mp4"
        guard let url = resolveMovieURL(name: name, preferredExt: ext) else {
            CAPLog.print("⚡️ NativeMovie: file not found for \(name) (ext=\(ext))")
            call.resolve(["ended": true, "reason": "missing"])
            return
        }

        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            self.teardown(reason: "replaced")

            guard let hostView = self.bridge?.viewController?.view else {
                call.resolve(["ended": true, "reason": "no_view"])
                return
            }

            self.pendingCall = call
            let item = AVPlayerItem(url: url)
            let avPlayer = AVPlayer(playerItem: item)
            avPlayer.automaticallyWaitsToMinimizeStalling = false
            self.player = avPlayer

            let overlay = MovieOverlayView(frame: hostView.bounds, player: avPlayer) { [weak self] in
                self?.teardown(reason: "skipped")
            }
            hostView.addSubview(overlay)
            self.overlayView = overlay

            self.endObserver = NotificationCenter.default.addObserver(
                forName: .AVPlayerItemDidPlayToEndTime,
                object: item,
                queue: .main
            ) { [weak self] _ in
                self?.teardown(reason: "ended")
            }

            self.failObserver = NotificationCenter.default.addObserver(
                forName: .AVPlayerItemFailedToPlayToEndTime,
                object: item,
                queue: .main
            ) { [weak self] _ in
                self?.teardown(reason: "failed")
            }

            self.statusObservation = item.observe(\.status, options: [.new]) { [weak self] observed, _ in
                if observed.status == .failed {
                    DispatchQueue.main.async {
                        self?.teardown(reason: "load_failed")
                    }
                }
            }

            let interval = CMTime(seconds: 0.25, preferredTimescale: 600)
            self.timeObserver = avPlayer.addPeriodicTimeObserver(forInterval: interval, queue: .main) { [weak self] time in
                let sec = CMTimeGetSeconds(time)
                if sec.isFinite {
                    self?.notifyListeners("time", data: ["currentTime": sec])
                }
            }

            avPlayer.play()
        }
    }

    @objc public func stop(_ call: CAPPluginCall) {
        DispatchQueue.main.async { [weak self] in
            self?.teardown(reason: "stopped")
            call.resolve(["stopped": true])
        }
    }
}
