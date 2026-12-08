import AgentKit
import UIKit
import UserNotifications

/// Push (optional): registers for remote notifications while paired, gives the core the device token, and
/// answers notifications (a tap opens its section; Stop everything stops, even with the app in the background).
/// Notifications only arrive once the user has set up their own APNs key on the computer (core/apns.py).
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    let session = AppWiring.makeSession()
    /// Hold to talk: speech to text and the spoken reply, on this iPhone only.
    let voice = VoiceSession.onDevice()
    /// The Apple Watch's line through this phone (its commands, its digest).
    private lazy var watch = PhoneWatchLink(session: session)

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.setNotificationCategories(PushCategories.all)
        // First thing: a watch command may be what launched the app.
        watch.start()
        // After pairing (and on every launch while paired, as Apple asks: the token can change).
        session.afterChange = { [weak self] pairing in
            if pairing != nil {
                self?.registerForPush()
            } else {
                // Forgotten: no more pushes from a computer this phone no longer talks to.
                UIApplication.shared.unregisterForRemoteNotifications()
            }
        }
        if !session.isDemo { registerForPush() }
        return true
    }

    private func registerForPush() {
        Task {
            // Asked once, right after pairing: the moment notifications make sense.
            _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])
            UIApplication.shared.registerForRemoteNotifications()
        }
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        session.registerPush(token: deviceToken, environment: AppWiring.pushEnvironment)
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: any Error) {
        // Unsigned builds and builds without the push entitlement land here; the app works without push.
    }

    // MARK: UNUserNotificationCenterDelegate
    // Nonisolated (the center does not promise the main thread); the work and the completion
    // handler run on the main actor.

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler completionHandler: @escaping () -> Void) {
        let content = response.notification.request.content
        let reply = PushRoute.reply(category: content.categoryIdentifier, action: response.actionIdentifier,
                                    userInfo: content.userInfo)
        nonisolated(unsafe) let done = completionHandler
        Task { @MainActor in
            await self.handle(reply)
            done()
        }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }

    private func handle(_ reply: PushReply) async {
        switch reply {
        case .open(let section):
            session.open(section)
        case .stopAll:
            // Written to the queue first; sent if the line comes up within the background time.
            _ = await session.stopFromNotification(within: 10)
            if UIApplication.shared.applicationState != .active {
                await session.store.stop()
            }
        case .nothing:
            break
        }
    }
}
