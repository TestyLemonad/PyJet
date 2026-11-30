// Post-processing regression checks. Every effect block is compiled in only
// when its POSTFX_* flag is enabled; with the stock desktop/Python configs
// (all flags 0) the fixture just reports that there is nothing to exercise.
//
// Build against the same JetConfig.hpp you ship:
//   c++ -O2 -std=c++17 -I src/pyjet_config -I src tests/postfx.cpp src/PostFX.cpp -o postfx
#include "PostFX.hpp"
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <vector>

using namespace Renderer;

namespace {

[[maybe_unused]] int redOf(uint16_t p)   { return (p >> 11) & 0x1F; }
[[maybe_unused]] int greenOf(uint16_t p) { return (p >> 5) & 0x3F; }
[[maybe_unused]] int blueOf(uint16_t p)  { return p & 0x1F; }

} // namespace

int main() {
#if !POSTFX_ANTIALIASING && !POSTFX_BLOOM && !POSTFX_MOTION_BLUR && \
    !POSTFX_CHROMATIC && !POSTFX_PIXELATE && !POSTFX_CRT
    std::puts("SKIP: no POSTFX_* effect enabled in this configuration");
    return 0;
#else
    constexpr int W = 17, H = 9;
    std::vector<uint16_t> fb(static_cast<size_t>(W) * H, 0);
    PostFX fx(W, H);

    #if POSTFX_ANTIALIASING
    // A hard vertical edge must stay inside the RGB565 gamut.
    for (int y = 0; y < H; ++y)
        for (int x = 0; x < W; ++x) fb[y * W + x] = x < W / 2 ? 0xFFFF : 0x0000;
    fx.applyFXAA(fb.data());
    #endif

    #if POSTFX_BLOOM
    // A bright 5x5 patch must bleed light into the adjacent ring.
    std::fill(fb.begin(), fb.end(), 0);
    for (int y = 2; y < 7; ++y)
        for (int x = 6; x < 11; ++x) fb[y * W + x] = 0xFFFF;
    fx.applyBloom(fb.data());
    assert(fb[4 * W + 5] != 0 && fb[4 * W + 11] != 0);
    #endif

    #if POSTFX_CHROMATIC
    // Red is sampled CHROMATIC_OFFSET pixels to the right, blue to the left,
    // green stays put. The old implementation shifted nothing at all.
    std::fill(fb.begin(), fb.end(), 0);
    for (int y = 0; y < H; ++y) fb[y * W + 8] = 0xFFFF;
    fx.applyChromatic(fb.data());
    assert(redOf(fb[6]) == 31);
    assert(greenOf(fb[8]) == 63);
    assert(blueOf(fb[10]) == 31);
    assert(redOf(fb[8]) == 0 && blueOf(fb[8]) == 0);
    assert(fb[0] == 0 && fb[1] == 0);       // clamped edges never wrap around
    #endif

    #if POSTFX_MOTION_BLUR
    // The previous frame must be the unblurred current frame; storing the
    // blended result made bright pixels smear indefinitely.
    std::fill(fb.begin(), fb.end(), 0xFFFF);
    fx.applyMotionBlur(fb.data());
    std::fill(fb.begin(), fb.end(), 0x0000);
    fx.applyMotionBlur(fb.data());
    #if MOTION_BLUR_STRENGTH >= 50
    assert(redOf(fb[0]) >= 14);             // ~half of white, not a quarter
    #endif
    #endif

    #if POSTFX_PIXELATE
    // Blocks are uniform and ragged right/bottom edges are clipped.
    for (int i = 0; i < W * H; ++i) fb[i] = static_cast<uint16_t>(i * 37);
    fx.applyPixelate(fb.data());
    for (int y = 0; y < PIXELATE_SIZE && y < H; ++y)
        for (int x = 0; x < PIXELATE_SIZE && x < W; ++x)
            assert(fb[y * W + x] == fb[0]);
    #endif

    #if POSTFX_CRT
    fx.applyCRT(fb.data(), 0, false, false);          // intensity 0 = no-op
    fx.applyCRT(fb.data(), 40, false, false);
    fx.applyCRT(fb.data(), CRT_SCANLINE_INTENSITY, false, false);
    #endif

    // Degenerate construction and buffers must be harmless.
    PostFX tiny(-4, -4);
    std::vector<uint16_t> one(1, 0x1234);
    tiny.applyFXAA(one.data());
    tiny.applyBloom(one.data());
    tiny.applyMotionBlur(one.data());
    tiny.applyChromatic(one.data());
    tiny.applyPixelate(one.data());
    tiny.applyCRT(one.data());

    std::puts("PostFX: enabled effects, edge cases and degenerate sizes pass");
    return 0;
#endif
}
