"""Procedural Mars-themed textures for the pymars demo.

Everything here is generated at start-up with the standard library: no image
files are loaded from disk and no third-party packages are required.  Each
texture is an RGB565 :class:`pyjet3d.Texture` created from one of the helpers
below.

Coordinates and conventions
---------------------------
* Texture row 0 is the top of an image; ``v`` runs downward.
* Every surface in the demo maps a face with ``u`` to the right and ``v`` down
  as the viewer sees it.
* Colours are authored in 8-bit RGB and packed with ``pyjet3d.rgb565``.
"""

from __future__ import annotations

import math
import random

import pyjet3d

RGB = pyjet3d.rgb565

# The demo's palette.  Mars is a muted red planet, so most surfaces stay in a
# narrow band of rust, ochre and dusty grey; the robot and rocks add contrast.
SKY_TOP = (16, 10, 24)
SKY_MID = (92, 36, 30)
SKY_HORIZON = (214, 120, 64)
SKY_GLOW = (255, 186, 112)

SAND_LIGHT = (214, 138, 92)
SAND_MID = (186, 104, 70)
SAND_DARK = (138, 70, 52)
SAND_SHADOW = (92, 44, 40)

ROCK_LIGHT = (128, 100, 92)
ROCK_MID = (96, 74, 70)
ROCK_DARK = (62, 48, 48)

DUST = (226, 168, 118)
HULL = (222, 220, 214)
HULL_SHADE = (150, 148, 146)
GLASS = (86, 190, 224)
SOLAR = (34, 54, 130)
SOLAR_CELL = (64, 96, 186)
ACCENT = (240, 172, 48)
WARNING = (224, 72, 56)
LAMP = (255, 224, 140)
TYRE = (44, 42, 46)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return low if value < low else high if value > high else value


def _mix(a, b, t: float):
    t = _clamp(t)
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def _shade(color, factor: float):
    return (
        _clamp(color[0] * factor, 0, 255),
        _clamp(color[1] * factor, 0, 255),
        _clamp(color[2] * factor, 0, 255),
    )


def _texture(width: int, height: int, rows) -> pyjet3d.Texture:
    """Build a texture from ``height`` rows of ``width`` (r, g, b) tuples."""
    texture = pyjet3d.Texture(max(1, width), max(1, height))
    packed = []
    for row in rows:
        for r, g, b in row:
            packed.append(RGB(int(_clamp(r, 0, 255)),
                              int(_clamp(g, 0, 255)),
                              int(_clamp(b, 0, 255))))
    texture.set_pixels(packed)
    return texture


def _clamped_texture(width: int, height: int, rows) -> pyjet3d.Texture:
    """Like ``_texture`` but with CLAMP addressing (no tiling at the edges)."""
    texture = _texture(width, height, rows)
    texture.address_mode = 1
    return texture


def _value_noise(seed: int, cells: int):
    """Return a smooth periodic 2D value-noise sampler in the unit square."""
    rng = random.Random(seed)
    grid = [[rng.random() for _ in range(cells)] for _ in range(cells)]

    def smooth(t: float) -> float:
        return t * t * (3.0 - 2.0 * t)

    def sample(u: float, v: float) -> float:
        x = (u % 1.0) * cells
        y = (v % 1.0) * cells
        x0 = int(x) % cells
        y0 = int(y) % cells
        x1 = (x0 + 1) % cells
        y1 = (y0 + 1) % cells
        fx = smooth(x - int(x))
        fy = smooth(y - int(y))
        top = grid[y0][x0] + (grid[y0][x1] - grid[y0][x0]) * fx
        bottom = grid[y1][x0] + (grid[y1][x1] - grid[y1][x0]) * fx
        return top + (bottom - top) * fy

    return sample


def _fractal(samplers, u: float, v: float) -> float:
    total = 0.0
    weight = 0.0
    amplitude = 1.0
    for sampler in samplers:
        total += sampler(u, v) * amplitude
        weight += amplitude
        amplitude *= 0.55
    return total / weight


# ---------------------------------------------------------------------------
# Sky dome
# ---------------------------------------------------------------------------


def sky(size: int = 256) -> pyjet3d.Texture:
    """Dusty Martian sky with a bright horizon glow and a soft sun.

    The dome is a single texture: ``v`` runs from the zenith (dark violet at
    row 0) down to the horizon (ochre at the last row), matching the way the
    demo's sky box uses one quad per side with v=0 at the top.
    """
    rng = random.Random(11)
    rows = []
    for y in range(size):
        v = y / (size - 1)
        if v < 0.55:
            color = _mix(SKY_TOP, SKY_MID, v / 0.55)
        else:
            color = _mix(SKY_MID, SKY_HORIZON, (v - 0.55) / 0.45)
        # Haze bands: Mars' sky is famously dusty and uneven.
        band = 1.0 + 0.06 * math.sin(v * 9.0 + 1.3) + 0.03 * math.sin(v * 23.0)
        row = []
        for x in range(size):
            u = x / (size - 1)
            tint = band * (0.97 + 0.06 * rng.random())
            row.append(_shade(color, tint))
        rows.append(row)

    # A small sun disc and its glow, placed high on the right.
    sun_u, sun_v = 0.76, 0.30
    for y in range(size):
        v = y / (size - 1)
        for x in range(size):
            u = x / (size - 1)
            du = (u - sun_u) * 0.75  # horizontal aspect
            dv = v - sun_v
            dist = math.hypot(du, dv)
            if dist < 0.022:
                rows[y][x] = _mix(rows[y][x], (255, 250, 232), 0.95)
            elif dist < 0.16:
                glow = (1.0 - dist / 0.16) ** 2.4
                rows[y][x] = _mix(rows[y][x], SKY_GLOW, glow * 0.55)
    return _texture(size, size, rows)



def hazard(width: int = 64, height: int = 16) -> pyjet3d.Texture:
    """Diagonal black/amber warning stripes for platform lips."""
    rows = []
    for y in range(height):
        row = []
        for x in range(width):
            stripe = ((x + y) % 16) < 8
            row.append(ACCENT if stripe else (38, 30, 26))
        rows.append(row)
    return _texture(width, height, rows)


def backdrop(width: int = 64, height: int = 256) -> pyjet3d.Texture:
    """Full-screen sky gradient used behind the play field.

    Row 0 is the zenith (near-black violet).  The dusty ochre horizon sits at
    about three quarters of the way down, leaving a thin band of hazy ground
    below it: the demo stretches this texture over a camera-locked quad, so the
    horizon always lands at the same place on screen.
    """
    rng = random.Random(23)
    top = (16, 9, 24)
    high = (52, 24, 34)
    mid = (134, 58, 44)
    horizon = (250, 162, 106)
    glow = (255, 190, 132)
    below = (206, 122, 88)
    abyss = (86, 46, 46)
    horizon_v = 0.78
    rows = []
    for y in range(height):
        v = y / (height - 1)
        if v < horizon_v * 0.40:
            color = _mix(top, high, v / (horizon_v * 0.40))
        elif v < horizon_v * 0.86:
            color = _mix(high, mid, (v - horizon_v * 0.40) / (horizon_v * 0.46))
        elif v < horizon_v:
            color = _mix(mid, horizon, (v - horizon_v * 0.86) / (horizon_v * 0.14))
        elif v < horizon_v + 0.025:
            color = _mix(horizon, glow, (v - horizon_v) / 0.025)
        else:
            # Below the horizon the dust thickens and fades into shadow.
            t = (v - horizon_v - 0.025) / (1.0 - horizon_v - 0.025)
            color = _mix(glow, below, min(1.0, t * 3.0)) if t < 1.0 / 3.0 else _mix(below, abyss, (t - 1.0 / 3.0) / (2.0 / 3.0))
        streak = 0.028 * math.sin(v * 116.0 + 1.4) * max(0.0, 1.0 - abs(v - horizon_v) * 2.6)
        row = []
        for _x in range(width):
            grain = rng.uniform(-0.008, 0.008)
            row.append(_shade(color, 1.0 + streak + grain))
        rows.append(row)
    return _texture(width, height, rows)


def sand(size: int = 128) -> pyjet3d.Texture:
    """Seamless regolith with wind ripples and a few darker patches."""
    n1 = _value_noise(21, 6)
    n2 = _value_noise(22, 12)
    n3 = _value_noise(23, 28)
    rows = []
    for y in range(size):
        v = y / size
        row = []
        for x in range(size):
            u = x / size
            grain = _fractal((n1, n2, n3), u, v)
            # Wind ripples: diagonal crests, gently warped by the low octave.
            ripple = math.sin((u * 3.0 + v * 1.15 + grain * 0.55) * math.tau)
            ripple = 0.5 + 0.5 * ripple
            ridge = 0.5 + 0.5 * math.sin(v * math.tau * 9.0 + 1.2)
            value = _clamp(grain * 0.75 + ripple * 0.20 + ridge * 0.05)
            if value < 0.42:
                color = _mix(SAND_SHADOW, SAND_DARK, value / 0.42)
            elif value < 0.68:
                color = _mix(SAND_DARK, SAND_MID, (value - 0.42) / 0.26)
            else:
                color = _mix(SAND_MID, SAND_LIGHT, (value - 0.68) / 0.32)
            # Sparse pebbles: small hard dashes instead of a uniform speckle.
            if (grain * 37.0) % 1.0 < 0.055:
                color = _shade(color, 0.76)
            row.append(color)
        rows.append(row)
    return _texture(size, size, rows)


def terrain(size: int = 128) -> pyjet3d.Texture:
    """Rockier variant used for vertical cliff faces and distant mesas."""
    n1 = _value_noise(41, 5)
    n2 = _value_noise(42, 9)
    n3 = _value_noise(43, 19)
    rows = []
    for y in range(size):
        v = y / size
        row = []
        for x in range(size):
            u = x / size
            strata = 0.5 + 0.5 * math.sin(v * math.tau * 7.0 + n1(u, v) * 3.4)
            grain = _fractal((n1, n2, n3), u, v)
            value = _clamp(grain * 0.55 + strata * 0.45)
            if value < 0.45:
                color = _mix(SAND_SHADOW, SAND_DARK, value / 0.45)
            else:
                color = _mix(SAND_DARK, SAND_LIGHT, (value - 0.45) / 0.55)
            if (grain * 53.0) % 1.0 < 0.06:
                color = _shade(color, 0.8)
            row.append(color)
        rows.append(row)
    return _texture(size, size, rows)


def dust(size: int = 64) -> pyjet3d.Texture:
    """Very light, semi-random speckle for landing dust and thruster puffs."""
    n1 = _value_noise(61, 4)
    n2 = _value_noise(62, 8)
    rows = []
    for y in range(size):
        v = y / size
        row = []
        for x in range(size):
            u = x / size
            grain = _fractal((n1, n2), u, v)
            row.append(_mix(SAND_SHADOW, DUST, grain))
        rows.append(row)
    return _texture(size, size, rows)


# ---------------------------------------------------------------------------
# Flagship and robot
# ---------------------------------------------------------------------------


def hull(size: int = 64) -> pyjet3d.Texture:
    """Panelled white hull with seams, rivets and a charcoal accent."""
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            u = x / size
            v = y / size
            color = _mix(HULL_SHADE, HULL, 0.7 + 0.3 * (1.0 - v))
            panel_u = (u * 2.0) % 1.0
            panel_v = (v * 3.0) % 1.0
            seam = min(panel_u, 1.0 - panel_u) < 0.03 or min(panel_v, 1.0 - panel_v) < 0.035
            if seam:
                color = _shade(color, 0.72)
            elif 0.10 < panel_u < 0.14 and panel_v > 0.5:
                color = ACCENT
            # Rivets near panel corners.
            for cu, cv in ((0.08, 0.08), (0.92, 0.08), (0.08, 0.92), (0.92, 0.92)):
                if abs(panel_u - cu) < 0.035 and abs(panel_v - cv) < 0.045:
                    color = _shade(color, 0.8)
            row.append(color)
        rows.append(row)
    return _clamped_texture(size, size, rows)


def solar_panel(width: int = 96, height: int = 48) -> pyjet3d.Texture:
    """Blue photovoltaic cells with a bright frame."""
    rows = []
    for y in range(height):
        v = y / (height - 1)
        row = []
        for x in range(width):
            u = x / (width - 1)
            frame = u < 0.03 or u > 0.97 or v < 0.05 or v > 0.95
            if frame:
                color = _mix(HULL_SHADE, HULL, 0.8)
            else:
                cu = (u * 8.0) % 1.0
                cv = (v * 4.0) % 1.0
                grid = min(cu, 1.0 - cu) < 0.06 or min(cv, 1.0 - cv) < 0.10
                color = HULL_SHADE if grid else SOLAR
                if not grid and cu < 0.5:
                    color = _mix(color, SOLAR_CELL, 0.5)
            row.append(color)
        rows.append(row)
    return _clamped_texture(width, height, rows)


def glass(size: int = 64) -> pyjet3d.Texture:
    """Robot face plate: dark visor with two friendly cyan eyes."""
    rows = []
    for y in range(size):
        v = y / (size - 1)
        row = []
        for x in range(size):
            u = x / (size - 1)
            color = _mix((22, 28, 38), (40, 62, 74), 0.4 + 0.3 * (1.0 - v))
            # Visor window.
            if 0.06 < u < 0.94 and 0.22 < v < 0.78:
                color = _mix((14, 20, 26), (24, 34, 42), 1.0 - v)
                for eye_u in (0.34, 0.66):
                    if math.hypot((u - eye_u) * 1.6, v - 0.47) < 0.085:
                        color = GLASS
                    elif math.hypot((u - eye_u) * 1.6, v - 0.47) < 0.12:
                        color = _mix(color, GLASS, 0.35)
                # Small status LEDs along the bottom of the visor.
                if 0.55 < u < 0.92 and 0.63 < v < 0.68:
                    color = LAMP if (int(u * 20) % 3) else WARNING
            row.append(color)
        rows.append(row)
    return _clamped_texture(size, size, rows)


def chassis(size: int = 48) -> pyjet3d.Texture:
    """Robot body: striped hazard band over brushed metal."""
    rows = []
    for y in range(size):
        v = y / size
        row = []
        for x in range(size):
            u = x / size
            color = _mix(HULL_SHADE, HULL, 0.55 + 0.45 * (1.0 - v))
            if 0.12 < v < 0.30:
                stripe = (u * 6.0 + v * 4.0) % 1.0
                color = ACCENT if stripe < 0.5 else (48, 44, 42)
            elif v < 0.10:
                color = _shade(color, 0.75)
            row.append(color)
        rows.append(row)
    return _clamped_texture(size, size, rows)


def rock(size: int = 64) -> pyjet3d.Texture:
    """Mottled boulder surface; a small amount of sparkle sells the scale."""
    n1 = _value_noise(71, 3)
    n2 = _value_noise(72, 7)
    n3 = _value_noise(73, 15)
    rows = []
    for y in range(size):
        v = y / size
        row = []
        for x in range(size):
            u = x / size
            grain = _fractal((n1, n2, n3), u, v)
            value = _clamp(grain * 0.85 + 0.1)
            if value < 0.5:
                color = _mix(ROCK_DARK, ROCK_MID, value / 0.5)
            else:
                color = _mix(ROCK_MID, ROCK_LIGHT, (value - 0.5) / 0.5)
            if (grain * 61.0) % 1.0 < 0.045:
                color = _mix(color, DUST, 0.5)
            row.append(color)
        rows.append(row)
    return _texture(size, size, rows)


def tyre(size: int = 40) -> pyjet3d.Texture:
    """Side wall of a wheel: dark tyre with a bright hub and tread notches."""
    rows = []
    for y in range(size):
        v = y / (size - 1)
        row = []
        for x in range(size):
            u = x / (size - 1)
            du = (u - 0.5) * 2.0
            dv = (v - 0.5) * 2.0
            radius = math.hypot(du, dv)
            if radius < 0.34:
                color = _mix(HULL_SHADE, HULL, 0.9 - radius)
                if 0.16 < radius < 0.24 and (int(math.atan2(dv, du) * 3.0) % 2):
                    color = ACCENT
            elif radius < 0.82:
                color = TYRE
                tread = (math.atan2(dv, du) * 8.0) % 1.0
                if tread < 0.35 and radius > 0.55:
                    color = _shade(TYRE, 1.55)
            else:
                color = _shade(TYRE, 0.7)
            row.append(color)
        rows.append(row)
    return _clamped_texture(size, size, rows)


# ---------------------------------------------------------------------------
# Small screen-space art
# ---------------------------------------------------------------------------


def arrow(size: int = 32) -> pyjet3d.Texture:
    """Navigation arrow used by the on-screen HUD strip."""
    rows = []
    for y in range(size):
        v = y / (size - 1)
        row = []
        for x in range(size):
            u = x / (size - 1)
            # Triangle pointing right.
            inside = u < 0.78 and abs(v - 0.5) < 0.46 * (1.0 - u / 0.78) + 0.03
            if inside:
                color = ACCENT
                if u > 0.62 or abs(v - 0.5) < 0.10:
                    color = (255, 240, 200)
            else:
                color = (0, 0, 0)
            row.append(color)
        rows.append(row)
    texture = _clamped_texture(size, size, rows)
    texture.has_alpha = True
    texture.alpha_color = 0
    return texture


def sun(size: int = 64) -> pyjet3d.Texture:
    """Soft glowing disc used for the sun sprite in the sky."""
    rows = []
    center = (size - 1) / 2.0
    for y in range(size):
        row = []
        for x in range(size):
            dist = math.hypot(x - center, y - center) / (size * 0.5)
            core = max(0.0, 1.0 - dist * 2.6)
            halo = max(0.0, 1.0 - dist) ** 2.2
            value = _clamp(core * 1.0 + halo * 0.85)
            row.append((255 * value, 238 * value, 196 * value))
        rows.append(row)
    texture = _clamped_texture(size, size, rows)
    texture.has_alpha = True
    texture.alpha_color = 0
    return texture


def puff(size: int = 24) -> pyjet3d.Texture:
    """Round, soft particle used for jetpack exhaust and explosions."""
    rows = []
    center = (size - 1) / 2.0
    for y in range(size):
        row = []
        for x in range(size):
            dist = math.hypot(x - center, y - center) / (size * 0.5)
            value = _clamp(1.0 - dist)
            value = value * value * (3.0 - 2.0 * value)
            row.append((255 * value, 232 * value, 190 * value))
        rows.append(row)
    texture = _clamped_texture(size, size, rows)
    texture.has_alpha = True
    texture.alpha_color = 0
    return texture


def star(size: int = 32) -> pyjet3d.Texture:
    """A four-point sparkle; drawn as an additive sprite."""
    rows = []
    for y in range(size):
        v = (y / (size - 1)) * 2.0 - 1.0
        row = []
        for x in range(size):
            u = (x / (size - 1)) * 2.0 - 1.0
            dist = math.hypot(u, v)
            spike = max(0.0, 1.0 - abs(u) * 6.0) * max(0.0, 1.0 - abs(v)) + \
                max(0.0, 1.0 - abs(v) * 6.0) * max(0.0, 1.0 - abs(u))
            glow = max(0.0, 1.0 - dist)
            value = _clamp(spike * 0.9 + glow * glow * 0.7)
            row.append((255, 236, 180) if value > 0.02 else (0, 0, 0))
            if value > 0.02:
                row[-1] = (
                    255 * value,
                    236 * value,
                    180 * value,
                )
        rows.append(row)
    texture = _clamped_texture(size, size, rows)
    texture.has_alpha = True
    texture.alpha_color = 0
    return texture
