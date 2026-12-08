#if os(iOS)
import AVFoundation
import AgentKit
import SwiftUI
import VisionKit

/// The camera, looking for the pairing QR code the desktop app shows (`personalagent://pair?…`). The first
/// such code ends it.
struct QRScanSheet: View {
    let found: (String) -> Void
    @Environment(\.dismiss) private var dismiss

    /// This phone can scan (VisionKit's data scanner needs an A12 or newer).
    static var isSupported: Bool { DataScannerViewController.isSupported }

    /// Asks for the camera the first time; `false` when the user said no before (or it is restricted).
    static func cameraAllowed() async -> Bool {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized: true
        case .notDetermined: await AVCaptureDevice.requestAccess(for: .video)
        default: false
        }
    }

    var body: some View {
        NavigationStack {
            Scanner(found: found)
                .ignoresSafeArea()
                .overlay(alignment: .bottom) {
                    Text("Point at the QR code on your computer's screen.")
                        .font(TypeScale.subhead.weight(.medium))
                        .foregroundStyle(Ink.onScrim)
                        .padding(.horizontal, Theme.Space.s2)
                        .padding(.vertical, 10)
                        .background(Ink.scrim, in: .capsule)
                        .padding(.bottom, Theme.Space.s3)
                }
                .navigationTitle("Scan to pair")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { dismiss() }
                    }
                }
        }
    }
}

/// `DataScannerViewController` for QR codes, reporting the first pairing-link payload once.
private struct Scanner: UIViewControllerRepresentable {
    let found: (String) -> Void

    func makeUIViewController(context: Context) -> DataScannerViewController {
        let scanner = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])],
                                                qualityLevel: .balanced, isHighlightingEnabled: true)
        scanner.delegate = context.coordinator
        try? scanner.startScanning()
        return scanner
    }

    func updateUIViewController(_ scanner: DataScannerViewController, context: Context) {}

    static func dismantleUIViewController(_ scanner: DataScannerViewController, coordinator: Coordinator) {
        scanner.stopScanning()
    }

    func makeCoordinator() -> Coordinator { Coordinator(found: found) }

    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        private let found: (String) -> Void
        private var done = false

        init(found: @escaping (String) -> Void) {
            self.found = found
        }

        func dataScanner(_ scanner: DataScannerViewController, didAdd added: [RecognizedItem], allItems: [RecognizedItem]) {
            guard !done else { return }
            for item in added {
                guard case .barcode(let code) = item, let text = code.payloadStringValue,
                      text.lowercased().hasPrefix("\(Pairing.scheme)://") else { continue }
                done = true
                scanner.stopScanning()
                found(text)
                return
            }
        }
    }
}
#endif
