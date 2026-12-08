import Foundation

/// What of a reply the phone says aloud: the same spoken budget the agent's voice uses on the computer
/// (the plugin's reply gate), so the voice sounds the same on both. Whole sentences while the reply stays within
/// 3 sentences and 350 characters, then one closing line; the rest stays in the chat. Cards, code and markdown
/// marks are never read. The first sentence is always said, cut at a clause when it alone is over.
///
/// A short acknowledgement first ("On it.") does not count; a short closing question past the budget is said
/// instead of the closing line (the user is meant to answer it); no closing line when a sentence said already
/// points at the screen.
public enum SpokenBudget {
    public static let sentences = 3
    public static let chars = 350
    public static let closing = "The rest is on screen."
    /// A first sentence of this many words or fewer is an acknowledgement, not the answer.
    static let ackWords = 3
    /// A closing question this short is said past the budget, instead of the closing line.
    static let handoffChars = 100

    /// The words to speak for `reply` (the whole reply text); `""` when there is nothing to say.
    public static func spoken(_ reply: String) -> String {
        var said: [String] = []
        var counted = 0
        var used = 0
        var pointed = false
        var closed = false

        for (index, sentence) in sentences(of: reply).enumerated() {
            let words = sentence.split(separator: " ").count
            if index == 0, words <= ackWords {
                said.append(sentence)               // "On it." is not the answer
                pointed = pointed || pointsAtScreen(sentence)
                continue
            }
            if counted == 0 {
                if sentence.count <= chars {
                    said.append(sentence)
                    counted = 1
                    used = sentence.count
                    pointed = pointed || pointsAtScreen(sentence)
                    continue
                }
                said.append(fit(sentence, chars))
                closed = true
                break
            }
            if counted < sentences, used + sentence.count <= chars {
                said.append(sentence)
                counted += 1
                used += sentence.count
                pointed = pointed || pointsAtScreen(sentence)
                continue
            }
            if sentence.hasSuffix("?"), sentence.count <= handoffChars, used + sentence.count <= chars + handoffChars {
                said.append(sentence)                // what the user is meant to answer, in place of the closing line
                return said.joined(separator: " ")
            }
            closed = true
            break
        }
        if closed && !pointed { said.append(closing) }
        return said.joined(separator: " ")
    }

    /// The reply as plain sentences: cards and code dropped, markdown marks taken off, each line and each
    /// sentence within a line one entry, a line with no end mark given a full stop (it is said as one).
    static func sentences(of reply: String) -> [String] {
        var prose: [String] = []
        for part in ReplyText.parts(reply) {
            if case .text(let text) = part { prose.append(text) }
        }
        var out: [String] = []
        for line in prose.joined(separator: "\n").split(whereSeparator: \.isNewline) {
            let plain = plainLine(String(line))
            guard plain.contains(where: \.isLetter) else { continue }
            for sentence in split(plain) {
                let ended = sentence.last.map { ".!?:;…".contains($0) } ?? true
                out.append(ended ? sentence : sentence + ".")
            }
        }
        return out
    }

    /// One line without its markdown: list marks, headings, emphasis, inline code, links (their words stay).
    private static func plainLine(_ line: String) -> String {
        var text = line
        text = text.replacing(/^\s*(?:[-*•]|\d+[.)]|#{1,6})\s+/, with: "")
        text = text.replacing(/!?\[([^\]]*)\]\([^)]*\)/) { String($0.output.1) }
        text = text.replacing(/https?:\/\/\S+/, with: "")
        text = text.replacing(/\*\*|__|`|~~/, with: "")
        text = text.replacing(/\*(\S[^*]*?)\*/) { String($0.output.1) }
        text = text.replacing(/\b_(\S[^_]*?)_\b/) { String($0.output.1) }
        return text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }

    /// Sentences within one line: after `.`, `!`, `?` or `…` and a space.
    private static func split(_ line: String) -> [String] {
        var out: [String] = []
        var current = ""
        var previous: Character?
        for character in line {
            if character == " ", let previous, ".!?…".contains(previous) {
                out.append(current)
                current = ""
            } else {
                current.append(character)
            }
            previous = character
        }
        if !current.isEmpty { out.append(current) }
        return out.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    /// The start of a sentence longer than `limit`, ended at its last clause that fits (else at a word).
    static func fit(_ text: String, _ limit: Int) -> String {
        let head = String(text.prefix(max(1, limit - 1)))
        let cuts = head.matches(of: /[,;:]\s+|\s+[-–—]\s+/).map { head.distance(from: head.startIndex, to: $0.range.lowerBound) }
        let at: Int
        if let last = cuts.last, last >= limit / 3 {
            at = last
        } else {
            at = head.lastIndex(of: " ").map { head.distance(from: head.startIndex, to: $0) } ?? head.count
        }
        let cut = String(head.prefix(at > 0 ? at : head.count))
        return cut.trimmingCharacters(in: CharacterSet(charactersIn: " ,;:-–—")) + "."
    }

    private static func pointsAtScreen(_ sentence: String) -> Bool {
        sentence.contains(/(?i)\b(?:on|onto) (?:the |your |my )?(?:screen|notch|display)\b|\bin the panel\b/)
    }
}
