import Foundation

/// STATE: the app document the core builds (`core/app_state.py`), read with `{"cmd":"app_state"}` and kept
/// current with `app_delta` frames.
///
/// Decoding is lenient: unknown keys are ignored, and a missing key, a null or a
/// value of the wrong type gives the default (`""`, `0`, `false`, `[]`, an empty
/// object). A list element that does not decode is dropped, the rest kept.
/// Keys are the contract's snake_case, mapped in each `CodingKeys`; use a plain
/// `JSONDecoder` / `JSONEncoder` (no key strategy). Times are epoch seconds as `Double`.
public struct AppState: Codable, Sendable, Equatable {
    public var at: Double = 0
    public var lastSeen: Double = 0
    public var today = Today()
    public var strip = Strip()
    public var memory = Memory()
    /// The newest message cards (what went to the phone), newest first, without their bodies.
    public var cards: [MessageCard] = []
    public var health = Health()
    /// Parts of STATE the app does not model yet, kept untyped (`.null` when absent).
    public var stage: JSONValue = .null
    public var life: JSONValue = .null

    public init() {}

    /// The agent's display name, as the user set it on the computer; `""` until the core has said.
    public var agentName: String { health.settings.agentName }

    enum CodingKeys: String, CodingKey, CaseIterable {
        case at, lastSeen = "last_seen", today, strip, memory, cards, health, stage, life
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        at = c.lenient(.at, or: at)
        lastSeen = c.lenient(.lastSeen, or: lastSeen)
        today = c.lenient(.today, or: today)
        strip = c.lenient(.strip, or: strip)
        memory = c.lenient(.memory, or: memory)
        cards = c.list(.cards)
        health = c.lenient(.health, or: health)
        stage = c.lenient(.stage, or: stage)
        life = c.lenient(.life, or: life)
    }
}

// MARK: - Delta

extension AppState {
    /// Applies an `app_delta`: each top-level key replaces that whole part of STATE.
    /// Unknown keys are ignored. A value that does not decode throws, and then
    /// nothing is applied (the state is left as it was).
    public mutating func apply(delta: [String: JSONValue]) throws {
        var next = self
        for (key, value) in delta {
            guard let part = CodingKeys(rawValue: key) else { continue }
            switch part {
            case .at: next.at = try value.decode(Double.self)
            case .lastSeen: next.lastSeen = try value.decode(Double.self)
            case .today: next.today = try value.decode(Today.self)
            case .strip: next.strip = try value.decode(Strip.self)
            case .memory: next.memory = try value.decode(Memory.self)
            case .cards: next.cards = try value.decode([Lossy<MessageCard>].self).compactMap(\.value)
            case .health: next.health = try value.decode(Health.self)
            case .stage: next.stage = value
            case .life: next.life = value
            }
        }
        self = next
    }
}

// MARK: - today

extension AppState {
    public struct Today: Codable, Sendable, Equatable {
        /// `YYYY-MM-DD`.
        public var date = ""
        public var next = Next()
        public var events: [Event] = []
        public var reminders: [Reminder] = []
        /// Today's three things, when the user picked them.
        public var today3: [Pick] = []

        public init() {}

        enum CodingKeys: String, CodingKey { case date, next, events, reminders, today3 }

        public init(from decoder: any Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            date = c.lenient(.date, or: date)
            next = c.lenient(.next, or: next)
            events = c.list(.events)
            reminders = c.list(.reminders)
            today3 = c.list(.today3)
        }

        /// The one line the agent picked for "what's next" today; empty when it picked none.
        public struct Next: Codable, Sendable, Equatable {
            public var line = ""
            public var why = ""
            public var at: Double = 0
            public var by = ""

            public init() {}

            enum CodingKeys: String, CodingKey { case line, why, at, by }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                line = c.lenient(.line, or: line)
                why = c.lenient(.why, or: why)
                at = c.lenient(.at, or: at)
                by = c.lenient(.by, or: by)
            }
        }

        public struct Event: Codable, Sendable, Equatable {
            public var id = ""
            public var start: Double = 0
            public var end: Double = 0
            public var title = ""
            /// `where` in the contract.
            public var place = ""
            public var calendar = ""

            public init() {}

            enum CodingKeys: String, CodingKey { case id, start, end, title, place = "where", calendar }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                id = c.lenient(.id, or: id)
                start = c.lenient(.start, or: start)
                end = c.lenient(.end, or: end)
                title = c.lenient(.title, or: title)
                place = c.lenient(.place, or: place)
                calendar = c.lenient(.calendar, or: calendar)
            }
        }

        public struct Reminder: Codable, Sendable, Equatable {
            public var id = ""
            public var when: Double = 0
            public var text = ""
            /// `due` or `upcoming`.
            public var state = ""

            public init() {}

            enum CodingKeys: String, CodingKey { case id, when, text, state }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                id = c.lenient(.id, or: id)
                when = c.lenient(.when, or: when)
                text = c.lenient(.text, or: text)
                state = c.lenient(.state, or: state)
            }
        }

        /// One of today's three things.
        public struct Pick: Codable, Sendable, Equatable {
            public var n = 0
            public var text = ""
            public var done = false

            public init() {}

            enum CodingKeys: String, CodingKey { case n, text, done }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                n = c.lenient(.n, or: n)
                text = c.lenient(.text, or: text)
                done = c.lenient(.done, or: done)
            }
        }
    }
}

// MARK: - strip

extension AppState {
    public struct Strip: Codable, Sendable, Equatable {
        public var live: [Live] = []
        public var needsYou: [NeedsYou] = []
        public var away: [Away] = []

        public init() {}

        enum CodingKeys: String, CodingKey { case live, needsYou = "needs_you", away }

        public init(from decoder: any Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            live = c.list(.live)
            needsYou = c.list(.needsYou)
            away = c.list(.away)
        }

        /// Something the agent is doing right now.
        public struct Live: Codable, Sendable, Equatable {
            public var id = ""
            /// `turn`, `task` or `job`.
            public var kind = ""
            public var title = ""
            public var step = ""
            public var started: Double = 0
            public var stepsDone = 0
            public var stepsTotal = 0
            public var canStop = false

            public init() {}

            enum CodingKeys: String, CodingKey {
                case id, kind, title, step, started, stepsDone = "steps_done", stepsTotal = "steps_total", canStop = "can_stop"
            }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                id = c.lenient(.id, or: id)
                kind = c.lenient(.kind, or: kind)
                title = c.lenient(.title, or: title)
                step = c.lenient(.step, or: step)
                started = c.lenient(.started, or: started)
                stepsDone = c.lenient(.stepsDone, or: stepsDone)
                stepsTotal = c.lenient(.stepsTotal, or: stepsTotal)
                canStop = c.lenient(.canStop, or: canStop)
            }
        }

        /// One thing waiting on the user: an approval (`appr:<id>`) or a question (`q:<id>`).
        public struct NeedsYou: Codable, Sendable, Equatable, Identifiable {
            public var id = ""
            /// `approval` or `question`.
            public var kind = ""
            public var title = ""
            /// Approvals: `low`, `medium` or `high`.
            public var risk = ""
            /// Approvals: when the core denies it by itself (0 = no expiry).
            public var expires: Double = 0
            /// Approvals: when it was raised (0 = not said).
            public var created: Double = 0
            /// Questions: the answers to offer.
            public var options: [String] = []
            /// Approvals: exactly what will happen (the command, the email, the file), word for word.
            public var detail = ""

            public init() {}

            enum CodingKeys: String, CodingKey { case id, kind, title, risk, expires, created, options, detail }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                id = c.lenient(.id, or: id)
                kind = c.lenient(.kind, or: kind)
                title = c.lenient(.title, or: title)
                risk = c.lenient(.risk, or: risk)
                expires = c.lenient(.expires, or: expires)
                created = c.lenient(.created, or: created)
                options = c.list(.options)
                detail = c.lenient(.detail, or: detail)
            }
        }

        /// What happened while the user was away.
        public struct Away: Codable, Sendable, Equatable {
            public var at: Double = 0
            /// `task`, `alarm`, `learned`, `job` or `note`.
            public var kind = ""
            public var title = ""
            public var text = ""
            /// What it points at: `card:<id>`, `task:<id>`, … or `""`.
            public var ref = ""

            public init() {}

            enum CodingKeys: String, CodingKey { case at, kind, title, text, ref }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                at = c.lenient(.at, or: at)
                kind = c.lenient(.kind, or: kind)
                title = c.lenient(.title, or: title)
                text = c.lenient(.text, or: text)
                ref = c.lenient(.ref, or: ref)
            }
        }
    }
}

// MARK: - memory

extension AppState {
    public struct Memory: Codable, Sendable, Equatable {
        public var files: [File] = []

        public init() {}

        enum CodingKeys: String, CodingKey { case files }

        public init(from decoder: any Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            files = c.list(.files)
        }

        public struct File: Codable, Sendable, Equatable, Identifiable {
            public var id = ""
            public var title = ""
            public var facts = 0
            public var updated: Double = 0

            public init() {}

            enum CodingKeys: String, CodingKey { case id, title, facts, updated }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                id = c.lenient(.id, or: id)
                title = c.lenient(.title, or: title)
                facts = c.lenient(.facts, or: facts)
                updated = c.lenient(.updated, or: updated)
            }
        }
    }
}

// MARK: - cards

extension AppState {
    /// One message the core sent to the phone, kept as a card (`core/msg_cards.py`). The list in STATE has no
    /// body: `app_get card` reads one whole.
    public struct MessageCard: Codable, Sendable, Equatable, Identifiable {
        public var id = ""
        public var at: Double = 0
        public var kind = ""
        /// `needsYou`, `chat`, `activity` or `status`: where a tap on its notification opens.
        public var section = ""
        public var headline = ""
        public var detail = ""
        /// Only in `app_get card`: the whole message.
        public var body = ""

        public init() {}

        enum CodingKeys: String, CodingKey { case id, at, kind, section, headline, detail, body }

        public init(from decoder: any Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = c.lenient(.id, or: id)
            at = c.lenient(.at, or: at)
            kind = c.lenient(.kind, or: kind)
            section = c.lenient(.section, or: section)
            headline = c.lenient(.headline, or: headline)
            detail = c.lenient(.detail, or: detail)
            body = c.lenient(.body, or: body)
        }
    }
}

// MARK: - health

extension AppState {
    public struct Health: Codable, Sendable, Equatable {
        public var checks: [Check] = []
        public var settings = Settings()
        public var notes: [String] = []
        public var voice = Voice()

        public init() {}

        enum CodingKeys: String, CodingKey { case checks, settings, notes, voice }

        public init(from decoder: any Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            checks = c.list(.checks)
            settings = c.lenient(.settings, or: settings)
            notes = c.list(.notes)
            voice = c.lenient(.voice, or: voice)
        }

        public struct Check: Codable, Sendable, Equatable {
            public var name = ""
            public var ok = false
            public var detail = ""

            public init() {}

            enum CodingKeys: String, CodingKey { case name, ok, detail }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                name = c.lenient(.name, or: name)
                ok = c.lenient(.ok, or: ok)
                detail = c.lenient(.detail, or: detail)
            }
        }

        public struct Settings: Codable, Sendable, Equatable {
            /// The agent's display name (the user's choice on the computer).
            public var agentName = ""
            /// `[start, end]` whole hours; a start after the end runs over midnight.
            public var quietHours: [Int] = []
            /// `"HH:MM"`.
            public var digestTimes: [String] = []
            public var autonomy = ""
            public var voice = ""
            public var micMode = ""
            public var spokenReplies = false
            /// The text values the core accepts per settable key (keys whose values are not text are left out).
            public var options: [String: [String]] = [:]

            public init() {}

            enum CodingKeys: String, CodingKey {
                case agentName = "agent_name", quietHours = "quiet_hours", digestTimes = "digest_times", autonomy, voice
                case micMode = "mic_mode", spokenReplies = "spoken_replies", options
            }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                agentName = c.lenient(.agentName, or: agentName)
                quietHours = c.list(.quietHours)
                digestTimes = c.list(.digestTimes)
                autonomy = c.lenient(.autonomy, or: autonomy)
                voice = c.lenient(.voice, or: voice)
                micMode = c.lenient(.micMode, or: micMode)
                spokenReplies = c.lenient(.spokenReplies, or: spokenReplies)
                // Some option lists hold numbers (voice speeds): read each list on its own, text only.
                let raw: [String: JSONValue] = c.lenient(.options, or: [:])
                options = raw.compactMapValues { value in
                    guard case .array(let items) = value else { return nil }
                    let words = items.compactMap(\.stringValue)
                    return words.count == items.count ? words : nil
                }
            }
        }

        public struct Voice: Codable, Sendable, Equatable {
            public var language = ""
            public var silenceS: Double = 0

            public init() {}

            enum CodingKeys: String, CodingKey { case language, silenceS = "silence_s" }

            public init(from decoder: any Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                language = c.lenient(.language, or: language)
                silenceS = c.lenient(.silenceS, or: silenceS)
            }
        }
    }
}
