"""Foreground-window screenshot: crop to the window, longest side 1280, JPEG 70 (less upload per look).

The shot carries its crop origin (`left`, `top`, screen pixels) and `scale` (shot pixels per screen pixel), so a
point the agent picks on the screenshot maps back to the screen with `to_screen`. Screen pixels are physical: the
node process is per-monitor DPI aware (run_node.dpi_aware), like UI Automation's rectangles and SendInput.
"""
from __future__ import annotations

import base64
import io

MAX_SIDE, QUALITY = 1280, 70


def fit(width: int, height: int, limit: int = MAX_SIDE) -> tuple[int, int]:
    longest = max(width, height)
    if longest <= limit:
        return width, height
    scale = limit / longest
    return max(1, round(width * scale)), max(1, round(height * scale))


def to_screen(x: float, y: float, left: int, top: int, scale: float) -> tuple[int, int]:
    """A point on the (downscaled) screenshot -> the screen point it shows."""
    scale = float(scale) if scale else 1.0
    return int(round(left + float(x) / scale)), int(round(top + float(y) / scale))


def to_jpeg(image, limit: int = MAX_SIDE) -> dict:
    """A Pillow image -> {jpeg_b64, w, h, bytes, scale}."""
    w, h = fit(*image.size, limit)
    scale = w / max(1, image.size[0])
    if (w, h) != image.size:
        image = image.resize((w, h))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=QUALITY, optimize=True)
    data = buffer.getvalue()
    return {"jpeg_b64": base64.b64encode(data).decode(), "w": w, "h": h, "bytes": len(data), "scale": scale}


def foreground_window() -> dict:
    """Windows only: grab the foreground window's rectangle. -> to_jpeg's dict plus left, top."""
    import ctypes

    import mss
    from PIL import Image

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_int32), ("top", ctypes.c_int32), ("right", ctypes.c_int32),
                    ("bottom", ctypes.c_int32)]
    user32 = ctypes.windll.user32
    rect = RECT()
    user32.GetWindowRect(user32.GetForegroundWindow(), ctypes.byref(rect))
    box = {"left": rect.left, "top": rect.top, "width": max(1, rect.right - rect.left),
           "height": max(1, rect.bottom - rect.top)}
    with mss.mss() as grabber:
        shot = grabber.grab(box)
        image = Image.frombytes("RGB", shot.size, shot.rgb)
    return dict(to_jpeg(image), left=box["left"], top=box["top"])
