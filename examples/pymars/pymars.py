"""PyMars: a small clone of "Mars: Mars", built on PyJet + pygame.

The game
--------
You pilot a little jetpack explorer hopping between floating Martian pads.
Fuel is limited, so every landing has to count: hold Space (or the left mouse
button) to burn fuel and climb, release to fall.  Marked pads carry a fuel
crate that refills the tank.  Land softly to score and chain hops, crash into
the dust and the run restarts.

Controls
--------
================  =========================================================
Space / W / Up    Fire the jetpack (hold)
Left / A, Right/D Tilt and steer
Mouse button      Fire the jetpack (hold)
R                 Restart the run
P                 Pause
M                 Mute / unmute
F1                Debug overlay
F2                Cycle display filter (smooth / sharp)
F11 / Alt+Enter   Fullscreen
Esc / window X    Quit
================  =========================================================

Why pygame?
-----------
PyJet renders the 3D scene into an RGB565 framebuffer on the CPU.  pygame is
used as the window, input and sound layer: it is the fastest portable way to
blit that framebuffer at high frame rates (SDL 2 underneath, hardware
accelerated scaling, wheels for Windows/macOS/Linux) and it handles keyboard,
mouse, joystick and audio events for free.

Run it
------
    python -m pip install pyjet3d pygame
    python examples/pymars/pymars.py

``python examples/pymars/pymars.py --help`` lists the command-line options.
"""

from __future__ import annotations

import argparse
import math
import os
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

# Hide the pygame support banner before the import happens.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")


# ---------------------------------------------------------------------------
# Imports with friendly errors
# ---------------------------------------------------------------------------


def _import_pygame():
    try:
        import pygame
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise SystemExit(
            "This demo needs pygame for its window, input and sound.\n"
            "Install it with:  python -m pip install pygame"
        ) from exc
    return pygame


def _import_pyjet():
    try:
        import pyjet3d
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise SystemExit(
            "This demo needs the pyjet3d renderer.\n"
            "Install it with:  python -m pip install pyjet3d\n"
            "(or build the extension from the repository root)."
        ) from exc
    return pyjet3d


pygame = _import_pygame()
pyjet3d = _import_pyjet()

sys.path.insert(0, str(Path(__file__).resolve().parent))
import textures as tex  # noqa: E402  (module search path is set above)

RGB = pyjet3d.rgb565
ShadingMode = pyjet3d.ShadingMode


# ---------------------------------------------------------------------------
# Gameplay tunables
# ---------------------------------------------------------------------------

GRAVITY = 640.0
THRUST = 1060.0             # about 1.65 g: enough to climb, slow enough to aim
THRUST_FUEL = 6.0           # fuel percent per second while burning
FUEL_CRATE = 45.0           # a crate tops the tank up substantially
MAX_LANDING_SPEED = 430.0
PLAYER_RADIUS = 52.0
PLAYER_START_FUEL = 100.0
START_LIVES = 3
# The game is effectively 2.5D: pads and the explorer sit on almost the same
# plane so their sizes read consistently, while scenery layers behind them give
# parallax.  Small depth offsets keep the z-buffer honest where meshes touch.
PLATFORM_Z = 0.0
PLAYER_Z = -120.0
ROCK_Z = 420.0
HAZE_Z = 1000.0
SKY_DEPTH = 2800.0
FLOOR_Y = -2200.0
FAR_PLANE = 7000
CAMERA_Z = -1600
PLAYER_DEPTH = PLAYER_Z - CAMERA_Z

# Half-width of the world visible at the play plane.  Fixing this (rather than
# the camera FOV) is what makes the level read the same at every render
# resolution: the camera FOV is chosen to show exactly this much.
VIEW_HALF_X = 640.0
HOP_BONUS = 25
CHAIN_BONUS = 15
FUEL_BONUS = 1

# Fraction of the screen height where the painted horizon sits in the backdrop
# texture (see textures.backdrop).  Every background layer keys off this.
HORIZON_FRACTION = 0.78

# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def _hash01(value: int) -> float:
    """Deterministic pseudo-random float in [0, 1) for integer inputs."""
    value = (value * 1103515245 + 12345) & 0x7FFFFFFF
    return ((value >> 7) % 10007) / 10007.0


def quad_mesh(width, height, u_repeat=1.0, v_repeat=1.0, uv_offset=(0.0, 0.0)):
    """A quad in the XY plane facing the camera, with tiled texture coordinates.

    Winding is screen-space counter-clockwise so the default back-face culling
    keeps the face visible from the demo camera (which looks down +Z).
    """
    hw, hh = width / 2.0, height / 2.0
    u0, v0 = uv_offset
    u1 = u0 + u_repeat * 0.999
    v1 = v0 + v_repeat * 0.999
    return pyjet3d.Mesh(
        [(-hw, hh, 0.0), (hw, hh, 0.0), (hw, -hh, 0.0), (-hw, -hh, 0.0)],
        [(0, 1, 2), (0, 2, 3)],
        [],
        [(u0, v0), (u1, v0), (u1, v1), (u0, v1)],
    )


def box_mesh(width, height, depth, u_repeat=1.0, v_repeat=1.0):
    """A closed box; every face is textured with the same (0..1) mapping."""
    hw, hh, hd = width / 2.0, height / 2.0, depth / 2.0
    su, sv = u_repeat * 0.999, v_repeat * 0.999
    vertices: list[tuple] = []
    indices: list[tuple] = []
    uvs: list[tuple] = []

    def face(corners):
        base = len(vertices)
        vertices.extend(corners)
        uvs.extend([(0.0, 0.0), (su, 0.0), (su, sv), (0.0, sv)])
        indices.append((base, base + 1, base + 2))
        indices.append((base, base + 2, base + 3))

    face([(-hw, hh, -hd), (hw, hh, -hd), (hw, -hh, -hd), (-hw, -hh, -hd)])   # front
    face([(-hw, -hh, hd), (hw, -hh, hd), (hw, hh, hd), (-hw, hh, hd)])       # back
    face([(-hw, hh, hd), (-hw, hh, -hd), (-hw, -hh, -hd), (-hw, -hh, hd)])   # left
    face([(hw, hh, -hd), (hw, hh, hd), (hw, -hh, hd), (hw, -hh, -hd)])       # right
    face([(-hw, hh, -hd), (-hw, hh, hd), (hw, hh, hd), (hw, hh, -hd)])       # top
    face([(-hw, -hh, hd), (-hw, -hh, -hd), (hw, -hh, -hd), (hw, -hh, hd)])   # bottom
    return pyjet3d.Mesh(vertices, indices, [], uvs)


def island_mesh(width, height, u_repeat=1.0, jag=0.0):
    """Tapered rock silhouette: wide at the top, narrowing to a rounded point.

    ``jag`` skews the lower vertices horizontally (in [-1, 1]) so a group of
    islands does not look stamped from the same mould.
    """
    hw = width / 2.0
    su = u_repeat * 0.999
    verts = [
        (-hw, 0.0, 0.0),
        (hw, 0.0, 0.0),
        (hw * (0.62 - jag * 0.10), -height * 0.30, 0.0),
        (hw * (0.30 - jag * 0.14), -height * 0.62, 0.0),
        (hw * (0.05 - jag * 0.10), -height, 0.0),
        (-hw * (0.34 + jag * 0.12), -height * 0.66, 0.0),
        (-hw * (0.70 + jag * 0.08), -height * 0.28, 0.0),
    ]
    uvs = [
        (0.0, 0.0),
        (su, 0.0),
        (su * 0.80, 0.30),
        (su * 0.62, 0.62),
        (su * 0.50, 1.0),
        (su * 0.34, 0.64),
        (su * 0.18, 0.28),
    ]
    return pyjet3d.Mesh(
        verts,
        [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 5), (0, 5, 6)],
        [],
        uvs,
    )


def trapezoid_mesh(bottom_width, top_width, height, u_repeat=1.0):
    """A flat-topped mesa silhouette (front face only)."""
    bw, tw, hh = bottom_width / 2.0, top_width / 2.0, height / 2.0
    s = u_repeat * 0.999
    return pyjet3d.Mesh(
        [(-bw, hh, 0.0), (bw, hh, 0.0), (tw, -hh, 0.0), (-tw, -hh, 0.0)],
        [(0, 1, 2), (0, 2, 3)],
        [],
        [(0.0, 0.0), (s, 0.0), (s, s), (0.0, s)],
    )


# ---------------------------------------------------------------------------
# Level content
# ---------------------------------------------------------------------------


@dataclass
class Platform:
    x: float
    y: float
    width: float
    fuel: bool
    beacon: bool = False


@dataclass
class Crate:
    platform: Platform
    taken: bool = False


@dataclass
class Dust:
    x: float
    y: float
    vx: float
    vy: float
    life: float
    max_life: float
    size: int
    color: tuple


@dataclass
class GameState:
    fuel: float = PLAYER_START_FUEL
    lives: int = START_LIVES
    score: int = 0
    hops: int = 0
    chain: int = 0
    best_chain: int = 0
    altitude: float = 0.0
    best_altitude: float = 0.0
    paused: bool = False
    crashed: bool = False
    crash_timer: float = 0.0
    crash_reason: str = ""
    message: str = "Hold SPACE to fly"
    message_timer: float = 2.5
    started: bool = False
    muted: bool = False
    elapsed: float = 0.0
    frames: int = 0


class Level:
    """Procedurally generated pads and scenery around the player."""

    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.platforms: list[Platform] = []
        self.crates: list[Crate] = []
        self.rocks: list[tuple] = []
        self.ceiling = 0.0
        self._add_platform(-260.0, 0.0, 420.0, True, beacon=True)
        self._add_platform(330.0, 90.0, 380.0, True)
        for _ in range(7):
            self._extend()

    # -- pads ---------------------------------------------------------------

    def _add_platform(self, x, y, width, fuel, beacon=False):
        platform = Platform(x=x, y=y, width=width, fuel=fuel, beacon=beacon)
        self.platforms.append(platform)
        self.ceiling = max(self.ceiling, y)
        if fuel:
            self.crates.append(Crate(platform=platform))
        return platform

    def _extend(self):
        """Append the next pad to the right of the current rightmost one.

        The route is a gentle side-scroller: pads advance mostly horizontally
        with a small rise, which keeps the next landing target on screen and
        makes the jetpack about steering rather than about climbing a tower.
        """
        right = max(self.platforms, key=lambda p: p.x)
        dx = self.rng.uniform(420.0, 560.0)
        # Keep the chain inside a narrow vertical band.  A run should feel like
        # hopping sideways along floating islands, not like climbing a tower:
        # an unbounded rise would eventually leave the pads off screen.
        centre = -right.x * 0.012
        dy = self.rng.uniform(-120.0, 120.0)
        target_y = centre + dy
        target_y = max(right.y - 150.0, min(right.y + 150.0, target_y))
        width = self.rng.choice([300.0, 340.0, 380.0, 420.0])
        fuel = self.rng.random() < 0.9
        self._add_platform(right.x + dx, right.y + dy, width, fuel)
        self._add_rocks(right.x + dx, right.y + dy)

    def _add_rocks(self, x, y):
        """Scatter a couple of floating boulders near a pad for parallax."""
        for _ in range(self.rng.randint(0, 2)):
            self.rocks.append(
                (
                    x + self.rng.uniform(-320.0, 320.0),
                    y + self.rng.uniform(-160.0, 190.0),
                    self.rng.uniform(34.0, 76.0),
                    self.rng.uniform(0.0, 360.0),
                    self.rng.uniform(0.75, 1.0),
                )
            )

    def rescue_platform(self, x: float, feet: float):
        """A pad the explorer is about to fall past, close enough to grab.

        Returns the pad whose deck lies just below the feet and whose edge is
        within reach, which lets a near miss turn into a scramble onto the deck
        instead of a fatal drop.
        """
        best = None
        for platform in self.platforms:
            gap = feet - platform.y
            # Only a genuine near miss qualifies: the feet are just below the
            # deck (already fell past it) but within grabbing distance.  A
            # clean approach from above must be left to the landing test.
            if gap > 2.0 or gap < -22.0:
                continue
            if abs(x - platform.x) > platform.width * 0.5 + PLAYER_RADIUS * 1.4:
                continue
            if best is None or platform.y > best.y:
                best = platform
        return best

    def ensure_ahead(self, altitude: float):
        while max(p.x for p in self.platforms) < altitude + 1400.0:
            self._extend()
        cutoff = altitude - 1000.0
        stale = [p for p in self.platforms if p.x < cutoff]
        if stale:
            stale_ids = {id(p) for p in stale}
            self.platforms = [p for p in self.platforms if id(p) not in stale_ids]
            self.crates = [c for c in self.crates if id(c.platform) not in stale_ids]

    def platform_under(self, x: float, y: float) -> Platform | None:
        best = None
        for platform in self.platforms:
            if platform.y > y:
                continue
            if abs(x - platform.x) > platform.width / 2.0:
                continue
            if best is None or platform.y > best.y:
                best = platform
        return best

    def landing_platform(self, x: float, prev_bottom: float, bottom: float):
        """Return the pad the explorer just touched down on, if any.

        Landing is intentionally forgiving, the way it is in Mars: Mars.  A pad
        counts as touched when the feet sweep through a slab that starts at the
        deck plane and extends a little above it, which covers fast falls that
        skip over the deck in a single frame.  ``platform.y`` is the deck
        surface the explorer stands on.
        """
        for platform in self.platforms:
            deck = platform.y
            if min(prev_bottom, bottom) > deck + 8.0:
                continue          # still clearly above the deck
            if max(prev_bottom, bottom) < deck - 26.0:
                continue          # clearly underneath it
            if abs(x - platform.x) <= platform.width * 0.5 + PLAYER_RADIUS * 1.6:
                return platform
        return None


# ---------------------------------------------------------------------------
# Art: textures and materials
# ---------------------------------------------------------------------------


class Art:
    """Textures and materials shared by every mesh in the demo."""

    def __init__(self):
        self.textures = {
            "backdrop": tex.backdrop(64, 256),
            "dark": tex.backdrop(64, 256),
            "sand": tex.sand(128),
            "terrain": tex.terrain(128),
            "hull": tex.hull(64),
            "solar": tex.solar_panel(96, 48),
            "glass": tex.glass(64),
            "chassis": tex.chassis(48),
            "rock": tex.rock(64),
            "tyre": tex.tyre(40),
            "dust": tex.dust(64),
            "star": tex.star(32),
            "arrow": tex.arrow(32),
            "hazard": tex.hazard(64, 16),
            "sun": tex.sun(72),
            "puff": tex.puff(28),
            "puff_m": tex.puff(18),
            "puff_s": tex.puff(12),
            "puff_xs": tex.puff(8),
        }

        def material(key, shading, tint=0xFFFF, alpha=255):
            mat = pyjet3d.Material(tint)
            mat.diffuse_map = self.textures[key]
            mat.shadingMode = shading
            mat.alpha = alpha
            return mat

        self.backdrop = material("backdrop", ShadingMode.UNLIT)
        self.far_ridge = material("sand", ShadingMode.UNLIT, tint=RGB(120, 62, 62))
        self.near_ridge = material("terrain", ShadingMode.UNLIT, tint=RGB(96, 48, 54))
        self.hull = material("hull", ShadingMode.FLAT)
        self.solar = material("solar", ShadingMode.FLAT)
        self.glass = material("glass", ShadingMode.UNLIT)
        self.chassis = material("chassis", ShadingMode.FLAT)
        self.rock = material("rock", ShadingMode.FLAT)
        self.tyre = material("tyre", ShadingMode.FLAT)
        self.hazard = material("hazard", ShadingMode.UNLIT)
        self.dust = material("dust", ShadingMode.UNLIT, alpha=110)

        self.star_texture = self.textures["star"]
        self.sun_texture = self.textures["sun"]
        self.puff_texture = self.textures["puff"]
        # Particle sprites follow their texture's size, so keep a few sizes
        # around and pick the closest one per particle.
        self.puff_sizes = [
            self.textures["puff_xs"],
            self.textures["puff_s"],
            self.textures["puff_m"],
            self.textures["puff"],
        ]
        self.puff_texture_size = [8, 12, 18, 28]
        self.flame_texture = self.textures["puff"]


# ---------------------------------------------------------------------------
# Player
# ---------------------------------------------------------------------------


@dataclass
class Player:
    x: float = 0.0
    y: float = 0.0
    vx: float = 0.0
    vy: float = 0.0
    tilt: float = 0.0
    thrusting: bool = False
    ground: Platform | None = None
    airborne_for: float = 0.0   # seconds since leaving the last deck


# ---------------------------------------------------------------------------
# The game model (no pygame window; renders into a PyJet Scene)
# ---------------------------------------------------------------------------


class MarsGame:
    def __init__(self, width: int = 640, height: int = 360, seed: int | None = None):
        self.width = width
        self.height = height
        self.seed = seed if seed is not None else random.randrange(1 << 30)
        self.rng = random.Random(self.seed ^ 0x5EED)
        self.art = Art()
        self.level = Level(self.seed)
        self.player = Player()
        self.state = GameState()
        self.dust: list[Dust] = []
        self.cam_x = 0.0
        self.cam_y = 40.0
        self.shake = 0.0
        self.fade = 1.0
        self.time = 0.0

        # FOV comes from a fixed virtual camera distance so the visible world
        # at the player's plane is the same at any render resolution.
        self._set_view(width, height)

        self.scene = pyjet3d.Scene(width, height)
        self.camera = pyjet3d.Camera()
        self.camera.setPosition(0, 0, CAMERA_Z)
        self.camera.setRotation(0, 0, 0)
        self.camera.nearPlane = 4
        self.camera.farPlane = FAR_PLANE
        self.scene.setCamera(self.camera)
        self.camera.setFOV(self.fov, width)
        self.scene.setThreadCount(0)
        self.scene.setDirectionalLight(
            pyjet3d.DirectionalLight(215, 40, 255, 236, 208, 255)
        )
        self.scene.setAmbientLight(pyjet3d.AmbientLight(128, 100, 96))
        self.scene.setBackcolor(RGB(24, 14, 28))

        self._make_sprite_pools()

        self.reset()

    # -- lifecycle ----------------------------------------------------------

    def _set_view(self, width, height):
        """Derive the camera FOV so the play plane always shows VIEW_HALF_X.

        Fixing the visible world width instead of the field of view keeps the
        level, the pads and the explorer in the same proportions whether the
        game renders at 320x180 or 640x360; only the pixel density changes.
        """
        self.view_half_x = VIEW_HALF_X
        self.view_half_y = VIEW_HALF_X * height / width
        half_fov = math.atan(VIEW_HALF_X / PLAYER_DEPTH)
        self.fov = math.degrees(2.0 * half_fov)
        self.focal = (width / 2.0) / math.tan(half_fov)

    def reset(self):
        self.level = Level(self.seed)
        self.player = Player(x=0.0, y=0.0)
        self.player.ground = self.level.platforms[0]
        self.player.y = self.level.platforms[0].y + PLAYER_RADIUS
        self.state = GameState()
        self.dust.clear()
        self.cam_x = self.player.x
        self.cam_y = self.player.y + self.view_half_y * 0.14
        self.shake = 0.0
        self.fade = 1.0
        for sprite in self.spark_pool:
            sprite.enabled = False

    def resize(self, width: int, height: int):
        """Re-create the renderer for a new internal resolution."""
        if width == self.width and height == self.height:
            return
        self.width = width
        self.height = height
        self._set_view(width, height)
        self.scene = pyjet3d.Scene(width, height)
        self.scene.setCamera(self.camera)
        self.camera.setFOV(self.fov, width)
        self.scene.setThreadCount(0)
        self.scene.setDirectionalLight(
            pyjet3d.DirectionalLight(215, 40, 255, 236, 208, 255)
        )
        self.scene.setAmbientLight(pyjet3d.AmbientLight(128, 100, 96))
        self.scene.setBackcolor(RGB(24, 14, 28))

    def _make_sprite_pools(self):
        """Create the sun sprite, the exhaust sprites and the particle pool."""
        self.sun_sprite = self.scene.add_sprite(RGB(0, 0, 0), 72, 72, z_order=50)
        self.sun_sprite.set_texture(self.art.sun_texture, alpha=210)
        self.sun_sprite.blend_additive = True
        # Two additive puffs per nozzle give the exhaust a soft, flickering body.
        self.flame_sprites = []
        for _ in range(4):
            sprite = self.scene.add_sprite(RGB(0, 0, 0), 28, 28, z_order=40)
            sprite.set_texture(self.art.puff_texture, alpha=200)
            sprite.blend_additive = True
            sprite.enabled = False
            self.flame_sprites.append(sprite)
        self.spark_pool = []
        self.spark_bucket = []
        for _ in range(64):
            sprite = self.scene.add_sprite(RGB(0, 0, 0), 28, 28, z_order=60)
            sprite.set_texture(self.art.puff_texture, alpha=180)
            sprite.blend_additive = True
            sprite.enabled = False
            self.spark_pool.append(sprite)
            self.spark_bucket.append(3)

    # -- simulation ---------------------------------------------------------

    def say(self, text: str, seconds: float = 1.6):
        self.state.message = text
        self.state.message_timer = seconds

    def update(self, dt: float, thrust: bool, tilt: float):
        state = self.state
        if state.paused:
            return
        dt = min(max(dt, 0.0), 0.05)
        self.time += dt
        state.elapsed += dt
        state.frames += 1
        if state.message_timer > 0.0:
            state.message_timer = max(0.0, state.message_timer - dt)
        self.shake = max(0.0, self.shake - dt * 26.0)
        self.fade = max(0.0, self.fade - dt * 1.4)

        if state.crashed:
            state.crash_timer += dt
            self._update_dust(dt)
            self._follow_camera(dt)
            if state.crash_timer > 1.15:
                self._respawn()
            return

        player = self.player
        if self.fade > 0.95 and not state.started and not thrust:
            # Opening shot: hover in place until the player takes control.
            self._update_dust(dt)
            self._follow_camera(dt)
            return

        # Vertical motion ---------------------------------------------------
        player.thrusting = thrust and state.fuel > 0.0
        if player.thrusting:
            player.vy += THRUST * dt
            state.fuel = max(0.0, state.fuel - THRUST_FUEL * dt)
            self._emit_thrust(dt)
        player.vy -= GRAVITY * dt
        player.vy = max(-820.0, min(760.0, player.vy))

        # Horizontal steering ----------------------------------------------
        player.vx += 760.0 * tilt * dt
        player.vx *= max(0.0, 1.0 - 2.2 * dt)
        player.vx = max(-620.0, min(620.0, player.vx))
        player.tilt += (tilt * 0.9 - player.tilt) * min(1.0, dt * 7.0)

        prev_bottom = player.y - PLAYER_RADIUS
        was_grounded = player.ground is not None
        player.x += player.vx * dt
        player.y += player.vy * dt
        bottom = player.y - PLAYER_RADIUS

        # No side walls: the route runs to the right and the field grows ahead
        # of the explorer.  Only a soft back-stop keeps them from drifting away
        # from the route entirely.
        back_stop = self.cam_x - self.view_half_x * 0.9
        if player.x < back_stop:
            player.x = back_stop
            player.vx = max(player.vx, 0.0)

        # Ground contact ----------------------------------------------------
        # While standing on a pad the explorer is glued to it, but a strong
        # enough burn has to be able to lift them off again: takeoff is what
        # makes the game playable, so it is handled before the snap-back.
        if was_grounded:
            ground = player.ground
            # ``Platform.width`` is a full width, so half of it is the edge.
            off_edge = abs(player.x - ground.x) > ground.width * 0.5 + PLAYER_RADIUS * 0.9
            lifting = player.thrusting and player.thrusting * THRUST > GRAVITY
            if off_edge:
                player.ground = None       # walked off the edge
            elif lifting:
                player.ground = None       # burned off the deck
                player.vy = max(player.vy, 125.0)
                player.airborne_for = 0.0
            else:
                player.y = ground.y + PLAYER_RADIUS
                player.vy = 0.0
                player.tilt *= 0.5
                bottom = ground.y
        # Touchdown is tested on every frame, not just while descending: a
        # small upward drift while skimming a deck should still count as a
        # landing, exactly like the forgiving feel of the real game.  The short
        # window after takeoff stops the launch impulse from re-triggering a
        # landing on the deck we just left.
        if player.ground is None:
            player.airborne_for += dt
            if player.airborne_for > 0.22 and player.vy <= 90.0:
                pad = self.level.landing_platform(player.x, prev_bottom, bottom)
                if pad is not None:
                    self._land(pad)

        # Rescue: falling fast *past* a pad is caught at its edge, which keeps
        # a near miss from ending the run.  Only a genuine drop through empty
        # sky reaches the dust floor.  This runs after the landing test so a
        # clean touchdown is never downgraded to a rescue.
        if player.ground is None and player.vy < -120.0:
            rescue = self.level.rescue_platform(player.x, bottom)
            if rescue is not None:
                self._rescue(rescue)
        if player.y < FLOOR_Y - 200.0:
            self._crash("Lost to the Martian dust")
            return
        # Do not let a long burn escape the level: cap the climb a little above
        # the pad band, then let gravity bring the player back into it.
        ceiling = max(p.y for p in self.level.platforms) + self.view_half_y * 0.75
        if player.y > ceiling:
            player.y = ceiling
            player.vy = min(player.vy, 0.0)

        # Progress ----------------------------------------------------------
        state.altitude = player.y
        if player.y > state.best_altitude:
            state.best_altitude = player.y
        self.level.ensure_ahead(player.x)
        self._update_dust(dt)
        self._follow_camera(dt)

    def _land(self, pad: Platform):
        state = self.state
        player = self.player
        speed = max(0.0, -player.vy)
        player.vy = 0.0
        player.y = pad.y + PLAYER_RADIUS
        player.ground = pad
        player.airborne_for = 0.0
        player.vx *= 0.25
        if speed > MAX_LANDING_SPEED:
            self._crash("Too fast! The jetpack blew a gasket")
            return
        state.chain += 1
        state.best_chain = max(state.best_chain, state.chain)
        state.hops += 1
        gain = HOP_BONUS + max(0, int(speed)) // 4
        gain += CHAIN_BONUS * (state.chain - 1)
        state.score += gain
        self.shake = max(self.shake, min(6.0, speed * 0.025))
        if speed > 90.0:
            self._burst(pad.x, pad.y + 6.0, 8, (255, 190, 130))
        for crate in self.level.crates:
            if crate.platform is pad and not crate.taken:
                crate.taken = True
                restored = min(FUEL_CRATE, 100.0 - state.fuel)
                state.fuel = min(100.0, state.fuel + FUEL_CRATE)
                state.score += int(restored) * FUEL_BONUS
                self.say(f"+{int(restored)}% fuel", 1.2)
                self._burst(crate.platform.x, crate.platform.y + 40.0, 10, (255, 226, 150))
                if self.on_sound:
                    self.on_sound("pickup")
                break

    def _rescue(self, pad: Platform):
        """Catch a near miss: pull the explorer up onto the deck and re-arm."""
        state = self.state
        player = self.player
        player.ground = pad
        player.x = max(
            pad.x - pad.width * 0.45, min(pad.x + pad.width * 0.45, player.x)
        )
        player.y = pad.y + PLAYER_RADIUS
        player.vx *= 0.2
        player.vy = 0.0
        player.airborne_for = 0.0
        state.chain = 0
        self.shake = max(self.shake, 4.0)
        self.say("Grabbed the edge!", 1.1)

    def _crash(self, reason: str):
        state = self.state
        if state.crashed:
            return
        state.crashed = True
        state.crash_reason = reason
        state.crash_timer = 0.0
        state.chain = 0
        self.shake = 14.0
        self._burst(self.player.x, self.player.y, 26, (255, 140, 80))
        if self.on_sound:
            self.on_sound("crash")

    def _respawn(self):
        state = self.state
        if state.lives > 1:
            state.lives -= 1
        else:
            # Out of lives: the run ends, the field resets below the player.
            best = state.best_altitude
            score = state.score
            lives_score = state.hops
            self.level = Level(self.seed + int(state.elapsed * 1000) % 9973)
            state.lives = START_LIVES
            state.score = score
            state.hops = lives_score
            state.best_altitude = best
            self.say("New field ahead")
        state.crashed = False
        state.fuel = PLAYER_START_FUEL
        pad = self.level.platform_under(self.player.x, self.player.y + 40.0)
        if pad is None:
            pad = min(
                self.level.platforms,
                key=lambda p: abs(p.x - self.player.x),
            )
        self.player = Player(x=pad.x, y=pad.y + PLAYER_RADIUS, ground=pad)
        self.cam_x = self.player.x
        self.cam_y = self.player.y + self.view_half_y * 0.14
        if self.on_sound:
            self.on_sound("respawn")
        if not state.started:
            self.say("Hold SPACE to fly")

    # -- duff ----------------------------------------------------------------

    on_sound = None

    def _emit_thrust(self, dt):
        if self.rng.random() > dt * 55.0:
            return
        self.dust.append(
            Dust(
                x=self.player.x + self.rng.uniform(-5.0, 5.0),
                y=self.player.y - PLAYER_RADIUS * 0.7,
                vx=self.rng.uniform(-40.0, 40.0) - self.player.vx * 0.3,
                vy=-self.rng.uniform(80.0, 190.0),
                life=0.35,
                max_life=0.35,
                size=self.rng.randint(5, 10),
                color=(255, 214, 140),
            )
        )

    def _burst(self, x, y, count, color):
        for _ in range(count):
            angle = self.rng.uniform(0.0, math.tau)
            speed = self.rng.uniform(40.0, 260.0)
            life = self.rng.uniform(0.35, 0.9)
            self.dust.append(
                Dust(
                    x=x,
                    y=y,
                    vx=math.cos(angle) * speed,
                    vy=math.sin(angle) * speed,
                    life=life,
                    max_life=life,
                    size=self.rng.randint(6, 14),
                    color=color,
                )
            )

    def _update_dust(self, dt):
        alive = []
        for p in self.dust:
            p.life -= dt
            if p.life <= 0.0:
                continue
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.vy -= GRAVITY * 0.35 * dt
            p.vx *= max(0.0, 1.0 - 1.6 * dt)
            alive.append(p)
        self.dust = alive[-64:]

    def _follow_camera(self, dt):
        """Side-scroller camera: a wide dead zone horizontally, a soft one up.

        The explorer sits at about a third of the screen from the left so there
        is always more runway ahead than behind: the next pad has to be visible
        before it becomes the target.  Vertically the camera only creeps, so
        the horizon stays put and the scene does not bob.
        """
        dead_x = self.view_half_x * 0.18
        dx = self.player.x - self.cam_x
        if dx > dead_x:
            self.cam_x += (dx - dead_x) * min(1.0, dt * 4.5)
        elif dx < -dead_x * 0.7:
            self.cam_x += (dx + dead_x * 0.7) * min(1.0, dt * 4.5)

        lead = self.view_half_y * 0.14
        target_y = self.player.y + lead
        self.cam_y += (target_y - self.cam_y) * min(1.0, dt * 5.5)

    # -- rendering ----------------------------------------------------------

    def build_scene(self):
        scene = self.scene
        scene.clear_meshes()

        shake_x = shake_y = 0.0
        if self.shake > 0.05:
            shake_x = self.rng.uniform(-self.shake, self.shake)
            shake_y = self.rng.uniform(-self.shake, self.shake)
        cam_x = self.cam_x + shake_x
        cam_y = self.cam_y + shake_y
        self.camera.setPosition(round(cam_x), round(cam_y), CAMERA_Z)
        self.camera.setFOV(self.fov, self.width)

        self._build_backdrop(cam_x, cam_y)
        self._build_ridges(cam_x, cam_y)
        self._build_scenery(cam_x, cam_y)
        self._build_platforms(cam_x, cam_y)
        self._build_player(cam_x, cam_y)
        self._update_sprites(cam_x, cam_y)

    # The sky is one camera-locked quad carrying a painted gradient texture,
    # plus parallax mesa silhouettes on the horizon.
    def _build_backdrop(self, cam_x, cam_y):
        """Camera-locked sky gradient plus two parallax ridges.

        The gradient quad is sized to exactly fill the frustum at SKY_DEPTH, so
        the painted horizon in the texture lands at exactly HORIZON_FRACTION of
        the screen height at every resolution.
        """
        depth = SKY_DEPTH - CAMERA_Z
        half_h = math.tan(math.radians(self.fov) / 2.0) * depth
        half_w = half_h * self.width / self.height

        backdrop = quad_mesh(half_w * 2.0, half_h * 2.0)
        backdrop.setPosition(round(cam_x), round(cam_y), SKY_DEPTH)
        backdrop.ignoreZBuffer = True
        backdrop.noWriteZBuffer = True
        self.scene.addMesh(backdrop, self.art.backdrop)

    def _build_ridges(self, cam_x, cam_y):
        """One row of distant mesa silhouettes just under the painted horizon.

        Mars: Mars has no ground under the pads, so this faint ridge is the only
        background geometry: it anchors the eye without competing with the
        platforms.
        """
        depth_z = 1500.0
        half_h = math.tan(math.radians(self.fov) / 2.0) * depth_z
        half_w = half_h * self.width / self.height
        row_y = self.world_y_for(HORIZON_FRACTION, depth_z, cam_y)
        step = half_w * 0.62
        offset = cam_x * 0.08
        first = math.floor((offset - half_w * 1.6) / step) - 1
        for index in range(first, first + 12):
            jitter = _hash01(index * 23 + 11)
            height = 150.0 + 210.0 * jitter
            width = step * (1.6 + 1.1 * jitter)
            # Narrow-topped mesas with their bases well below the horizon line,
            # so the ridge reads as distant terrain instead of a strip of bars.
            mesa = trapezoid_mesh(width, width * 0.42, height)
            mesa.setPosition(
                round(index * step + offset + jitter * step * 0.4),
                round(row_y - height * 0.5 - height * 0.18),
                depth_z,
            )
            mesa.noWriteZBuffer = True
            self.scene.addMesh(mesa, self.art.far_ridge)

    def _build_scenery(self, cam_x, cam_y):
        """Floating boulders between the pads add motion parallax."""
        for (rx, ry, size, spin, scale) in self.level.rocks:
            if abs(ry - cam_y) > 850.0:
                continue
            if abs(rx - cam_x) > self.view_half_x * 2.2:
                continue
            rock = box_mesh(size, size * 0.85 * scale, size * 0.7)
            rock.setRotation(int(spin) % 360, int(spin * 1.7) % 360, int(spin * 0.6) % 360)
            rock.setPosition(round(rx), round(ry), ROCK_Z)
            self.scene.addMesh(rock, self.art.rock)

    def _build_platforms(self, cam_x, cam_y):
        for pad in self.level.platforms:
            if abs(pad.y - cam_y) > 760.0:
                continue
            if abs(pad.x - cam_x) > self.view_half_x * 1.8:
                continue
            self._build_pad(pad)

    def _build_pad(self, pad):
        x = round(pad.x)
        y = round(pad.y)
        half = pad.width / 2.0
        seed = int(_hash01(int(pad.x) * 3 + int(pad.y)) * 1000.0)

        # Rock underside: a shallow tapered slab, the way the pads in Mars: Mars
        # look (a plate of rock, not a mountain).  A second, slightly rotated
        # slab behind it breaks up the silhouette.
        island_height = 120.0 + 90.0 * _hash01(seed + 3)
        island = island_mesh(
            pad.width * 1.02, island_height, u_repeat=1.6,
            jag=(seed % 21) / 10.0 - 1.0,
        )
        island.setPosition(x, y - 20.0, PLATFORM_Z - 8.0)
        self.scene.addMesh(island, self.art.rock)

        rear = island_mesh(
            pad.width * 0.88, island_height * 0.78, u_repeat=1.3,
            jag=(seed % 13) / 6.5 - 1.0,
        )
        rear.setPosition(round(x + 22.0), y - 38.0, PLATFORM_Z + 26.0)
        self.scene.addMesh(rear, self.art.rock)

        # Deck: dark rim under a light plate.  The plate's top face is exactly
        # at pad.y, which is the plane the physics lands on.
        rim = box_mesh(pad.width + 22.0, 26.0, 120.0)
        rim.setPosition(x, y - 32.0, PLATFORM_Z + 4.0)
        self.scene.addMesh(rim, self.art.chassis)
        deck = box_mesh(pad.width, 22.0, 110.0)
        deck.setPosition(x, y - 16.0, PLATFORM_Z)
        self.scene.addMesh(deck, self.art.hull)
        lip = quad_mesh(pad.width * 0.99, 15.0, u_repeat=6.0)
        lip.setPosition(x, y - 12.0, PLATFORM_Z - 56.0)
        self.scene.addMesh(lip, self.art.hazard)

        # Deck furniture: solar panel on one side, beacon lamp on the other.
        panel = box_mesh(pad.width * 0.32, 42.0, 14.0)
        panel.setPosition(round(x + half * 0.56), y + 21.0, PLATFORM_Z - 30.0)
        self.scene.addMesh(panel, self.art.solar)

        beacon_x = x - half * 0.80
        post = box_mesh(10.0, 26.0, 10.0)
        post.setPosition(round(beacon_x), y + 13.0, PLATFORM_Z - 38.0)
        self.scene.addMesh(post, self.art.chassis)
        lamp = quad_mesh(16.0, 15.0)
        lamp.setPosition(round(beacon_x), y + 31.0, PLATFORM_Z - 45.0)
        self.scene.addMesh(lamp, self.art.glass)

        for crate in self.level.crates:
            if crate.platform is pad and not crate.taken:
                self._build_crate(pad)

    def _build_crate(self, pad):
        x = round(pad.x - pad.width * 0.26)
        y = round(pad.y)
        can = box_mesh(42.0, 40.0, 32.0)
        can.setPosition(x, y + 19.0, PLATFORM_Z - 34.0)
        self.scene.addMesh(can, self.art.solar)
        band = quad_mesh(44.0, 10.0)
        band.setPosition(x, y + 19.0, PLATFORM_Z - 51.0)
        self.scene.addMesh(band, self.art.hazard)
        cap = box_mesh(23.0, 8.0, 21.0)
        cap.setPosition(x, y + 43.0, PLATFORM_Z - 34.0)
        self.scene.addMesh(cap, self.art.chassis)

    def _build_player(self, cam_x, cam_y):
        player = self.player
        x = round(player.x)
        y = round(player.y)
        tilt = round(player.tilt * 14.0)

        if self.state.crashed and self.state.crash_timer > 0.2:
            return  # the explorer is gone; only dust remains

        if player.thrusting:
            # Exhaust is drawn as soft billboards: an opaque lit quad looks
            # like a wooden block, a colour-keyed puff reads as fire.  The
            # sprites are placed in _update_sprites where screen space is known.
            self._flame_active = True
        else:
            self._flame_active = False

        # Legs / landing gear.
        for side in (-1.0, 1.0):
            leg = box_mesh(23.0, 42.0, 23.0)
            leg.setPosition(round(x + side * 31.0), round(y - 59.0), PLAYER_Z + 2.0)
            self.scene.addMesh(leg, self.art.tyre)
            boot = box_mesh(37.0, 14.0, 28.0)
            boot.setPosition(round(x + side * 33.0), round(y - 83.0), PLAYER_Z + 2.0)
            self.scene.addMesh(boot, self.art.tyre)

        # Torso.
        body = box_mesh(66.0, 66.0, 52.0)
        body.setRotation(0, 0, tilt)
        body.setPosition(x, y - 9.0, PLAYER_Z)
        self.scene.addMesh(body, self.art.chassis)
        belt = quad_mesh(70.0, 14.0)
        belt.setRotation(0, 0, tilt)
        belt.setPosition(x, round(y - 24.0), PLAYER_Z - 29.0)
        self.scene.addMesh(belt, self.art.solar)

        # Jetpack tanks behind the shoulders.
        for side in (-1.0, 1.0):
            tank = box_mesh(28.0, 56.0, 31.0)
            tank.setRotation(0, 0, tilt)
            tank.setPosition(round(x + side * 31.0), round(y + 5.0), PLAYER_Z + 34.0)
            self.scene.addMesh(tank, self.art.solar)

        # Helmet: dark visor glass with a bright reflective stripe.
        helmet = box_mesh(58.0, 52.0, 52.0)
        helmet.setRotation(0, 0, tilt)
        helmet.setPosition(x, y + 42.0, PLAYER_Z - 9.0)
        self.scene.addMesh(helmet, self.art.hull)
        visor = quad_mesh(47.0, 28.0)
        visor.setRotation(0, 0, tilt)
        visor.setPosition(x, y + 42.0, PLAYER_Z - 36.0)
        self.scene.addMesh(visor, self.art.glass)
        glint = quad_mesh(19.0, 9.0)
        glint.setPosition(round(x - 9.0), round(y + 50.0), PLAYER_Z - 37.0)
        self.scene.addMesh(glint, self.art.hull)

        antenna = box_mesh(7.0, 32.0, 7.0)
        antenna.setPosition(round(x + 19.0), round(y + 81.0), PLAYER_Z - 5.0)
        self.scene.addMesh(antenna, self.art.chassis)

    # -- screen-space sprites ----------------------------------------------

    def px_per_unit(self, depth=PLAYER_DEPTH):
        return self.focal / depth

    def world_y_for(self, screen_fraction, depth, cam_y):
        """World Y that projects to ``screen_fraction`` (0 = top) at ``depth``."""
        half = math.tan(math.radians(self.fov) / 2.0) * depth
        return cam_y + (0.5 - screen_fraction) * 2.0 * half

    def world_x_for(self, screen_fraction, depth, cam_x):
        """World X that projects to ``screen_fraction`` (0 = left) at ``depth``."""
        half = math.tan(math.radians(self.fov) / 2.0) * depth * self.width / self.height
        return cam_x + (screen_fraction - 0.5) * 2.0 * half

    def _draw_flame(self, cam_x, cam_y):
        depth = PLAYER_Z - CAMERA_Z
        flicker = 0.85 + 0.15 * math.sin(self.time * 61.0)
        for index, sprite in enumerate(self.flame_sprites):
            nozzle = -1.0 if index % 2 == 0 else 1.0
            wx = self.player.x + nozzle * 19.0
            wy = self.player.y - 59.0 - (index // 2) * 28.0 * flicker
            sx, sy = self._project(wx, wy, cam_x, cam_y, depth)
            size = int(58 * flicker) if index < 2 else int(42 * flicker)
            sprite.enabled = True
            sprite.alpha = 210 - index * 45
            sprite.x = int(sx) - size // 2
            sprite.y = int(sy) - size // 2

    def _project(self, wx, wy, cam_x, cam_y, depth):
        scale = self.focal / depth
        return (
            self.width / 2.0 + (wx - cam_x) * scale,
            self.height / 2.0 - (wy - cam_y) * scale,
        )

    def _update_sprites(self, cam_x, cam_y):
        if getattr(self, "_flame_active", False) and not self.state.crashed:
            self._draw_flame(cam_x, cam_y)
        # Sun: locked to the camera with a touch of parallax so it drifts.
        size = self.art.sun_texture.width
        sun_x = self.width * 0.80 - self.cam_x * 0.008
        sun_y = self.height * 0.20 + (self.player.y - self.cam_y) * 0.10
        self.sun_sprite.x = int(sun_x) - size // 2
        self.sun_sprite.y = int(sun_y) - size // 2

        # Particles: project the dust motes and feed the recycled pool.
        depth = PLAYER_Z - CAMERA_Z
        count = 0
        for particle in reversed(self.dust):
            if count >= len(self.spark_pool):
                break
            sx, sy = self._project(particle.x, particle.y, cam_x, cam_y, depth)
            sprite = self.spark_pool[count]
            life = max(0.0, particle.life / particle.max_life)
            grow = 0.7 + 0.7 * (1.0 - life)
            want = particle.size * grow
            bucket = 0 if want < 10 else 1 if want < 15 else 2 if want < 23 else 3
            if bucket != self.spark_bucket[count]:
                sprite.set_texture(self.art.puff_sizes[bucket])
                self.spark_bucket[count] = bucket
            sprite.alpha = int(40 + 200 * life)
            sprite.enabled = True
            half = self.art.puff_texture_size[bucket] // 2
            sprite.x = int(sx) - half
            sprite.y = int(sy) - half
            count += 1
        for index in range(count, len(self.spark_pool)):
            self.spark_pool[index].enabled = False

    # -- one frame ----------------------------------------------------------

    def render(self):
        self.build_scene()
        self.scene.render()

    def frame_rgba(self):
        return self.scene.get_framebuffer_rgba8888()


# ---------------------------------------------------------------------------
# Audio: tiny procedurally synthesised effects
# ---------------------------------------------------------------------------

SAMPLE_RATE = 22050


def _synth(samples, volume=1.0):
    """Pack float samples in [-1, 1] into a 16-bit signed little-endian buffer."""
    import array

    buffer = array.array("h")
    for value in samples:
        clipped = max(-1.0, min(1.0, value * volume))
        buffer.append(int(clipped * 32767.0))
    if sys.byteorder == "big":
        buffer.byteswap()
    return buffer.tobytes()


class SoundBank:
    """Short effects generated at start-up; no audio files required."""

    def __init__(self, enabled=True, rng_seed=99):
        self.enabled = False
        self.sounds: dict[str, object] = {}
        self.thrust_channel = None
        if not enabled:
            return
        try:
            pygame.mixer.pre_init(SAMPLE_RATE, -16, 1, 512)
            pygame.mixer.init(SAMPLE_RATE, -16, 1, 512)
            pygame.mixer.set_num_channels(8)
        except pygame.error:
            return
        rng = random.Random(rng_seed)
        import array

        def make(duration, generator):
            count = int(SAMPLE_RATE * duration)
            data = array.array("f", (0.0 for _ in range(count)))
            generator(data, rng)
            return pygame.mixer.Sound(buffer=_synth(data))

        def land(data, rng):
            for i in range(len(data)):
                t = i / SAMPLE_RATE
                data[i] = math.sin(math.tau * 92.0 * t) * math.exp(-t * 16.0) * 0.7

        def pickup(data, rng):
            for i in range(len(data)):
                t = i / SAMPLE_RATE
                note = 660.0 if t < 0.09 else 990.0
                data[i] = math.sin(math.tau * note * t) * math.exp(-t * 9.0) * 0.55

        def crash(data, rng):
            for i in range(len(data)):
                t = i / SAMPLE_RATE
                noise = rng.uniform(-1.0, 1.0)
                tone = math.sin(math.tau * (140.0 - t * 300.0) * t)
                data[i] = (noise * 0.55 + tone * 0.5) * math.exp(-t * 3.6)

        def thrust(data, rng):
            low = 0.0
            for i in range(len(data)):
                t = i / SAMPLE_RATE
                noise = rng.uniform(-1.0, 1.0)
                low = low * 0.92 + noise * 0.08
                data[i] = (low * 2.2) * (0.6 + 0.4 * math.sin(math.tau * 30.0 * t))

        def respawn(data, rng):
            for i in range(len(data)):
                t = i / SAMPLE_RATE
                freq = 330.0 + t * 700.0
                data[i] = math.sin(math.tau * freq * t) * math.exp(-t * 5.0) * 0.45

        try:
            self.sounds["land"] = make(0.32, land)
            self.sounds["pickup"] = make(0.26, pickup)
            self.sounds["crash"] = make(0.85, crash)
            self.sounds["thrust"] = make(0.4, thrust)
            self.sounds["respawn"] = make(0.35, respawn)
        except (pygame.error, MemoryError):  # pragma: no cover
            return
        self.enabled = True

    def play(self, name):
        if not self.enabled:
            return
        sound = self.sounds.get(name)
        if sound is not None:
            sound.play()

    def set_thrust(self, active):
        if not self.enabled:
            return
        sound = self.sounds["thrust"]
        if active:
            if self.thrust_channel is None or not self.thrust_channel.get_busy():
                self.thrust_channel = sound.play(loops=-1)
            if self.thrust_channel is not None:
                self.thrust_channel.set_volume(0.35)
        elif self.thrust_channel is not None:
            self.thrust_channel.fadeout(90)
            self.thrust_channel = None


# ---------------------------------------------------------------------------
# Front-end: window, input, presentation
# ---------------------------------------------------------------------------


@dataclass
class DisplaySettings:
    render_scale: float = 0.5
    smooth: bool = True
    fullscreen: bool = False
    debug: bool = False


class App:
    """Window, input, HUD and presentation.  Owns a :class:`MarsGame`."""

    def __init__(self, args):
        self.args = args
        self.headless = args.headless
        if self.headless:
            os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
            os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
        pygame.init()
        pygame.display.set_caption("PyMars")
        self.window = None
        self.settings = DisplaySettings(
            render_scale=args.render_scale, smooth=not args.sharp
        )
        if not self.headless:
            flags = pygame.RESIZABLE
            try:
                self.window = pygame.display.set_mode(args.window, flags, vsync=1)
            except (pygame.error, TypeError):
                self.window = pygame.display.set_mode(args.window, flags)
            try:
                pygame.display.set_icon(self._make_icon())
            except pygame.error:  # pragma: no cover
                pass

        if self.headless or args.render_scale <= 0.0:
            width, height = args.window
        else:
            width, height = self._render_size()
        self.game = MarsGame(width, height, seed=args.seed)
        self.game.on_sound = self._play_sound
        self.sounds = SoundBank(enabled=not args.no_audio)
        self.timings = {"update": 0.0, "render": 0.0, "present": 0.0, "frame": 0.0}
        self.clock = pygame.time.Clock()
        self.running = True
        self._font_cache: dict[int, object] = {}
        self._scaled: pygame.Surface | None = None

    # -- setup helpers ------------------------------------------------------

    def _make_icon(self):
        surface = pygame.Surface((64, 64), pygame.SRCALPHA)
        pygame.draw.circle(surface, (196, 96, 56), (32, 32), 30)
        pygame.draw.circle(surface, (232, 148, 92), (24, 22), 19)
        pygame.draw.circle(surface, (20, 26, 36), (32, 30), 14)
        pygame.draw.circle(surface, (86, 190, 224), (27, 29), 3)
        pygame.draw.circle(surface, (86, 190, 224), (37, 29), 3)
        return surface

    def font(self, size):
        size = max(10, int(size))
        font = self._font_cache.get(size)
        if font is None:
            font = pygame.font.Font(None, size)
            self._font_cache[size] = font
        return font

    # Internal resolution budget.  A software rasteriser's cost scales with
    # pixel count, so the demo renders a modest number of pixels and lets
    # pygame scale up.  480x270 with 2x upscaling is the sweet spot; the
    # window can be any size and the world keeps a consistent scale because
    # the camera FOV derives from the render width.
    RENDER_MAX_PIXELS = 480 * 270

    def _render_size(self):
        win_w, win_h = self.window.get_size()
        aspect = win_h / max(1, win_w)
        scale = max(0.25, min(1.0, self.settings.render_scale))
        width = max(320, int(win_w * scale) // 2 * 2)
        height = max(180, int(width * aspect) // 2 * 2)
        max_pixels = self.RENDER_MAX_PIXELS
        if width * height > max_pixels:
            factor = math.sqrt(max_pixels / (width * height))
            width = max(320, int(width * factor) // 2 * 2)
            height = max(180, int(width * aspect) // 2 * 2)
        return width, height

    def _play_sound(self, name):
        if not self.game.state.muted:
            self.sounds.play(name)

    # -- main loop ----------------------------------------------------------

    def run(self):
        if self.headless:
            return self.run_headless()
        while self.running:
            frame_start = time.perf_counter()
            thrust, tilt, restart = self.handle_events()
            if not self.running:
                break
            if restart:
                self.game.reset()
            dt = self.clock.tick(self.args.fps) / 1000.0
            self.step(dt, thrust, tilt)
            present_start = time.perf_counter()
            self.present()
            self.timings["present"] = time.perf_counter() - present_start
            self.timings["frame"] = time.perf_counter() - frame_start
            self.sounds.set_thrust(
                self.game.player.thrusting and not self.game.state.muted
            )
        pygame.quit()

    def step(self, dt, thrust, tilt):
        """Advance the simulation one frame and render it."""
        start = time.perf_counter()
        self.game.update(dt, thrust, tilt)
        self.timings["update"] = time.perf_counter() - start
        start = time.perf_counter()
        self.game.render()
        self.timings["render"] = time.perf_counter() - start

    def handle_events(self):
        thrust = False
        tilt = 0.0
        restart = False
        state = self.game.state
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
            elif event.type == pygame.VIDEORESIZE:
                self._on_resize(event.size)
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    self.running = False
                elif event.key == pygame.K_F11 or (
                    event.key == pygame.K_RETURN and (event.mod & pygame.KMOD_ALT)
                ):
                    self._toggle_fullscreen()
                elif event.key == pygame.K_p:
                    state.paused = not state.paused
                elif event.key == pygame.K_m:
                    state.muted = not state.muted
                elif event.key == pygame.K_r:
                    restart = True
                elif event.key == pygame.K_F1:
                    self.settings.debug = not self.settings.debug
                elif event.key == pygame.K_F2:
                    self.settings.smooth = not self.settings.smooth
        keys = pygame.key.get_pressed()
        if keys[pygame.K_SPACE] or keys[pygame.K_w] or keys[pygame.K_UP]:
            thrust = True
        if keys[pygame.K_a] or keys[pygame.K_LEFT]:
            tilt -= 1.0
        if keys[pygame.K_d] or keys[pygame.K_RIGHT]:
            tilt += 1.0
        if pygame.mouse.get_pressed()[0]:
            thrust = True
        if thrust or tilt:
            state.started = True
        return thrust, tilt, restart

    def _on_resize(self, size):
        self.window = pygame.display.set_mode(size, pygame.RESIZABLE)
        self._scaled = None
        width, height = self._render_size()
        self.game.resize(width, height)

    def _toggle_fullscreen(self):
        self.settings.fullscreen = not self.settings.fullscreen
        if self.settings.fullscreen:
            self.window = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        else:
            self.window = pygame.display.set_mode((960, 540), pygame.RESIZABLE)
        self._scaled = None
        width, height = self._render_size()
        self.game.resize(width, height)

    # -- presentation -------------------------------------------------------

    def present(self):
        """Blit the PyJet framebuffer to the window and draw the HUD.

        The framebuffer arrives as RGBA8888, which is a native pygame pixel
        format, so no per-pixel conversion happens: ``frombuffer`` only wraps
        the bytes.  Scaling goes through a cached destination surface because
        the dest variant of ``smoothscale`` is measurably faster and allocates
        nothing per frame.
        """
        game = self.game
        rgba = game.frame_rgba()
        frame = pygame.image.frombuffer(rgba, (game.width, game.height), "RGBA")
        win_w, win_h = self.window.get_size()
        if (game.width, game.height) == (win_w, win_h):
            self.window.blit(frame, (0, 0))
        else:
            # Convert the framebuffer to an opaque display-format surface and
            # scale into a cached one in the same format.  Keeping alpha on the
            # source makes the final blit blend per pixel, which costs ~8 ms a
            # frame at 960x540; converting first brings the whole present down
            # to a bit over 1 ms.  ``convert()`` also keeps the channel order
            # correct, which a raw ``frombuffer`` destination surface does not.
            opaque = frame.convert()
            if self._scaled is None or self._scaled.get_size() != (win_w, win_h):
                self._scaled = pygame.Surface((win_w, win_h)).convert()
            if self.settings.smooth:
                pygame.transform.smoothscale(
                    opaque, (win_w, win_h), self._scaled)
            else:
                pygame.transform.scale(opaque, (win_w, win_h), self._scaled)
            self.window.blit(self._scaled, (0, 0))
        self.draw_hud()
        pygame.display.flip()

    def draw_hud(self):
        window = self.window
        state = self.game.state
        win_w, win_h = window.get_size()
        unit = max(0.6, min(win_w / 960.0, win_h / 540.0))
        pad = int(18 * unit)

        def text(message, color, position, size=22, shadow=True):
            font = self.font(size * unit)
            if shadow:
                shadow_surface = font.render(message, True, (12, 8, 14))
                window.blit(shadow_surface, (position[0] + 2, position[1] + 2))
            surface = font.render(message, True, color)
            window.blit(surface, position)
            return surface

        # Fuel gauge, top-left.
        bar_w = int(200 * unit)
        bar_h = int(16 * unit)
        frame_rect = pygame.Rect(pad, pad, bar_w, bar_h)
        pygame.draw.rect(window, (22, 14, 20),
                         frame_rect.inflate(int(8 * unit), int(8 * unit)),
                         border_radius=int(7 * unit))
        pygame.draw.rect(window, (66, 46, 50), frame_rect,
                         border_radius=int(5 * unit))
        fill = max(0.0, min(1.0, state.fuel / 100.0))
        if fill > 0.0:
            color = (255, 196, 92) if fill > 0.3 else (238, 96, 66)
            pygame.draw.rect(
                window, color,
                pygame.Rect(frame_rect.x, frame_rect.y,
                            max(2, int(frame_rect.w * fill)), frame_rect.h),
                border_radius=int(5 * unit),
            )
        text(f"FUEL {int(state.fuel):3d}%", (255, 242, 224),
             (frame_rect.right + int(12 * unit), pad))

        # Lives.
        for index in range(state.lives):
            x = pad + int(4 * unit) + index * int(26 * unit)
            y = pad + int(34 * unit)
            pygame.draw.circle(window, (255, 126, 92),
                               (x + int(8 * unit), y + int(8 * unit)),
                               int(8 * unit))
            pygame.draw.circle(window, (255, 214, 196),
                               (x + int(5 * unit), y + int(5 * unit)),
                               int(3 * unit))

        # Altitude / score on the right.
        lines = [
            f"ALT {int(state.best_altitude / 10.0):5d} m",
            f"SCORE {state.score:6d}",
            f"HOPS {state.hops:4d}",
        ]
        for index, line in enumerate(lines):
            surface = self.font(22 * unit).render(line, True, (255, 236, 216))
            window.blit(surface, (win_w - surface.get_width() - pad,
                                  pad + index * int(25 * unit)))

        # Chain indicator floats next to the explorer.
        if state.chain > 1 and not state.crashed:
            message = f"x{state.chain} chain"
            surface = self.font(24 * unit).render(message, True, (255, 214, 120))
            window.blit(surface, (win_w // 2 - surface.get_width() // 2,
                                  int(win_h * 0.14)))

        if state.message_timer > 0.0 and state.message:
            ratio = min(1.0, state.message_timer / 0.5)
            font = self.font(28 * unit)
            surface = font.render(state.message, True, (255, 244, 218))
            surface.set_alpha(int(255 * ratio))
            window.blit(surface, (win_w // 2 - surface.get_width() // 2,
                                  int(win_h * 0.2)))

        if not state.started and not state.crashed and not state.paused:
            font = self.font(34 * unit)
            surface = font.render("HOLD SPACE TO FLY", True, (255, 248, 230))
            surface.set_alpha(190 + int(60 * math.sin(self.game.time * 4.0)))
            window.blit(surface, (win_w // 2 - surface.get_width() // 2,
                                  int(win_h * 0.7)))
            hint = "A / D steer  -  P pause  -  F1 stats"
            surface = self.font(20 * unit).render(hint, True, (236, 220, 206))
            window.blit(surface, (win_w // 2 - surface.get_width() // 2,
                                  int(win_h * 0.78)))

        if state.crashed:
            self._shade((70, 10, 6, 80))
            font = self.font(48 * unit)
            surface = font.render("CRASHED", True, (255, 206, 170))
            window.blit(surface, (win_w // 2 - surface.get_width() // 2,
                                  int(win_h * 0.34)))
            surface = self.font(22 * unit).render(state.crash_reason, True,
                                                  (255, 228, 208))
            window.blit(surface, (win_w // 2 - surface.get_width() // 2,
                                  int(win_h * 0.44)))

        if state.paused:
            self._shade((8, 6, 14, 150))
            surface = self.font(56 * unit).render("PAUSED", True, (255, 246, 226))
            window.blit(surface, (win_w // 2 - surface.get_width() // 2,
                                  int(win_h * 0.4)))
            hint = self.font(22 * unit).render(
                "P resume  -  R restart  -  Esc quit", True, (232, 216, 202)
            )
            window.blit(hint, (win_w // 2 - hint.get_width() // 2,
                               int(win_h * 0.5)))

        if self.settings.debug:
            self.draw_debug(unit)

    def _shade(self, color):
        win_w, win_h = self.window.get_size()
        overlay = pygame.Surface((win_w, win_h), pygame.SRCALPHA)
        overlay.fill(color)
        self.window.blit(overlay, (0, 0))

    def draw_debug(self, unit):
        game = self.game
        lines = [
            f"fps        {self.clock.get_fps():6.1f}",
            f"frame      {self.timings['frame'] * 1000:6.2f} ms",
            f" update    {self.timings['update'] * 1000:6.2f} ms",
            f" render    {self.timings['render'] * 1000:6.2f} ms",
            f" present   {self.timings['present'] * 1000:6.2f} ms",
            f"render     {game.width} x {game.height}",
            f"objects    {game.scene.last_frame_drawn_objects}",
            f"triangles  {game.scene.last_frame_rasterized_triangles}",
            f"sprites    {game.scene.sprite_count}",
            f"scale      {'smooth' if self.settings.smooth else 'sharp'}",
            f"seed       {game.seed}",
        ]
        font = self.font(17 * unit)
        width = max(font.size(line)[0] for line in lines) + int(22 * unit)
        height = len(lines) * int(19 * unit) + int(16 * unit)
        panel = pygame.Surface((width, height), pygame.SRCALPHA)
        panel.fill((10, 8, 16, 175))
        x = int(16 * unit)
        y = self.window.get_height() - height - int(16 * unit)
        self.window.blit(panel, (x, y))
        for index, line in enumerate(lines):
            surface = font.render(line, True, (226, 236, 255))
            self.window.blit(surface, (x + int(11 * unit),
                                       y + int(8 * unit) + index * int(19 * unit)))

    # -- headless mode ------------------------------------------------------

    def run_headless(self):
        """Render a scripted run without a window; used by the smoke test."""
        game = self.game
        game.state.started = True
        state = {"i": 0}
        screenshot_frame = self.args.screenshot_frame
        for index in range(self.args.frames):
            pads = sorted(game.level.platforms, key=lambda p: p.x)
            thrust, tilt, state = self._autopilot_step(game, state, pads)
            game.update(1.0 / 60.0, thrust, tilt)
            game.render()
            if screenshot_frame is not None and index == screenshot_frame:
                self.save_png(self.args.screenshot)
                screenshot_frame = None
        if self.args.screenshot and screenshot_frame is not None:
            self.save_png(self.args.screenshot)
        if self.args.stats:
            print(
                "frames={} score={} hops={} altitude={} crashed={} fuel={:.0f} lives={}".format(
                    self.args.frames, game.state.score, game.state.hops,
                    int(game.state.best_altitude), game.state.crashed,
                    game.state.fuel, game.state.lives,
                )
            )

    @staticmethod
    def _autopilot_step(game, state, pads):
        """One frame of the demo pilot.

        It always aims at the nearest pad whose centre is ahead of the
        explorer, which keeps the attract mode hopping from one deck to the
        next instead of drifting off the route.
        """
        player = game.player
        ahead = [p for p in pads if p.x > player.x + 24.0]
        if not ahead:
            return (player.vy < 40.0), 0.5, state
        pad = min(ahead, key=lambda p: p.x)

        dx = pad.x - player.x
        feet = player.y - PLAYER_RADIUS
        dy = pad.y - feet

        if player.ground is not None:
            # Stand up, then burn towards the next deck.
            return True, max(-1.0, min(1.0, dx / 140.0)), state

        vx_want = max(-210.0, min(210.0, dx * 2.4))
        tilt = max(-1.0, min(1.0, (vx_want - player.vx) / 170.0))

        over = abs(dx) < pad.width * 0.40
        if over and feet > pad.y + 6.0:
            # Above the deck and lined up: stop burning and fall onto it.
            return (player.vy < -180.0), tilt * 0.35, state
        if dy > 14.0:
            # Below the deck: climb, easing off as the deck gets close.
            target_vy = 120.0 if dy > 90.0 else 45.0
            return (player.vy < target_vy), tilt, state
        if player.vy > 12.0:
            return True, tilt, state
        return False, tilt, state

    def save_png(self, path):
        if not path:
            return
        game = self.game
        frame = pygame.image.frombuffer(
            game.frame_rgba(), (game.width, game.height), "RGBA"
        )
        path_obj = Path(path)
        path_obj.parent.mkdir(parents=True, exist_ok=True)
        pygame.image.save(frame, str(path_obj))
        print(f"wrote {path_obj}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="PyMars - a tiny 'Mars: Mars' style demo for PyJet + pygame.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--window", nargs=2, type=int, default=(960, 540),
                        metavar=("W", "H"), help="initial window size")
    parser.add_argument("--render-scale", type=float, default=0.5,
                        help="internal render resolution relative to the window")
    parser.add_argument("--sharp", action="store_true",
                        help="start with nearest-neighbour scaling")
    parser.add_argument("--fps", type=int, default=120, help="frame-rate cap")
    parser.add_argument("--seed", type=int, default=None,
                        help="level seed (defaults to a random seed)")
    parser.add_argument("--no-audio", action="store_true", help="disable sound")
    parser.add_argument("--headless", action="store_true",
                        help="render without a window (for tests and screenshots)")
    parser.add_argument("--frames", type=int, default=240,
                        help="headless: number of frames to render")
    parser.add_argument("--screenshot", default=None,
                        help="headless: write a PNG of the last frame here")
    parser.add_argument("--screenshot-frame", type=int, default=None,
                        help="headless: frame index to capture")
    parser.add_argument("--stats", action="store_true",
                        help="headless: print run statistics")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    app = App(args)
    try:
        app.run()
    finally:
        pygame.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
