import Foundation
import UserNotifications

/// Which APNs the device token belongs to: a debug build talks to the sandbox, an App Store or
/// TestFlight build to production. The app reads it from its build setting `PA_PUSH_ENV`.
public enum PushEnvironment: String, Sendable, Codable {
    case development, production
}

extension Request {
    /// `{"cmd":"app_do","action":"push_register","id","token":<hex>,"env":"development"|"production"}`:
    /// where the core sends this phone's notifications (`core/apns.py`; push is optional and only works once
    /// the user has put their own APNs key on the computer). Never queued (it goes over a live line).
    public static func pushRegister(token: Data, environment: PushEnvironment, requestId: String) -> Request {
        .act(action: "push_register", requestId: requestId, target: nil,
             fields: ["token": .string(token.hexString), "env": .string(environment.rawValue)])
    }
}

extension Data {
    /// Lowercase hex, two digits a byte (how APNs device tokens are written).
    public var hexString: String {
        map { String(format: "%02x", $0) }.joined()
    }
}

/// A place in the app a notification opens; the push's `userInfo["section"]`.
public enum PushSection: String, Sendable, CaseIterable {
    case needsYou, chat, activity, status
}

/// The notification kinds the core sends (`aps.category`, `core/apns.py`).
public enum PushCategory: String, Sendable, CaseIterable {
    /// The agent asks to do something: opens Needs you. Approving needs Face ID and the action on screen.
    case approval = "APPROVAL"
    /// The same, with the approval's id (`target`) beside it: still opened, never approved from the lock screen.
    case approvalAct = "APPROVAL_ACT"
    /// Something is running the user may want stopped: Stop everything right from the notification.
    case stop = "STOP"
    /// Something finished: no actions.
    case done = "DONE"
    /// A reminder: opens the app.
    case reminder = "REMINDER"

    /// Where a tap on it opens when the push names no section.
    public var home: PushSection {
        switch self {
        case .approval, .approvalAct: .needsYou
        case .stop: .status
        case .done: .activity
        case .reminder: .chat
        }
    }
}

/// The buttons on a notification.
public enum PushAction: String, Sendable {
    /// Opens the app at the notification's section.
    case review = "REVIEW"
    /// Stops everything, even from the lock screen without opening the app.
    case stopAll = "STOP_ALL"
}

/// The categories to register with `UNUserNotificationCenter` at launch.
///
/// Only Stop acts without the app: approving needs Face ID and the exact action in front of the user,
/// so an approval's only button opens the app.
public enum PushCategories {
    public static var all: Set<UNNotificationCategory> {
        let review = UNNotificationAction(identifier: PushAction.review.rawValue, title: "Review", options: [.foreground])
        let stop = UNNotificationAction(identifier: PushAction.stopAll.rawValue, title: "Stop everything", options: [.destructive])
        func category(_ kind: PushCategory, _ actions: [UNNotificationAction]) -> UNNotificationCategory {
            UNNotificationCategory(identifier: kind.rawValue, actions: actions, intentIdentifiers: [])
        }
        return [
            category(.approval, [review]),
            category(.approvalAct, [review]),
            category(.stop, [stop]),
            category(.done, []),
            category(.reminder, []),
        ]
    }
}

/// What a notification response does.
public enum PushReply: Sendable, Equatable {
    /// Open the app at this section.
    case open(PushSection)
    /// Stop everything (queued first; sent at once if the line comes up).
    case stopAll
    /// Dismissed: nothing.
    case nothing
}

/// Turns a notification response into what the app does (pure: the app delegate reads the response's
/// category, action and `userInfo` and acts on the answer).
public enum PushRoute {
    /// `UNNotificationDefaultActionIdentifier`: the user tapped the notification itself.
    public static let tap = "com.apple.UNNotificationDefaultActionIdentifier"
    /// `UNNotificationDismissActionIdentifier`.
    public static let dismiss = "com.apple.UNNotificationDismissActionIdentifier"

    public static func reply(category: String, action: String, userInfo: [AnyHashable: Any]) -> PushReply {
        switch action {
        case PushAction.stopAll.rawValue:
            return .stopAll
        case dismiss:
            return .nothing
        default:
            // A tap, Review, or a button from a newer core this build does not know: open, never act.
            return .open(section(category: category, userInfo: userInfo))
        }
    }

    /// The section the push names, else its category's own place, else Chat.
    public static func section(category: String, userInfo: [AnyHashable: Any]) -> PushSection {
        if let named = userInfo["section"] as? String, let section = PushSection(rawValue: named) { return section }
        return PushCategory(rawValue: category)?.home ?? .chat
    }
}
