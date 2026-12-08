import Foundation
import Testing
@testable import AgentKit

// The app contract: core/server.py (frames) and core/app_state.py (STATE).
// The fixture is synthetic: invented names and times, in the shape the core builds.

private func fixtureData() throws -> Data {
    let url = try #require(Bundle.module.url(forResource: "app_state.fixture", withExtension: "json", subdirectory: "Fixtures"))
    return try Data(contentsOf: url)
}

/// The fixture's `state` object as raw JSON.
private func fixtureStateJSON() throws -> [String: Any] {
    let top = try #require(JSONSerialization.jsonObject(with: fixtureData()) as? [String: Any])
    return try #require(top["state"] as? [String: Any])
}

private func fixtureState() throws -> AppState {
    let state = try fixtureStateJSON()
    return try JSONDecoder().decode(AppState.self, from: JSONSerialization.data(withJSONObject: state))
}

private func json(_ text: String) -> Data { Data(text.utf8) }

/// Parsed JSON as an NSObject graph, so two encodings compare regardless of key order.
private func parsed(_ data: Data) throws -> NSObject {
    try #require(JSONSerialization.jsonObject(with: data, options: .fragmentsAllowed) as? NSObject)
}

@Suite struct AppStateDecoding {
    @Test func `fixture state decodes`() throws {
        let raw = try fixtureStateJSON()
        let state = try fixtureState()
        let strip = try #require(raw["strip"] as? [String: Any])
        let needs = try #require(strip["needs_you"] as? [Any])
        #expect(state.strip.needsYou.count == needs.count)
        #expect(state.strip.needsYou.count == 2)
        #expect(state.at == 1893499200)
        #expect(state.lastSeen == 1893477600)
    }

    @Test func `fixture rows keep their fields`() throws {
        let state = try fixtureState()
        let approval = try #require(state.strip.needsYou.first)
        #expect(approval.id == "appr:a1")
        #expect(approval.kind == "approval")
        #expect(approval.risk == "high")
        #expect(approval.expires == 1893499440)
        #expect(approval.created == 1893499140)
        #expect(state.strip.needsYou[1].id == "q:q1")
        #expect(state.strip.needsYou[1].options == ["Yes", "No"])
        #expect(state.strip.live.first?.canStop == true)
        #expect(state.strip.away.first?.ref == "task:t0")
        #expect(state.today.events.first?.place == "Room 2")
        #expect(state.today.reminders.map(\.state) == ["upcoming", "due"])
        #expect(state.today.today3.map(\.done) == [true, false, false])
        #expect(state.today.next.by == "agent")
        #expect(state.memory.files.map(\.title) == ["Alex", "Acme Corp"])
        #expect(state.cards.map(\.id) == ["m-2", "m-1"])
        #expect(state.cards.first?.section == "activity")
        #expect(state.health.checks.contains { !$0.ok })
        #expect(state.health.voice.silenceS == 1.2)
        #expect(state.stage["scene"] == .string("calm"))
    }

    @Test func `the agent's name comes from settings`() throws {
        let state = try fixtureState()
        #expect(state.health.settings.agentName == "Juniper")
        #expect(state.agentName == "Juniper")
        #expect(AppState().agentName == "")
    }

    @Test func `option lists keep only the ones that are all text`() throws {
        let settings = try fixtureState().health.settings
        #expect(settings.options["mic_mode"] == ["push_to_talk", "wake_word"])
        #expect(settings.options["autonomy"] == [])
        // Voice speeds are numbers: left out rather than failing every option.
        #expect(settings.options["voice_speed"] == nil)
        #expect(settings.quietHours == [22, 7])
        #expect(settings.micMode == "push_to_talk")
        #expect(settings.spokenReplies)
    }

    @Test func `empty object gives all defaults`() throws {
        let state = try JSONDecoder().decode(AppState.self, from: json("{}"))
        #expect(state == AppState())
        #expect(state.strip.needsYou.isEmpty)
        #expect(state.health.checks.isEmpty)
        #expect(state.cards.isEmpty)
    }

    @Test func `empty nested objects decode`() throws {
        let text = #"{"today":{"next":{}},"strip":{},"memory":{},"cards":[{}],"health":{"settings":{},"voice":{}}}"#
        let state = try JSONDecoder().decode(AppState.self, from: json(text))
        #expect(state.cards.count == 1)
        #expect(state.today.next.line == "")
    }

    @Test func `unknown keys are ignored`() throws {
        let text = #"{"at": 5, "brand_new": {"x": 1}, "strip": {"needs_you": [{"id": "a", "kind": "approval", "title": "t", "new_field": [1, 2]}], "later": true}}"#
        let state = try JSONDecoder().decode(AppState.self, from: json(text))
        #expect(state.at == 5)
        #expect(state.strip.needsYou.map(\.id) == ["a"])
    }

    @Test func `wrong types fall back to defaults instead of failing`() throws {
        let text = #"{"at": "soon", "cards": [3, {"id": "m-1", "at": "later", "headline": "Hi"}], "strip": {"needs_you": [7, {"id": "ok"}]}}"#
        let state = try JSONDecoder().decode(AppState.self, from: json(text))
        #expect(state.at == 0)
        #expect(state.cards.map(\.id) == ["m-1"])
        #expect(state.cards.first?.at == 0)
        #expect(state.strip.needsYou.map(\.id) == ["ok"])
    }

    @Test func `float times decode`() throws {
        let state = try JSONDecoder().decode(AppState.self, from: json(#"{"at": 1893499200.2}"#))
        #expect(state.at == 1893499200.2)
    }

    @Test func `untyped top-level parts are kept`() throws {
        let text = #"{"life": {"wins": []}, "stage": {"scene": "calm", "items": []}}"#
        let state = try JSONDecoder().decode(AppState.self, from: json(text))
        #expect(state.life["wins"] == .array([]))
        #expect(state.stage["scene"] == .string("calm"))
        #expect(AppState().life == .null)
    }

    @Test func `state round-trips through its own encoding`() throws {
        let state = try fixtureState()
        let again = try JSONDecoder().decode(AppState.self, from: JSONEncoder().encode(state))
        #expect(again == state)
    }

    @Test func `encoding uses the contract's snake case keys`() throws {
        let state = try fixtureState()
        let object = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(state)) as? [String: Any])
        #expect(object["last_seen"] != nil)
        let strip = try #require(object["strip"] as? [String: Any])
        #expect(strip["needs_you"] != nil)
        let health = try #require(object["health"] as? [String: Any])
        let settings = try #require(health["settings"] as? [String: Any])
        #expect(settings["agent_name"] as? String == "Juniper")
    }
}

@Suite struct RequestEncoding {
    private func encoded(_ request: Request) throws -> NSObject {
        try parsed(JSONEncoder().encode(request))
    }

    @Test func `submit encodes exactly the core's turn frame`() throws {
        #expect(try encoded(.submit(text: "hi", turnId: "req-1"))
                == parsed(json(#"{"type":"turn.submit","turn_id":"req-1","payload":{"text":"hi"}}"#)))
    }

    @Test func `state and seen name the phone's window`() throws {
        #expect(try encoded(.state) == parsed(json(#"{"cmd":"app_state","window":"phone"}"#)))
        #expect(try encoded(.seen) == parsed(json(#"{"cmd":"app_seen","window":"phone"}"#)))
    }

    @Test func `get carries what and id`() throws {
        #expect(try encoded(.get(what: "card", id: "m-1"))
                == parsed(json(#"{"cmd":"app_get","what":"card","id":"m-1"}"#)))
    }

    @Test func `act puts the subject in target and flattens fields`() throws {
        let request = Request.act(action: "approve", requestId: "req-7", target: "appr:a1",
                                  fields: ["scope": .string("approve")])
        #expect(try encoded(request)
                == parsed(json(#"{"cmd":"app_do","action":"approve","id":"req-7","target":"appr:a1","scope":"approve"}"#)))
    }

    @MainActor @Test func `approve offers the scope the core's gate accepts`() throws {
        #expect(try encoded(AppStore.approveRequest("appr:a1", requestId: "req-1"))
                == parsed(json(#"{"cmd":"app_do","action":"approve","id":"req-1","target":"appr:a1","scope":"approve"}"#)))
    }

    @Test func `act without target leaves target out`() throws {
        let request = Request.act(action: "reminder_snooze", requestId: "req-8", target: nil,
                                  fields: ["minutes": .int(10)])
        let data = try JSONEncoder().encode(request)
        #expect(try parsed(data) == parsed(json(#"{"cmd":"app_do","action":"reminder_snooze","id":"req-8","minutes":10}"#)))
        // Integers stay integers on the wire (never 10.0).
        #expect(String(decoding: data, as: UTF8.self).contains(":10"))
    }

    @Test(arguments: [
        Request.state, .seen, .get(what: "card", id: "m-1"), .submit(text: "hi", turnId: "req-1"),
        .act(action: "stop", requestId: "req-2", target: "all", fields: [:]),
        .act(action: "answer", requestId: "req-3", target: "q:q1", fields: ["answer": .string("Yes")]),
        .act(action: "approve", requestId: "req-4", target: "appr:a1", fields: ["scope": .string("approve")]),
    ])
    func `a request reads back from its own encoding`(request: Request) throws {
        let again = try JSONDecoder().decode(Request.self, from: JSONEncoder().encode(request))
        #expect(again == request)
        #expect(again.requestId == request.requestId)
    }

    @Test func `the request id is an app_do's or a submit's turn`() {
        #expect(Request.submit(text: "hi", turnId: "req-1").requestId == "req-1")
        #expect(Request.act(action: "stop", requestId: "req-2", target: "all", fields: [:]).requestId == "req-2")
        #expect(Request.state.requestId == nil)
        #expect(Request.seen.requestId == nil)
        #expect(Request.get(what: "chat", id: "").requestId == nil)
    }

    @Test func `a frame that is no request does not decode`() {
        #expect(throws: (any Error).self) { try JSONDecoder().decode(Request.self, from: json(#"{"cmd":"nope"}"#)) }
        #expect(throws: (any Error).self) { try JSONDecoder().decode(Request.self, from: json(#"{"cmd":"app_do","id":"req-1"}"#)) }
        #expect(throws: (any Error).self) { try JSONDecoder().decode(Request.self, from: json(#"{"type":"turn.submit","turn_id":"t"}"#)) }
    }

    @Test func `fields cannot override the fixed keys`() throws {
        let request = Request.act(action: "stop", requestId: "req-9", target: "all",
                                  fields: ["cmd": .string("evil"), "action": .string("x"),
                                           "id": .string("y"), "target": .string("z")])
        #expect(try encoded(request)
                == parsed(json(#"{"cmd":"app_do","action":"stop","id":"req-9","target":"all"}"#)))
    }
}

@Suite struct FrameDecoding {
    private func frame(_ text: String) throws -> Frame {
        try JSONDecoder().decode(Frame.self, from: json(text))
    }

    @Test func `app_state frame carries the state`() throws {
        let raw = try fixtureStateJSON()
        let data = try JSONSerialization.data(withJSONObject: ["role": "app_state", "data": raw, "extra": 1])
        guard case .state(let state) = try JSONDecoder().decode(Frame.self, from: data) else {
            Issue.record("not a state frame"); return
        }
        #expect(state.strip.needsYou.count == 2)
    }

    @Test func `app_delta keeps keys exactly as sent`() throws {
        guard case .delta(let delta) = try frame(#"{"role":"app_delta","data":{"last_seen":9,"strip":{"needs_you":[]}}}"#) else {
            Issue.record("not a delta"); return
        }
        #expect(delta["last_seen"] == .int(9))
        #expect(delta["strip"]?["needs_you"] == .array([]))
    }

    @Test func `app_item decodes, also with null data`() throws {
        #expect(try frame(#"{"role":"app_item","what":"card","id":"m-1","data":{"card":{"id":"m-1"}}}"#)
                == .item(what: "card", id: "m-1", data: .object(["card": .object(["id": .string("m-1")])])))
        #expect(try frame(#"{"role":"app_item","what":"card","id":"gone","data":null,"error":"gone"}"#)
                == .item(what: "card", id: "gone", data: .null))
    }

    @Test func `app_done decodes with and without undo`() throws {
        #expect(try frame(#"{"role":"app_done","id":"req-1","ok":true,"message":"Ending the task in 5 seconds.","undo":"end_task:t1"}"#)
                == .done(id: "req-1", ok: true, message: "Ending the task in 5 seconds.", undo: "end_task:t1"))
        #expect(try frame(#"{"role":"app_done","id":"req-2","ok":false}"#)
                == .done(id: "req-2", ok: false, message: "", undo: nil))
    }

    @Test func `app_reply decodes as a reply`() throws {
        #expect(try frame(#"{"role":"app_reply","turn":"req-1","text":"Hi","final":false,"origin":"phone"}"#)
                == .reply(turn: "req-1", text: "Hi", final: false, origin: "phone"))
        #expect(try frame(#"{"role":"app_reply","turn":"t2","text":"Done."}"#)
                == .reply(turn: "t2", text: "Done.", final: false, origin: ""))
        #expect(try frame(#"{"role":"app_reply","turn":"t3","text":"","final":true}"#)
                == .reply(turn: "t3", text: "", final: true, origin: ""))
    }

    @Test func `turn_receipt decodes as a receipt`() throws {
        #expect(try frame(#"{"role":"turn_receipt","turn_id":"req-1","status":"ok","error":""}"#)
                == .receipt(turn: "req-1", status: "ok", error: ""))
        #expect(try frame(#"{"role":"turn_receipt","turn_id":"req-2","status":"failed","error":"Pick a model provider in setup first."}"#)
                == .receipt(turn: "req-2", status: "failed", error: "Pick a model provider in setup first."))
        #expect(try frame(#"{"role":"turn_receipt","turn_id":"req-3"}"#) == .receipt(turn: "req-3", status: "", error: ""))
    }

    @Test func `unknown roles and missing roles become other`() throws {
        let state = try frame(#"{"role":"turn_state","turn_id":"req-1","state":"thinking"}"#)
        guard case .other(let role, let raw) = state else { Issue.record("not other"); return }
        #expect(role == "turn_state")
        #expect(raw["state"] == .string("thinking"))

        guard case .other(let none, _) = try frame(#"{"content":"authenticate"}"#) else {
            Issue.record("not other"); return
        }
        #expect(none == "")
    }

    @Test func `the authed handshake is a system frame that names the agent`() throws {
        guard case .other(let role, let raw) = try frame(#"{"role":"system","content":"authed","agent_name":"Juniper"}"#) else {
            Issue.record("not other"); return
        }
        #expect(role == "system")
        #expect(raw["agent_name"] == .string("Juniper"))
    }

    @Test func `a known role with a broken payload becomes other`() throws {
        guard case .other(let role, _) = try frame(#"{"role":"app_state","data":"oops"}"#) else {
            Issue.record("not other"); return
        }
        #expect(role == "app_state")
        guard case .other(let receipt, _) = try frame(#"{"role":"turn_receipt","status":"ok"}"#) else {
            Issue.record("not other"); return
        }
        #expect(receipt == "turn_receipt")
    }
}

@Suite struct DeltaApply {
    @Test func `a strip delta replaces strip only`() throws {
        var state = try fixtureState()
        let before = state
        let delta: [String: JSONValue] = ["strip": .object([
            "needs_you": .array([.object(["id": .string("appr:new"), "kind": .string("approval"), "title": .string("Run it")])]),
        ])]
        try state.apply(delta: delta)
        #expect(state.strip.needsYou.map(\.id) == ["appr:new"])
        #expect(state.strip.live.isEmpty)
        #expect(state.strip.away.isEmpty)
        #expect(state.today == before.today)
        #expect(state.cards == before.cards)
        #expect(state.health == before.health)
        #expect(state.at == before.at)
    }

    @Test func `snake case top-level keys apply`() throws {
        var state = AppState()
        try state.apply(delta: ["last_seen": .int(42), "at": .double(7.5)])
        #expect(state.lastSeen == 42)
        #expect(state.at == 7.5)
    }

    @Test func `empty and unknown deltas change nothing`() throws {
        var state = try fixtureState()
        let before = state
        try state.apply(delta: [:])
        try state.apply(delta: ["something_new": .bool(true)])
        #expect(state == before)
    }

    @Test func `a delta from a decoded frame applies`() throws {
        var state = try fixtureState()
        let frame = try JSONDecoder().decode(Frame.self, from: json(#"{"role":"app_delta","data":{"cards":[{"id":"m-3","at":5,"headline":"New"}, 4],"health":{"settings":{"agent_name":"Orion"}}}}"#))
        guard case .delta(let delta) = frame else { Issue.record("not a delta"); return }
        try state.apply(delta: delta)
        #expect(state.cards.map(\.id) == ["m-3"])
        #expect(state.agentName == "Orion")
        #expect(state.health.checks.isEmpty)
    }

    @Test func `a bad delta throws and leaves state untouched`() throws {
        var state = try fixtureState()
        let before = state
        #expect(throws: (any Error).self) {
            try state.apply(delta: ["at": .int(1), "strip": .string("not an object")])
        }
        #expect(state == before)
    }
}

@Suite struct JSONValueCoding {
    @Test(arguments: [
        #"null"#, #"true"#, #"false"#, #"0"#, #"-12"#, #"1893499200"#, #"1.04"#, #""text""#,
        #"[1,"a",null]"#, #"{"a":{"b":[true]}}"#,
    ])
    func `round trips`(_ text: String) throws {
        let value = try JSONDecoder().decode(JSONValue.self, from: json(text))
        let again = try JSONDecoder().decode(JSONValue.self, from: JSONEncoder().encode(value))
        #expect(again == value)
        #expect(try parsed(JSONEncoder().encode(value)) == parsed(json(text)))
    }

    @Test func `integers and doubles stay apart`() throws {
        #expect(try JSONDecoder().decode(JSONValue.self, from: json("3")) == .int(3))
        #expect(try JSONDecoder().decode(JSONValue.self, from: json("3.5")) == .double(3.5))
        #expect(try JSONDecoder().decode(JSONValue.self, from: json("true")) == .bool(true))
    }
}
