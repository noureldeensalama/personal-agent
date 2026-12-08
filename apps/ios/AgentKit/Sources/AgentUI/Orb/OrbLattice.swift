import Foundation

/// The orb's dots: a Fibonacci lattice on the unit sphere (even spacing, no poles or seams), plus four
/// numbers per dot, the same as the desktop app's lattice (same seeded generator, so the same dots):
///   s0    a random phase                 role  -1 the surface; 0...3 a working stream
///   along its place along a stream       s3    a second random
nonisolated struct OrbLattice: Sendable {
    static let streamsMax = 4

    let count: Int
    let x: [Float], y: [Float], z: [Float]
    let s0: [Float], role: [Float], along: [Float], s3: [Float]

    init(count n: Int, seed: UInt32 = 7) {
        let golden = Double.pi * (3 - 5.0.squareRoot())
        var x = [Float](repeating: 0, count: n), y = x, z = x
        var s0 = x, role = x, along = x, s3 = x
        var random = Mulberry32(seed)
        let streamShare = 0.04
        for i in 0..<n {
            let py = 1 - (Double(i) + 0.5) / Double(n) * 2
            let r = (1 - py * py).squareRoot()
            let a = Double(i) * golden
            x[i] = Float(cos(a) * r)
            y[i] = Float(py)
            z[i] = Float(sin(a) * r)
            let pick = random.next()
            var kind: Float = -1
            if pick < streamShare * Double(Self.streamsMax) {
                kind = Float(Int(pick / streamShare))
            }
            s0[i] = Float(random.next())
            role[i] = kind
            along[i] = Float(random.next())
            s3[i] = Float(random.next())
        }
        count = n
        (self.x, self.y, self.z) = (x, y, z)
        (self.s0, self.role, self.along, self.s3) = (s0, role, along, s3)
    }
}

/// Mulberry32: a tiny seeded generator, 0..<1 (the desktop app uses the same one).
nonisolated struct Mulberry32 {
    private var a: UInt32

    init(_ seed: UInt32) { a = seed }

    mutating func next() -> Double {
        a = a &+ 0x6D2B_79F5
        var t = a
        t = (t ^ (t >> 15)) &* (t | 1)
        t ^= t &+ ((t ^ (t >> 7)) &* (t | 61))
        return Double(t ^ (t >> 14)) / 4_294_967_296
    }
}
