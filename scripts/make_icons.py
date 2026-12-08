"""Render the app icon (assets/icon/icon.svg, drawn again here in code) to every size the apps need.

    python scripts/make_icons.py         # needs Pillow and numpy; writes PNG, ICNS (macOS) and ICO (Windows)

The SVG is the source of truth for the design; this script reproduces it pixel for pixel with 4x
supersampling so no SVG renderer is needed. Outputs:
    apps/desktop/src-tauri/icons/   32x32.png 128x128.png 128x128@2x.png icon.png icon.icns icon.ico
    apps/desktop/public/favicon-32.png
    apps/ios/App/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SS = 4                      # supersampling factor
SIZE = 1024


def hex_rgb(h: str) -> np.ndarray:
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64) / 255.0


def ramp(t: np.ndarray, stops: list[tuple[float, str]]) -> np.ndarray:
    """Piecewise-linear colour ramp, t in [0, 1] -> RGB."""
    t = np.clip(t, 0.0, 1.0)
    out = np.zeros(t.shape + (3,))
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        m = (t >= a) & (t <= b)
        f = ((t - a) / max(b - a, 1e-9))[..., None]
        out[m] = (hex_rgb(ca) * (1 - f) + hex_rgb(cb) * f)[m]
    return out


def over(dst_rgb, dst_a, src_rgb, src_a):
    a = src_a + dst_a * (1 - src_a)
    rgb = (src_rgb * src_a[..., None] + dst_rgb * (dst_a * (1 - src_a))[..., None]) / np.maximum(a, 1e-9)[..., None]
    return rgb, a


def render() -> Image.Image:
    n = SIZE * SS
    y, x = (np.mgrid[0:n, 0:n] + 0.5) / SS          # coordinates in the 1024 design space
    rgb = np.zeros((n, n, 3))
    alpha = np.zeros((n, n))

    # rounded tile 100..924, radius 186, vertical gradient
    x0, y0, x1, y1, r = 100, 100, 924, 924, 186
    dx = np.maximum(np.maximum(x0 + r - x, x - (x1 - r)), 0)
    dy = np.maximum(np.maximum(y0 + r - y, y - (y1 - r)), 0)
    inside = (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1) & (dx * dx + dy * dy <= r * r)
    tile = ramp((y - y0) / (y1 - y0), [(0, "#1A2440"), (1, "#0B1020")])
    rgb, alpha = over(rgb, alpha, tile, inside.astype(float))
    # hairline edge
    dist_edge = np.where(inside, np.minimum.reduce([x - x0, x1 - x, y - y0, y1 - y]), 99)
    corner = (dx > 0) & (dy > 0)
    dist_edge = np.where(corner & inside, r - np.sqrt(dx * dx + dy * dy), dist_edge)
    edge = inside & (dist_edge < 2.0)
    rgb, alpha = over(rgb, alpha, np.broadcast_to(hex_rgb("#2F3B5C"), rgb.shape), edge * 0.9)

    # violet glow under the orb
    d = np.sqrt((x - 512) ** 2 + (y - 560) ** 2) / 330
    glow_a = np.clip(1 - d, 0, 1) ** 1.6 * 0.45 * inside
    rgb, alpha = over(rgb, alpha, np.broadcast_to(hex_rgb("#8B5CF6"), rgb.shape), glow_a)

    # the orb: radial gradient from an off-centre highlight, teal into violet
    orb_r = 236
    in_orb = np.clip(orb_r - np.sqrt((x - 512) ** 2 + (y - 512) ** 2) + 0.5, 0, 1)
    cx, cy, rr = 512 - orb_r + 0.36 * 2 * orb_r, 512 - orb_r + 0.32 * 2 * orb_r, 0.78 * 2 * orb_r
    t = np.sqrt((x - cx) ** 2 + (y - cy) ** 2) / rr
    orb = ramp(t, [(0, "#5EEAD4"), (0.35, "#2DD4BF"), (0.72, "#6D7CF0"), (1, "#8B5CF6")])
    rgb, alpha = over(rgb, alpha, orb, in_orb)

    # soft specular highlight
    e = np.sqrt(((x - 438) / 96) ** 2 + ((y - 420) / 66) ** 2)
    shine_a = np.clip(1 - e, 0, 1) * 0.55 * in_orb
    rgb, alpha = over(rgb, alpha, np.ones_like(rgb), shine_a)

    img = np.dstack([rgb, alpha])
    img = img.reshape(SIZE, SS, SIZE, SS, 4).mean(axis=(1, 3))
    return Image.fromarray((np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA")


def main() -> int:
    big = render()
    icons = os.path.join(ROOT, "apps", "desktop", "src-tauri", "icons")
    os.makedirs(icons, exist_ok=True)
    sizes = {"32x32.png": 32, "128x128.png": 128, "128x128@2x.png": 256, "icon.png": 512}
    for name, px in sizes.items():
        big.resize((px, px), Image.LANCZOS).save(os.path.join(icons, name))
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(icons, "icon.ico"),
                                               sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    public = os.path.join(ROOT, "apps", "desktop", "public")
    os.makedirs(public, exist_ok=True)
    big.resize((32, 32), Image.LANCZOS).save(os.path.join(public, "favicon-32.png"))
    if sys.platform == "darwin" and shutil.which("iconutil"):
        with tempfile.TemporaryDirectory() as tmp:
            iconset = os.path.join(tmp, "icon.iconset")
            os.makedirs(iconset)
            for base in (16, 32, 128, 256, 512):
                big.resize((base, base), Image.LANCZOS).save(os.path.join(iconset, f"icon_{base}x{base}.png"))
                big.resize((base * 2, base * 2), Image.LANCZOS).save(os.path.join(iconset, f"icon_{base}x{base}@2x.png"))
            subprocess.run(["iconutil", "-c", "icns", iconset, "-o", os.path.join(icons, "icon.icns")], check=True)
    # iOS: one opaque 1024 universal icon (iOS masks the corners itself, so the tile fills the square)
    ios = os.path.join(ROOT, "apps", "ios", "App", "Assets.xcassets", "AppIcon.appiconset")
    watch = os.path.join(ROOT, "apps", "ios", "WatchApp", "Assets.xcassets", "AppIcon.appiconset")
    os.makedirs(ios, exist_ok=True)
    full = big.crop((100, 100, 924, 924)).resize((1024, 1024), Image.LANCZOS)
    flat = Image.new("RGB", full.size, (11, 16, 32))
    flat.paste(full, mask=full.split()[3])
    flat.save(os.path.join(ios, "AppIcon-1024.png"))
    os.makedirs(watch, exist_ok=True)
    flat.save(os.path.join(watch, "AppIcon-1024.png"))
    big.save(os.path.join(ROOT, "assets", "icon", "icon-1024.png"))
    print("icons written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
