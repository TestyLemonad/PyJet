"""Tests for the Python sprite/texture API and the bundled pymars demo.

The sprite tests cover the parts of the binding that were added for the demo:
returning sprite handles without handing ownership to Python, per-sprite
materials, texture and framebuffer images, mutation helpers, and the
``Scene.clear_meshes`` rebuild loop the game uses every frame.

The demo tests drive ``examples/pymars/pymars.py`` headlessly: they check the
simulation (takeoff, landing, fuel, scoring, respawn) and that a frame actually
contains rendered pixels.  pygame is only needed for the windowed front-end, so
the demo tests are skipped when it is missing.
"""

import importlib
import importlib.util
import os
import pathlib
import struct
import sys

import pytest

import pyjet3d

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEMO_DIR = REPO_ROOT / "examples" / "pymars"


def make_scene(width=160, height=120):
    scene = pyjet3d.Scene(width, height)
    camera = pyjet3d.Camera()
    camera.setPosition(0, 0, -500)
    camera.setFOV(70)
    scene.setCamera(camera)
    scene.setThreadCount(0)
    scene.setDirectionalLight(pyjet3d.DirectionalLight(0, 0, 255, 255, 255, 255))
    scene.setAmbientLight(pyjet3d.AmbientLight(120, 120, 120))
    return scene, camera


def packed_pixels(scene):
    framebuffer = scene.get_framebuffer()
    return struct.unpack("<{}H".format(scene.width * scene.height), framebuffer)


def count_color(scene, color):
    return sum(1 for value in packed_pixels(scene) if value == color)


# ---------------------------------------------------------------------------
# Sprites
# ---------------------------------------------------------------------------


def test_scene_sprite_round_trip_and_removal():
    scene, _ = make_scene()
    scene.setBackcolor(pyjet3d.rgb565(0, 0, 80))
    sprite = scene.add_sprite(pyjet3d.rgb565(255, 0, 0), 10, 10, z_order=10)
    sprite.x, sprite.y = 20, 20

    scene.render()
    assert count_color(scene, 0xF800) > 60
    assert scene.get_pixel(22, 22) == 0xF800

    assert scene.remove_sprite(sprite) is True
    scene.render()
    assert count_color(scene, 0xF800) == 0


def test_sprite_colour_and_size_setters():
    scene, _ = make_scene()
    sprite = scene.add_sprite(0, 10, 10)
    assert sprite.width == 10 and sprite.height == 10

    sprite.width = 24
    sprite.height = 12
    sprite.resolve()
    assert (sprite.width, sprite.height) == (24, 12)

    with pytest.raises(ValueError):
        sprite.width = 0
    with pytest.raises(ValueError):
        sprite.height = -3


def test_sprite_rejects_oversized_alpha():
    scene, _ = make_scene()
    sprite = scene.add_sprite(0xFFFF, 4, 4)
    with pytest.raises(ValueError):
        sprite.alpha = 300


def test_textured_sprite_uses_texture_size():
    scene, _ = make_scene()
    texture = pyjet3d.Texture(8, 6)
    texture.set_pixels([0xF800] * 48)
    sprite = scene.add_texture_sprite(texture, 10, 10)
    assert (sprite.width, sprite.height) == (8, 6)

    with pytest.raises(ValueError):
        sprite.width = 32


def test_sprite_handles_survive_mesh_teardown():
    """The add_sprite lambdas must not transfer ownership to Python."""
    scene, _ = make_scene()
    sprites = [scene.add_sprite(0x001F, 6, 6, z_order=index) for index in range(16)]
    for index, sprite in enumerate(sprites):
        sprite.x = index * 8
        sprite.y = 4
    scene.render()
    assert count_color(scene, 0x001F) > 0
    scene.clear_meshes()
    scene.render()
    assert count_color(scene, 0x001F) > 0


# ---------------------------------------------------------------------------
# Textures
# ---------------------------------------------------------------------------


def test_texture_accepts_rgb_and_rgba_buffers():
    # Plain bytes keep this test dependency-free: the packaging build tests the
    # wheel in a bare environment where numpy is not installed, and the binding
    # accepts any buffer exposing RGB, RGBA or RGB565 data.
    scene, _ = make_scene()
    texture = pyjet3d.Texture(4, 4)
    texture.load(bytes([255, 0, 0]) * 16)
    assert texture.get_pixel(1, 1) == 0xF800

    texture.load(bytes([0, 255, 0, 255]) * 16)
    assert texture.get_pixel(2, 2) == 0x07E0

    sprite = scene.add_texture_sprite(texture, 40, 40)
    sprite.x = 10
    sprite.y = 10
    scene.render()
    assert count_color(scene, 0x07E0) > 0


def test_texture_rejects_wrong_size():
    texture = pyjet3d.Texture(8, 8)
    with pytest.raises((ValueError, TypeError)):
        # Right shape for a 4x4 texture, but this one is 8x8.
        texture.load(bytes([0, 0, 0]) * 16)
    with pytest.raises((ValueError, TypeError)):
        # Neither 3 nor 4 bytes per pixel.
        texture.load(bytes([0, 0]) * 64)


def test_texture_accepts_numpy_when_available():
    np = pytest.importorskip("numpy")
    texture = pyjet3d.Texture(4, 4)
    rgb = np.zeros((4, 4, 3), dtype=np.uint8)
    rgb[:, :, 0] = 255
    texture.load(rgb)
    assert texture.get_pixel(1, 1) == 0xF800

    rgba = np.zeros((4, 4, 4), dtype=np.uint8)
    rgba[:, :, 1] = 255
    rgba[:, :, 3] = 255
    texture.load(rgba)
    assert texture.get_pixel(2, 2) == 0x07E0


# ---------------------------------------------------------------------------
# Scene rebuild loop
# ---------------------------------------------------------------------------


def test_clear_meshes_resets_statistics_and_keeps_sprites():
    scene, _ = make_scene()
    material = pyjet3d.Material(0x07E0)
    material.shadingMode = pyjet3d.ShadingMode.FLAT
    triangles = [(0, 120, 0), (120, -120, 0), (-120, -120, 0)]
    for _ in range(3):
        scene.addMesh(triangles, material)
    sprite = scene.add_sprite(0xF800, 8, 8)
    sprite.x, sprite.y = 4, 4
    scene.render()

    assert scene.get_statistics()[1] > 0
    scene.clear_meshes()
    assert scene.get_statistics() == (0, 0, 0)
    assert scene.sprite_count == 1
    scene.render()
    assert count_color(scene, 0xF800) > 0


# ---------------------------------------------------------------------------
# pymars demo
# ---------------------------------------------------------------------------


def load_demo():
    """Import the demo module without installing it."""
    if not (DEMO_DIR / "pymars.py").exists():
        pytest.skip("pymars demo is not present")
    if str(DEMO_DIR) not in sys.path:
        sys.path.insert(0, str(DEMO_DIR))
    spec = importlib.util.spec_from_file_location("pymars_demo", DEMO_DIR / "pymars.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["pymars_demo"] = module
    try:
        spec.loader.exec_module(module)
    except SystemExit:  # pragma: no cover - pygame missing
        pytest.skip("pygame is not installed")
    return module


def test_demo_textures_are_generated():
    if not (DEMO_DIR / "textures.py").exists():
        pytest.skip("pymars demo is not present")
    if str(DEMO_DIR) not in sys.path:
        sys.path.insert(0, str(DEMO_DIR))
    importlib.invalidate_caches()
    import textures

    texture = textures.sand(32)
    assert (texture.width, texture.height) == (32, 32)
    colors = {texture.get_pixel(x, y) for y in range(32) for x in range(16)}
    assert len(colors) > 20


def test_demo_level_is_a_side_scroller():
    demo = load_demo()
    level = demo.Level(seed=7)
    pads = sorted(level.platforms, key=lambda pad: pad.x)
    assert len(pads) >= 5
    for left, right in zip(pads, pads[1:]):
        assert right.x > left.x
        assert 200.0 < right.x - left.x < 700.0
        # The chain stays in a narrow vertical band: hopping sideways, not
        # climbing a tower.
        assert abs(right.y - left.y) < 260.0


def test_demo_takeoff_landing_and_fuel():
    demo = load_demo()
    game = demo.MarsGame(width=320, height=180, seed=3)
    game.state.started = True
    pad = game.player.ground
    assert pad is not None

    start_y = game.player.y
    for _ in range(20):
        game.update(1 / 60.0, True, 0.0)
    assert game.player.ground is None
    assert game.player.y > start_y + 10.0

    game.state.fuel = 40.0
    game.player.x = pad.x
    game.player.y = pad.y + demo.PLAYER_RADIUS + 45.0
    game.player.vx = 0.0
    game.player.vy = -30.0
    game.player.ground = None
    game.player.airborne_for = 1.0
    hops_before = game.state.hops
    for _ in range(120):
        game.update(1 / 60.0, False, 0.0)
        if game.player.ground is not None:
            break
    assert game.player.ground is pad
    assert game.state.hops == hops_before + 1
    assert game.state.fuel > 40.0
    assert game.state.score > 0


def test_demo_crash_on_fast_landing():
    demo = load_demo()
    game = demo.MarsGame(width=320, height=180, seed=3)
    game.state.started = True
    pad = game.player.ground
    game.player.ground = None
    game.player.x = pad.x
    game.player.y = pad.y + demo.PLAYER_RADIUS + 12.0
    game.player.vy = -900.0
    game.player.airborne_for = 1.0
    for _ in range(30):
        game.update(1 / 60.0, False, 0.0)
        if game.state.crashed:
            break
    assert game.state.crashed
    assert game.state.lives >= 1


def test_demo_autopilot_hops_and_renders():
    demo = load_demo()
    game = demo.MarsGame(width=320, height=180, seed=21)
    game.state.started = True
    state = {}
    for _ in range(600):
        pads = sorted(game.level.platforms, key=lambda pad: pad.x)
        thrust, tilt, state = demo.App._autopilot_step(game, state, pads)
        game.update(1 / 60.0, thrust, tilt)
    game.render()

    assert game.state.hops >= 1
    assert not game.state.crashed
    rgba = game.frame_rgba()
    assert len(rgba) == game.width * game.height * 4
    distinct = {rgba[index:index + 4] for index in range(0, len(rgba), 4 * 97)}
    assert len(distinct) > 50


def test_present_keeps_framebuffer_colours():
    """The scale-and-blit path must not swap red and blue channels.

    pygame's dest-surface transforms write raw bytes without converting, so an
    incorrectly allocated cache surface silently renders the whole game with
    swapped channels (a red Mars turns blue) while the raw framebuffer still
    looks correct.
    """
    demo = load_demo()
    pygame = pytest.importorskip("pygame")
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    if not pygame.display.get_init():
        pygame.init()

    # A window larger than the internal framebuffer forces the scale-and-blit
    # path; matching sizes blit directly and never allocate the cache.
    app = demo.App(demo.parse_args(["--window", "800", "450", "--no-audio", "--fps", "0"]))
    assert app.game.width != 800
    app.step(1 / 60.0, False, 0.0)
    app.present()

    rgba = app.game.frame_rgba()
    width, height = app.game.width, app.game.height
    sample = (height // 8) * width * 4 + (width // 2) * 4
    expected = tuple(rgba[sample:sample + 3])

    window = app.window
    actual = pygame.image.tostring(window, "RGB")
    centre = (height // 8) + (width // 2)
    got = tuple(actual[centre * 3:centre * 3 + 3])

    # Compare against the swapped interpretation too: resampling can shift a
    # value by a few units, but a red/blue swap moves it by tens.
    direct = sum(abs(want - have) for want, have in zip(expected, got))
    swapped = sum(abs(want - have)
                  for want, have in zip(expected, (got[2], got[1], got[0])))
    assert direct < 24, (
        f"present() altered the colours: framebuffer {expected} vs window {got}"
    )
    assert direct <= swapped, (
        f"present() swapped red and blue: framebuffer {expected} vs window {got}"
    )
    assert app._scaled is not None
    # The cache is an opaque display-format surface: alpha-free so that both
    # blits stay on the fast path.
    assert app._scaled.get_alpha() is None
