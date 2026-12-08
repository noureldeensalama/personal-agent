import SwiftUI

@main
struct PersonalAgentApp: App {
    /// Owns the session: a notification's Stop can launch the app with no screen.
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        WindowGroup {
            AppHome(session: delegate.session, voice: delegate.voice)
        }
    }
}
