import CoreGraphics
import Foundation

// Pixel helpers for the render tests. Nothing here writes a file.

/// An image's pixels as RGBA bytes, redrawn into a zeroed buffer (a renderer's own rows may carry padding).
func rgba(_ image: CGImage) -> [UInt8] {
    var bytes = [UInt8](repeating: 0, count: image.width * image.height * 4)
    guard let space = CGColorSpace(name: CGColorSpace.sRGB) else { return bytes }
    bytes.withUnsafeMutableBytes { raw in
        let context = CGContext(data: raw.baseAddress, width: image.width, height: image.height, bitsPerComponent: 8,
                                bytesPerRow: image.width * 4, space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        context?.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
    }
    return bytes
}

/// How many bytes differ by more than `slack`. The renderer's anti-aliasing is not bit-stable between
/// renders (a few hundred bytes move by 1), so "the same picture" means nothing moved past that.
/// `every` samples one byte in that many.
func changed(_ a: [UInt8], _ b: [UInt8], slack: Int = 8, every: Int = 1) -> Int {
    guard a.count == b.count else { return max(a.count, b.count) }
    return a.withUnsafeBufferPointer { p in
        b.withUnsafeBufferPointer { q in
            var count = 0
            for i in stride(from: 0, to: p.count, by: every) where abs(Int(p[i]) &- Int(q[i])) > slack { count &+= 1 }
            return count
        }
    }
}
