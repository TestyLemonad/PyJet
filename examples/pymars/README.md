# PyMars

**English** | [Русский](README_RU.md)

A small, playable game built on PyJet: a clone of [Mars: Mars][mars] where a
jetpack explorer hops between floating platforms over the Martian dust.

![Screenshot](screenshot.png)

It exists to show what the Python bindings can do for something bigger than a
triangle: procedural textures, textured meshes, a rebuilt scene every frame,
screen-space sprites with additive blending, a HUD, synthesised audio and a
portable window layer.

## What it demonstrates

| Feature | Where |
| --- | --- |
| Procedural RGB565 textures | [`textures.py`](textures.py) |
| Textured meshes and materials (`Material.diffuse_map`) | `Art`, `_build_pad`, `_build_player` |
| Scene rebuild loop (`Scene.clear_meshes`) | `MarsGame.build_scene` |
| Screen-space sprites, additive blending | `MarsGame._update_sprites` |
| Framebuffer hand-off to a window | `App.present` |
| Depth-sorted, camera-locked backdrop | `MarsGame._build_backdrop` |

Every texture is generated at start-up from the standard library: no image
files are loaded and there are no asset downloads.

## Install

```bash
python -m pip install pyjet3d pygame
```

`pyjet3d` is the renderer; `pygame` (SDL 2) provides the window, input, audio
and the fast scaling blit.  Both ship wheels for Windows, macOS and Linux, so
the demo is cross-platform with no build step.

If you are working from a checkout rather than PyPI, build the extension from
the repository root first:

```bash
python -m pip install -e . --no-build-isolation
```

## Run

```bash
python examples/pymars/pymars.py
```

### Controls

| Key | Action |
| --- | --- |
| `Space` / `W` / `Up` / left mouse | Fire the jetpack (hold) |
| `A` / `D` or `Left` / `Right` | Tilt and steer |
| `R` | Restart the run |
| `P` | Pause |
| `M` | Mute |
| `F1` | Toggle the debug overlay (fps, frame timings, triangle counts) |
| `F2` | Toggle smooth / sharp upscaling |
| `F11` or `Alt+Enter` | Fullscreen |
| `Esc` | Quit |

### Command line

```bash
python examples/pymars/pymars.py --help
```

| Option | Meaning |
| --- | --- |
| `--window W H` | Initial window size (default `960 540`). |
| `--render-scale F` | Internal resolution relative to the window (default `0.5`). Lower is faster and blockier. |
| `--sharp` | Start with nearest-neighbour scaling instead of smooth. |
| `--fps N` | Frame-rate cap (default `120`). |
| `--seed N` | Level seed; the same seed generates the same pad chain. |
| `--no-audio` | Disable sound. |
| `--headless` | Render a scripted run with no window (CI, screenshots). |
| `--frames N` | Headless: how many frames to render. |
| `--screenshot PATH` | Headless: write a PNG of a frame. |
| `--screenshot-frame N` | Headless: which frame to capture. |
| `--stats` | Headless: print a one-line run summary. |

### Headless screenshots

```bash
SDL_VIDEODRIVER=dummy python examples/pymars/pymars.py \
    --headless --frames 900 --screenshot shot.png --screenshot-frame 700 --stats
```

`--headless` drives the same autopilot the demo uses for its attract mode, so
the output looks like actual play instead of a static still.

## How it works

**Rendering.**  PyJet is a CPU rasteriser that fills an RGB565 framebuffer.
The game renders at half the window resolution (clamped to 640x360 pixels) and
lets pygame scale the result up, which keeps the cost predictable while the
window can be any size.  The framebuffer is handed to pygame as RGBA8888,
which is a native pixel format — `pygame.image.frombuffer` only wraps the bytes.

**Art.**  All surfaces come from `textures.py`: layered value noise for
regolith and rock, boilerplate seams and rivets for hull plating, solar cells,
warning chevrons, and a sky gradient with a painted horizon.  The sky is one
camera-locked quad; everything else lives on or near a single play plane, so
depth sorting stays trivial and the whole scene is a couple of dozen
triangles.

**Level.**  Pads form a chain running to the right with gentle rises.  Each new
pad is generated from the previous one with a bounded sideways step, and pads
behind the camera are pruned, so a run can go on indefinitely.

**Physics.**  A fixed-step integrator with gravity, thrust, drag, and a
forgiving landing test: touching the pad's deck plane while roughly above it
counts, and a near miss below the deck is turned into an edge grab. That
keeps the game about aiming rather than about pixel-perfect timing.

## Performance

Measured on the development machine, averaging 200 frames with the autopilot
playing.  The internal resolution is capped at 480x270 regardless of window
size, so window size mostly affects the scaling blit:

| Window | Internal | Render | Present | Total | FPS |
| --- | --- | --- | --- | --- | --- |
| 640x360 | 320x180 | 2.3 ms | 0.7 ms | 3.0 ms | ~330 |
| 960x540 | 480x270 | 4.1 ms | 1.6 ms | 6.2 ms | ~160 |
| 1280x720 | 480x270 | 5.4 ms | 2.0 ms | 7.4 ms | ~135 |
| 1920x1080 | 480x270 | 4.6 ms | 4.8 ms | 9.4 ms | ~107 |

Lower `--render-scale` or a smaller window buys more headroom; the scene itself
is only a few dozen triangles, so almost all of the cost is per-pixel
rasterisation and the upscaling blit.

One presenter detail worth knowing if you copy `present()`: the framebuffer
surface carries an alpha channel, and blitting it straight to the window makes
pygame alpha-blend every pixel -- about 8 ms a frame at 960x540 instead of
1.6 ms.  Calling `convert()` on it first gives an opaque display-format surface
that blits at full speed.

Press `F1` in-game to see live numbers on your own machine.

## License

Same as PyJet.  See the repository [LICENSE](../../LICENSE).

[mars]: https://marsmars.com/
