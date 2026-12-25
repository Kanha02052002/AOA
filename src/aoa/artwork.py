"""The mark: a sun while a session runs, a crescent moon otherwise."""

from __future__ import annotations

import math

AWAKE, IDLE = (0xF2, 0xA9, 0x3B), (0x8F, 0xA3, 0xB8)


def covers(x: float, y: float, awake: bool) -> bool:
    """Whether a point of the unit square centred on 0 is part of the mark."""
    r = math.hypot(x, y)
    if not awake:
        return r <= 0.42 and math.hypot(x - 0.17, y + 0.12) > 0.34
    if r <= 0.23:
        return True
    if not 0.31 <= r <= 0.47:
        return False
    step = math.pi / 4
    angle = math.atan2(y, x)
    return abs(r * math.sin(angle - round(angle / step) * step)) <= 0.04


def bgra(size: int, awake: bool, samples: int = 4) -> bytes:
    """Top-down pixels with premultiplied alpha, as a Windows icon wants."""
    red, green, blue = AWAKE if awake else IDLE
    out, grid = bytearray(), size * samples
    for row in range(size):
        for column in range(size):
            hits = sum(
                covers((column * samples + i + 0.5) / grid - 0.5, (row * samples + j + 0.5) / grid - 0.5, awake)
                for i in range(samples)
                for j in range(samples)
            )
            alpha = 255 * hits // samples**2
            out += bytes((blue * alpha // 255, green * alpha // 255, red * alpha // 255, alpha))
    return bytes(out)
