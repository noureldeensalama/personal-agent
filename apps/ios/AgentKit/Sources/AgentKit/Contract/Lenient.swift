import Foundation

// Lenient decoding for STATE: the core grows new keys and its sources fail
// one at a time, so a missing key, a null or a value of the wrong type gives the
// field's default instead of failing the whole document. Unknown keys are ignored.

/// One element of a list that is dropped when it does not decode.
struct Lossy<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: any Decoder) throws { value = try? T(from: decoder) }
}

extension KeyedDecodingContainer {
    /// The value under `key`, or `fallback` when it is missing, null or another type.
    func lenient<T: Decodable>(_ key: Key, or fallback: T) -> T {
        ((try? decodeIfPresent(T.self, forKey: key)) ?? nil) ?? fallback
    }

    /// The list under `key` with every element that does not decode left out; `[]` when missing.
    func list<T: Decodable>(_ key: Key) -> [T] {
        let items = ((try? decodeIfPresent([Lossy<T>].self, forKey: key)) ?? nil) ?? []
        return items.compactMap(\.value)
    }
}
