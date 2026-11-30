#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cmath>
#include <cstring>
#include <functional>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

#include "Jet.hpp"
#include "PixelOps.hpp"

namespace py = pybind11;
using namespace Renderer;

namespace {

constexpr size_t kMaxMeshVertices =
    static_cast<size_t>(std::numeric_limits<uint16_t>::max()) + 1;

int32_t checked_round(double value, const char* what)
{
    if (!std::isfinite(value) ||
        value < static_cast<double>(std::numeric_limits<int32_t>::min()) ||
        value > static_cast<double>(std::numeric_limits<int32_t>::max())) {
        throw std::invalid_argument(std::string(what) + " is not a finite int32 value");
    }
    return static_cast<int32_t>(std::llround(value));
}

uint8_t checked_component(int value, const char* what)
{
    if (value < 0 || value > 255) {
        throw std::invalid_argument(std::string(what) + " must be in [0, 255]");
    }
    return static_cast<uint8_t>(value);
}

size_t checked_product(size_t a, size_t b, const char* what)
{
    if (a != 0 && b > std::numeric_limits<size_t>::max() / a) {
        throw py::value_error(std::string(what) + " is too large");
    }
    return a * b;
}

// Return the unit face normal in the engine's fixed-point convention.
// This mirrors Object::computeFlatNormals() but does not touch vertices.
Vector3 faceNormal(const Object& object, const Object::Triangle& tri)
{
    const Object::Vertex& a = object.vertices[tri.v1];
    const Object::Vertex& b = object.vertices[tri.v2];
    const Object::Vertex& c = object.vertices[tri.v3];

    // Use double for the cross product so very large coordinates cannot
    // overflow the int64 intermediate used by the native face-normal helper.
    const double ux = (double)b.position.x - a.position.x;
    const double uy = (double)b.position.y - a.position.y;
    const double uz = (double)b.position.z - a.position.z;
    const double vx = (double)c.position.x - a.position.x;
    const double vy = (double)c.position.y - a.position.y;
    const double vz = (double)c.position.z - a.position.z;

    const double nx = uy * vz - uz * vy;
    const double ny = uz * vx - ux * vz;
    const double nz = ux * vy - uy * vx;
    const double mag = std::sqrt(nx * nx + ny * ny + nz * nz);
    if (!(mag > 0.0)) {
        return Vector3(0, 0, 0);
    }

    const double scale = (double)FIXED_POINT_SCALE / mag;
    return Vector3(static_cast<int32_t>(std::llround(nx * scale)),
                   static_cast<int32_t>(std::llround(ny * scale)),
                   static_cast<int32_t>(std::llround(nz * scale)));
}

// A Mesh may use shared vertices (the natural way to author a cube).  Simply
// writing a per-triangle normal into every referenced vertex makes the last
// triangle win, which silently corrupts FLAT/GOURAUD/PHONG lighting.  Split a
// vertex only when its incident triangles have different normals, keeping
// coplanar triangles and flat surfaces indexed and compact.
void rebuildFlatNormals(Object& object, std::vector<Vector3>& basePositions)
{
    if (basePositions.size() != object.vertices.size()) {
        throw std::runtime_error("Mesh vertex cache is inconsistent");
    }

    struct NormalSlot {
        Vector3 normal;
        uint16_t index;
    };

    std::vector<std::vector<NormalSlot>> slots(object.vertices.size());
    std::vector<Object::Vertex> newVertices;
    std::vector<Vector3> newBasePositions;
    newVertices.reserve(object.vertices.size());
    newBasePositions.reserve(object.vertices.size());

    for (Object::Triangle& tri : object.triangles) {
        const Vector3 normal = faceNormal(object, tri);
        const uint16_t source[3] = {tri.v1, tri.v2, tri.v3};
        uint16_t result[3] = {0, 0, 0};

        for (int corner = 0; corner < 3; ++corner) {
            const uint16_t original = source[corner];
            // size_t rather than uint16_t: 65535 is a valid vertex index and
            // must not double as a "not found" sentinel.
            size_t found = slots[original].size();
            for (size_t slotIndex = 0; slotIndex < slots[original].size();
                 ++slotIndex) {
                const NormalSlot& slot = slots[original][slotIndex];
                if (slot.normal.x == normal.x &&
                    slot.normal.y == normal.y &&
                    slot.normal.z == normal.z) {
                    found = slotIndex;
                    break;
                }
            }

            if (found == slots[original].size()) {
                if (newVertices.size() >= kMaxMeshVertices) {
                    throw std::invalid_argument(
                        "Mesh expands to more than 65536 vertices after "
                        "per-face normal splitting");
                }
                const uint16_t newIndex =
                    static_cast<uint16_t>(newVertices.size());
                Object::Vertex vertex = object.vertices[original];
                vertex.normal = normal;
                newVertices.push_back(vertex);
                newBasePositions.push_back(basePositions[original]);
                slots[original].push_back({normal, newIndex});
                result[corner] = newIndex;
            } else {
                result[corner] = slots[original][found].index;
            }
        }

        tri.v1 = result[0];
        tri.v2 = result[1];
        tri.v3 = result[2];
    }

    object.vertices = std::move(newVertices);
    basePositions = std::move(newBasePositions);
    object.invalidatePositions();
}

// Read authored per-vertex UVs (0..1 range, clamped).  The renderer's UV
// domain is [0, FIXED_POINT_SCALE); WRAP addressing tiles outside it.
std::vector<Vector2> readUVs(
    const std::vector<std::array<float, 2>>& uvs,
    size_t expected)
{
    if (uvs.empty()) {
        return {};
    }
    if (uvs.size() != expected) {
        throw std::invalid_argument("uvs must contain one UV per vertex");
    }

    std::vector<Vector2> result;
    result.reserve(uvs.size());
    for (const auto& uv : uvs) {
        const double u = uv[0];
        const double v = uv[1];
        if (!std::isfinite(u) || !std::isfinite(v)) {
            throw std::invalid_argument("vertex UVs must be finite");
        }
        // Scale into the engine's [0, 1024) UV domain.  An exact tile edge
        // (u == 1.0, 2.0, ...) lands on 1024, which masks to 0 and would sample
        // the opposite edge of the image; step back one unit so the edge stays
        // inside the final texel while wrapped coordinates still tile.
        auto toFixed = [](double value) {
            int64_t fixed =
                static_cast<int64_t>(std::llround(value * FIXED_POINT_SCALE));
            if (fixed > 0 && (fixed % FIXED_POINT_SCALE) == 0) --fixed;
            return static_cast<int32_t>(fixed % FIXED_POINT_SCALE);
        };
        result.emplace_back(toFixed(u), toFixed(v));
    }
    return result;
}

std::vector<Vector3> readNormals(
    const std::vector<std::array<float, 3>>& normals,
    size_t expected)
{
    if (normals.empty()) {
        return {};
    }
    if (normals.size() != expected) {
        throw std::invalid_argument(
            "normals must contain one normal per vertex");
    }

    std::vector<Vector3> result;
    result.reserve(normals.size());
    for (const auto& normal : normals) {
        const double x = normal[0];
        const double y = normal[1];
        const double z = normal[2];
        if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) {
            throw std::invalid_argument("vertex normals must be finite");
        }

        const double length = std::sqrt(x * x + y * y + z * z);
        if (!std::isfinite(length)) {
            throw std::invalid_argument("vertex normals are too large");
        }
        if (!(length > 1e-12)) {
            throw std::invalid_argument("vertex normals must be non-zero");
        }

        const double scale = (double)FIXED_POINT_SCALE / length;
        result.emplace_back(
            static_cast<int32_t>(std::llround(x * scale)),
            static_cast<int32_t>(std::llround(y * scale)),
            static_cast<int32_t>(std::llround(z * scale)));
    }
    return result;
}

// Inverse-transpose is the correct normal transform for a non-uniform scale.
// Custom normals are authored in the unscaled local frame, so re-apply it
// whenever setScale() changes the vertices.
void applyScaledCustomNormals(
    Object& object,
    const std::vector<Vector3>& baseNormals,
    float sx, float sy, float sz)
{
    if (baseNormals.size() != object.vertices.size()) {
        throw std::runtime_error("Mesh normal cache is inconsistent");
    }
    if (sx == 0.0f || sy == 0.0f || sz == 0.0f) {
        throw std::invalid_argument(
            "Mesh scale components must be non-zero when custom normals are used");
    }

    for (size_t i = 0; i < baseNormals.size(); ++i) {
        const Vector3& base = baseNormals[i];
        const double x = (double)base.x / sx;
        const double y = (double)base.y / sy;
        const double z = (double)base.z / sz;
        if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) {
            throw std::invalid_argument(
                "Mesh scale is too small for the authored normals");
        }
        const double length = std::sqrt(x * x + y * y + z * z);
        if (!std::isfinite(length)) {
            throw std::invalid_argument(
                "Mesh scale is too small for the authored normals");
        }
        if (!(length > 0.0)) {
            object.vertices[i].normal = base;
            continue;
        }
        const double scale = (double)FIXED_POINT_SCALE / length;
        object.vertices[i].normal.assign(
            static_cast<int32_t>(std::llround(x * scale)),
            static_cast<int32_t>(std::llround(y * scale)),
            static_cast<int32_t>(std::llround(z * scale)));
    }
}

struct PySprite;  // defined below; owned by PySceneWrapper

// Owns the framebuffer, depth buffer and all C++ objects referenced by the
// Python Scene.  Buffers are value-initialised: get_framebuffer() must never
// expose uninitialised heap memory.
struct PySceneWrapper {
    int width;
    int height;
    // Heap-stable buffers: Scene stores raw pointers to both.
    std::unique_ptr<std::vector<uint16_t>> colorBuffer;
    std::unique_ptr<std::vector<uint16_t>> depthBuffer;
    std::vector<uint16_t>& colorBuf;
    std::vector<uint16_t>& depthBuf;
    std::vector<std::unique_ptr<Object>> ownedObjects;
    // Sprites are Scene::addSprite() bare pointers: a growing vector would
    // move them and dangle the Scene.  Stable boxes fix that; the wrapper is
    // explicitly non-copyable so boxes are never cloned.
    std::vector<std::unique_ptr<std::unique_ptr<PySprite>>> ownedSprites;
    std::unique_ptr<Scene> scene;

    PySceneWrapper(const PySceneWrapper&) = delete;
    PySceneWrapper& operator=(const PySceneWrapper&) = delete;

    PySceneWrapper(int w, int h)
        : width(w), height(h),
          colorBuffer(std::make_unique<std::vector<uint16_t>>()),
          depthBuffer(std::make_unique<std::vector<uint16_t>>()),
          colorBuf(*colorBuffer), depthBuf(*depthBuffer)
    {
        if (w <= 0 || h <= 0) {
            throw py::value_error("Scene width and height must be positive");
        }
#if HALF_WIDTH_BUFFERS
        if ((w & 1) != 0) {
            throw py::value_error("Half-width framebuffer requires an even width");
        }
#endif
#if FIELD_BUFFERS
        if ((h & 1) != 0) {
            throw py::value_error("Field-buffered framebuffer requires an even height");
        }
#endif

        const size_t pixels = checked_product(
            static_cast<size_t>(w), static_cast<size_t>(h), "Scene dimensions");
        if (pixels > colorBuf.max_size() ||
            pixels > std::numeric_limits<size_t>::max() / sizeof(uint16_t)) {
            throw py::value_error("Scene colour buffer is too large");
        }

        const size_t zStride = static_cast<size_t>(ZBUFFER_STRIDE(w));
        const size_t zCells = checked_product(
            zStride, static_cast<size_t>(h), "Scene depth buffer");
        if (zCells > depthBuf.max_size()) {
            throw py::value_error("Scene depth buffer is too large");
        }

        colorBuf.assign(pixels, 0);
        depthBuf.assign(zCells, 0);
        scene = std::make_unique<Scene>(
            colorBuf.data(), depthBuf.data(), width, height);
        scene->setClearBuffer(true);
    }
};

// ---------------------------------------------------------------------------
// Python-owned textures
// ---------------------------------------------------------------------------

// Convert 8-bit RGB components into an RGB565 value with the same rounding the
// rasterizer uses when it expands RGB565 back to 24/32-bit output.
uint16_t pack_rgb565(unsigned r, unsigned g, unsigned b)
{
    return static_cast<uint16_t>(((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3));
}

TextureAddressMode read_address_mode(int mode)
{
    switch (mode) {
        case 0: return WRAP;
        case 1: return CLAMP;
        case 2: return ZERO;
        default:
            throw py::value_error("texture address_mode must be 0 (WRAP), 1 (CLAMP) or 2 (ZERO)");
    }
}

// A Texture whose pixel storage is owned by the Python object.  The base
// class is aggregate-constructed first so the data pointer is valid before
// the Python-visible object exists.  Scene and Material only ever borrow a
// Texture, so this class owns the texels for as long as Python can reach it;
// Material additionally keeps an owned copy alive (keep_alive in the binding).
struct PyTexture : Texture {
    std::vector<uint16_t> ownedData;
    // Tag for runtime identification: engine Texture is not polymorphic and
    // native textures are never Python-visible, so this is a safe marker.
    uint32_t pythonTextureTag = 0x50595458u; // 'PYTX'

    // Set by material.diffuse_map assignments: a Material owns a heap copy of
    // this object so the pixels survive deleting the Python attribute.
    bool ownedByMaterial = false;

    PyTexture(int w, int h, bool hasAlpha, uint16_t alphaColor,
              TextureAddressMode addressMode)
        : Texture(w, h, nullptr, hasAlpha, alphaColor, false, addressMode),
          ownedData(checked_product(static_cast<size_t>(w),
                                    static_cast<size_t>(h),
                                    "texture dimensions"))
    {
        data = ownedData.data();
    }

    int width() const { return Texture::width; }
    int height() const { return Texture::height; }
    int addressModeValue() const
    {
        switch (Texture::addressMode) {
            case WRAP: return 0;
            case CLAMP: return 1;
            case ZERO: return 2;
        }
        return 0;
    }

    // Accept a packed little-endian RGB565 byte string (2 bytes/pixel) or a
    // sequence of 16-bit integers.  Both routes keep the call native.
    void set_pixels_object(const py::object& pixels)
    {
        const size_t expected = ownedData.size();
        if (py::isinstance<py::bytes>(pixels) ||
            py::isinstance<py::bytearray>(pixels)) {
            const py::buffer_info info = py::reinterpret_borrow<py::buffer>(pixels).request();
            if (info.itemsize != 1) {
                throw py::value_error("texture bytes must use 1-byte items");
            }
            const size_t available = static_cast<size_t>(info.size);
            if (available != expected * sizeof(uint16_t)) {
                throw py::value_error(
                    "texture pixel data must contain width * height * 2 bytes");
            }
            std::memcpy(ownedData.data(), info.ptr, expected * sizeof(uint16_t));
            return;
        }

        const py::sequence sequence = py::reinterpret_borrow<py::sequence>(pixels);
        if (py::len(sequence) != expected) {
            throw py::value_error(
                "texture pixel data must contain width * height values");
        }
        for (size_t i = 0; i < expected; ++i) {
            const unsigned long value = sequence[i].cast<unsigned long>();
            if (value > 0xFFFFul) {
                throw py::value_error("texture pixel values must be in [0, 65535]");
            }
            ownedData[i] = static_cast<uint16_t>(value);
        }
    }

    void load_rgb_or_rgba(const py::buffer_info& info, int channels)
    {
        if (!info.format.empty() && info.format[0] != 'B' && info.format[0] != 'b') {
            throw py::value_error("texture images must supply uint8 channel data");
        }
        if (info.itemsize != 1) {
            throw py::value_error("texture images must supply uint8 channel data");
        }
        if (channels != 3 && channels != 4) {
            throw py::value_error("texture images must be RGB (3 bytes) or RGBA (4 bytes)");
        }
        const int rowBytes = width() * channels;
        for (int y = 0; y < height(); ++y) {
            const unsigned char* row =
                static_cast<const unsigned char*>(info.ptr) +
                static_cast<ptrdiff_t>(y) * info.strides[0];
            uint16_t* dst = ownedData.data() + static_cast<size_t>(y) * width();
            for (int x = 0; x < width(); ++x) {
                const unsigned char* src = row + x * channels;
                dst[x] = pack_rgb565(src[0], src[1], src[2]);
            }
        }
    }

    void load_rgb565_buffer(const py::buffer_info& info)
    {
        if (info.itemsize != 2 || info.ndim != 2 ||
            info.shape[0] != height() || info.shape[1] != width()) {
            throw py::value_error(
                "texture image size must match width x height");
        }
        for (int y = 0; y < height(); ++y) {
            const unsigned char* row =
                static_cast<const unsigned char*>(info.ptr) +
                static_cast<ptrdiff_t>(y) * info.strides[0];
            std::memcpy(ownedData.data() + static_cast<size_t>(y) * width(),
                        row, static_cast<size_t>(width()) * sizeof(uint16_t));
        }
    }

    // Public API: texture.load(image) accepts any buffer exposing either
    // (height, width, 3|4) uint8 channels, (height, width) uint16 RGB565 or a
    // flat uint8/uint16 buffer of the exact size.
    void load_object(py::object image)
    {
        const py::buffer buffer = py::reinterpret_borrow<py::buffer>(image);
        const py::buffer_info info = buffer.request();
        const size_t expectedPixels = ownedData.size();


        if (info.ndim == 3 &&
            static_cast<size_t>(info.shape[0]) == static_cast<size_t>(height()) &&
            static_cast<size_t>(info.shape[1]) == static_cast<size_t>(width()) &&
            (info.shape[2] == 3 || info.shape[2] == 4)) {
            load_rgb_or_rgba(info, static_cast<int>(info.shape[2]));
            return;
        }
        if (info.ndim == 2 && info.itemsize == 2 &&
            static_cast<size_t>(info.shape[0]) == static_cast<size_t>(height()) &&
            static_cast<size_t>(info.shape[1]) == static_cast<size_t>(width())) {
            load_rgb565_buffer(info);
            return;
        }
        // Flat storage: rows are packed and tight.
        const size_t available = static_cast<size_t>(info.size) *
                                 static_cast<size_t>(info.itemsize);
        if (info.itemsize == 1 && available == expectedPixels * 3) {
            for (size_t i = 0; i < expectedPixels; ++i) {
                const unsigned char* src =
                    static_cast<const unsigned char*>(info.ptr) + i * 3;
                ownedData[i] = pack_rgb565(src[0], src[1], src[2]);
            }
            return;
        }
        if (info.itemsize == 1 && available == expectedPixels * 4) {
            for (size_t i = 0; i < expectedPixels; ++i) {
                const unsigned char* src =
                    static_cast<const unsigned char*>(info.ptr) + i * 4;
                ownedData[i] = pack_rgb565(src[0], src[1], src[2]);
            }
            return;
        }
        if (info.itemsize == 2 && available == expectedPixels * 2) {
            std::memcpy(ownedData.data(), info.ptr, expectedPixels * 2);
            return;
        }
        throw py::value_error(
            "unsupported texture buffer: expected HxWx3/4 uint8 or HxW uint16 "
            "RGB565 data matching the texture size");
    }

    void set_pixel(int x, int y, int value)
    {
        if (x < 0 || y < 0 || x >= width() || y >= height()) {
            throw py::index_error("texture pixel coordinate out of range");
        }
        if (value < 0 || value > 0xFFFF) {
            throw py::value_error("texture pixel value must be in [0, 65535]");
        }
        ownedData[static_cast<size_t>(y) * width() + x] =
            static_cast<uint16_t>(value);
    }

    int get_pixel(int x, int y) const
    {
        if (x < 0 || y < 0 || x >= width() || y >= height()) {
            throw py::index_error("texture pixel coordinate out of range");
        }
        return ownedData[static_cast<size_t>(y) * width() + x];
    }

    py::bytes get_data() const
    {
        return py::bytes(reinterpret_cast<const char*>(ownedData.data()),
                         ownedData.size() * sizeof(uint16_t));
    }

};

struct PyMeshWrapper {
    Object object;
    std::vector<Vector3> basePositions;
    std::vector<Vector3> baseNormals;
    std::vector<Vector2> baseUVs;
    bool customNormals = false;

    PyMeshWrapper(
        const std::vector<std::array<float, 3>>& vertices,
        const std::vector<std::array<uint16_t, 3>>& triangles,
        const std::vector<std::array<float, 3>>& normals = {},
        const std::vector<std::array<float, 2>>& uvs = {})
    {
        if (vertices.size() < 3) {
            throw std::invalid_argument("Mesh requires at least 3 vertices");
        }
        if (vertices.size() > kMaxMeshVertices) {
            throw std::invalid_argument(
                "Mesh supports at most 65536 vertices (uint16 indices)");
        }

        object.vertices.reserve(vertices.size());
        basePositions.reserve(vertices.size());
        for (const auto& v : vertices) {
            const int32_t x = checked_round(v[0], "vertex x");
            const int32_t y = checked_round(v[1], "vertex y");
            const int32_t z = checked_round(v[2], "vertex z");

            Object::Vertex vertex;
            vertex.position.assign(x, y, z);
            object.addVertex(vertex);
            basePositions.push_back(vertex.position);
        }

        if (triangles.empty()) {
            if (vertices.size() == 3) {
                object.addTriangle(0, 1, 2, nullptr);
            } else {
                for (size_t i = 1; i + 1 < vertices.size(); ++i) {
                    object.addTriangle(
                        0,
                        static_cast<uint16_t>(i),
                        static_cast<uint16_t>(i + 1),
                        nullptr);
                }
            }
        } else {
            for (const auto& tri : triangles) {
                if (tri[0] >= vertices.size() ||
                    tri[1] >= vertices.size() ||
                    tri[2] >= vertices.size()) {
                    throw std::out_of_range("Triangle index out of vertex range");
                }
                object.addTriangle(tri[0], tri[1], tri[2], nullptr);
            }
        }

        baseUVs = readUVs(uvs, object.vertices.size());
        if (!baseUVs.empty()) {
            for (size_t i = 0; i < object.vertices.size(); ++i) {
                object.vertices[i].uv = baseUVs[i];
            }
        }
        baseNormals = readNormals(normals, object.vertices.size());
        if (!baseNormals.empty()) {
            customNormals = true;
            for (size_t i = 0; i < object.vertices.size(); ++i) {
                object.vertices[i].normal = baseNormals[i];
            }
            object.invalidatePositions();
        } else {
            rebuildFlatNormals(object, basePositions);
        }
        // rebuildFlatNormals() may split vertices; keep the authored UV cache
        // aligned with the (possibly longer) vertex list.
        for (size_t i = 0; i < object.vertices.size(); ++i) {
            if (!baseUVs.empty() && i < baseUVs.size()) {
                object.vertices[i].uv = baseUVs[i];
            } else if (baseUVs.empty()) {
                object.vertices[i].uv = Vector2(0, 0);
            }
        }
        object.calculateBoundingBox();
    }

    void setPosition(float x, float y, float z)
    {
        object.setPosition(
            checked_round(x, "position x"),
            checked_round(y, "position y"),
            checked_round(z, "position z"));
    }

    void setRotation(float x, float y, float z)
    {
        object.setRotation(
            checked_round(x, "rotation x"),
            checked_round(y, "rotation y"),
            checked_round(z, "rotation z"));
    }

    // The engine has no live per-object scale transform; scale is baked into
    // the local vertex positions. basePositions preserves the authored mesh so
    // repeated setScale() calls are absolute rather than cumulative.
    void setScale(float x, float y, float z)
    {
        if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) {
            throw std::invalid_argument("Mesh scale must be finite");
        }
        if (basePositions.size() != object.vertices.size()) {
            throw std::runtime_error("Mesh vertex cache is inconsistent");
        }
        if (customNormals && (x == 0.0f || y == 0.0f || z == 0.0f)) {
            throw std::invalid_argument(
                "Mesh scale components must be non-zero when custom normals "
                "are used");
        }

        for (size_t i = 0; i < basePositions.size(); ++i) {
            const Vector3& base = basePositions[i];
            object.vertices[i].position.assign(
                checked_round(static_cast<double>(base.x) * x, "scaled vertex x"),
                checked_round(static_cast<double>(base.y) * y, "scaled vertex y"),
                checked_round(static_cast<double>(base.z) * z, "scaled vertex z"));
        }

        object.invalidatePositions();
        if (customNormals) {
            applyScaledCustomNormals(object, baseNormals, x, y, z);
        } else {
            // The mesh was already split per unique face normal on creation,
            // so re-evaluating the face normals preserves the same topology.
            object.computeFlatNormals();
        }
        object.calculateBoundingBox();
    }

    CullingMode cullingMode() const { return object.cullingMode; }
    void setCullingMode(CullingMode mode) { object.cullingMode = mode; }

    BlendMode blendMode() const { return object.blendMode; }
    void setBlendMode(BlendMode mode) { object.blendMode = mode; }
};

bool is_python_texture(const Texture* texture)
{
    return texture != nullptr &&
           static_cast<const PyTexture*>(texture)->pythonTextureTag == 0x50595458u;
}

// ---------------------------------------------------------------------------
// Python sprites (screen-space overlays)
// ---------------------------------------------------------------------------
//
// Scene::addSprite() stores a bare pointer and composites every registered
// sprite after the 3D pass.  Python sprites therefore live in an owning list
// on the Scene wrapper: objects are stable, and removing a sprite nulls the
// Scene's record instead of invalidating a pointer mid-frame.
struct PySprite {
    Sprite2D sprite;
    // Heap-allocated so PySprite stays movable: the owning
    // std::vector<std::unique_ptr<PySprite>> only ever moves the unique_ptr,
    // but a member Material would be copied by value in intermediates.
    std::unique_ptr<Material> material;
    // Heap-owned copies of textures this sprite references.  A sprite may
    // outlive the Python Texture/Material it was created from, and
    // Material's destructor frees ownedDiffuseMap, so each sprite keeps its
    // own pixel snapshot instead of borrowing an evictable Python object.
    std::unique_ptr<PyTexture> textureCopy;
    std::unique_ptr<Texture> viewTexture;
    bool materialReady = false;
    bool registered = false;
    int width = 0;
    int height = 0;
    bool useTexture = false;

    explicit PySprite(int zOrder) : material(std::make_unique<Material>())
    {
        sprite.zOrder = zOrder;
        sprite.alpha = 255;
        sprite.enabled = true;
        material->shadingMode = ShadingMode::UNLIT;
    }

    Sprite2D* raw() { return &sprite; }

    // Remember the construction parameters so resize()/rebuild helpers can
    // re-create the sprite content without a Python-side copy.
    int solidColor = 0xFFFF;
    int solidAlpha = 255;
    int rawAlpha = 255;

    void useSolid(int color, int alpha)
    {
        solidColor = color;
        solidAlpha = alpha;
        if (color < 0 || color > 0xFFFF) {
            throw py::value_error("sprite colour must be in [0, 65535]");
        }
        if (alpha < 0 || alpha > 255) {
            throw py::value_error("sprite alpha must be in [0, 255]");
        }
        textureCopy.reset();
        viewTexture.reset();
        useTexture = false;
        *material = Material(static_cast<uint16_t>(color),
                             static_cast<uint8_t>(alpha));
        material->shadingMode = ShadingMode::UNLIT;
        materialReady = true;
        sprite.material = material.get();
        sprite.alpha = 255;   // alpha lives on the material
        sprite.width = width;
        sprite.height = height;
    }

    void useTextureMap(const PyTexture& source, int alpha)
    {
        if (alpha < 0 || alpha > 255) {
            throw py::value_error("sprite alpha must be in [0, 255]");
        }
        textureCopy = std::make_unique<PyTexture>(
            source.width(), source.height(), source.hasAlpha,
            source.alphaColor, source.addressMode);
        std::memcpy(textureCopy->data, source.data,
                    source.ownedData.size() * sizeof(uint16_t));
        viewTexture.reset();
        useTexture = true;
        *material = Material(0xFFFF, static_cast<uint8_t>(alpha));
        material->diffuseMap = textureCopy.get();
        material->shadingMode = ShadingMode::UNLIT;
        materialReady = true;
        sprite.material = material.get();
        sprite.alpha = 255;
        sprite.width = sprite.sourceWidth();
        sprite.height = sprite.sourceHeight();
    }

    void useMaterialCopy(const Material& source)
    {
        if (!source.diffuseMap) {
            throw py::value_error(
                "sprite material must have a diffuse_map");
        }
        const Texture& tex = *source.diffuseMap;
        if (tex.width <= 0 || tex.height <= 0 || !tex.data) {
            throw py::value_error("sprite texture has no pixel data");
        }
        textureCopy = std::make_unique<PyTexture>(
            tex.width, tex.height, tex.hasAlpha, tex.alphaColor,
            tex.addressMode);
        std::memcpy(textureCopy->data, tex.data,
                    textureCopy->ownedData.size() * sizeof(uint16_t));
        viewTexture.reset();
        useTexture = true;
        *material = source;
        material->diffuseMap = textureCopy.get();
        materialReady = true;
        sprite.material = material.get();
        sprite.width = sprite.sourceWidth();
        sprite.height = sprite.sourceHeight();
    }

    // Recompute Sprite2D sizing after mutation.  Solid sprites use the
    // explicit width/height; textured sprites always track the texture size.
    void resolve()
    {
        if (!sprite.material) return;
        if (useTexture) {
            sprite.width = sprite.sourceWidth();
            sprite.height = sprite.sourceHeight();
        } else {
            sprite.width = width;
            sprite.height = height;
        }
    }

    // Point the sprite at a natively-rendered RGB565 buffer (Scene's
    // framebuffer).  The copy lives on the sprite so the blit never reads a
    // buffer that has already been re-rendered or freed.
    void useRawTexture(int w, int h, const uint16_t* pixels, int alpha)
    {
        if (alpha < 0 || alpha > 255) {
            throw py::value_error("sprite alpha must be in [0, 255]");
        }
        rawAlpha = alpha;
        if (!textureCopy || textureCopy->width() != w ||
            textureCopy->height() != h) {
            textureCopy = std::make_unique<PyTexture>(w, h, false, 0, CLAMP);
        }
        std::memcpy(textureCopy->data, pixels,
                    textureCopy->ownedData.size() * sizeof(uint16_t));
        viewTexture.reset();
        useTexture = true;
        *material = Material(0xFFFF, static_cast<uint8_t>(alpha));
        material->diffuseMap = textureCopy.get();
        material->shadingMode = ShadingMode::UNLIT;
        materialReady = true;
        sprite.material = material.get();
        sprite.alpha = 255;
        sprite.width = w;
        sprite.height = h;
    }
};

Object* add_owned_mesh(PySceneWrapper& self, const Object& source, Material& material)
{
    auto object = std::make_unique<Object>(source);
    for (auto& tri : object->triangles) {
        tri.material = &material;
        tri.colorBaked = false;
    }
    object->calculateBoundingBox();

    Object* raw = object.get();
    self.ownedObjects.push_back(std::move(object));
    self.scene->addObject(raw);
    return raw;
}

PySprite* add_owned_sprite(PySceneWrapper& self,
                           std::unique_ptr<PySprite> sprite)
{
    PySprite* raw = sprite.get();
    self.scene->addSprite(raw->raw());
    raw->registered = true;
    self.ownedSprites.push_back(
        std::make_unique<std::unique_ptr<PySprite>>(std::move(sprite)));
    return raw;
}

} // namespace

PYBIND11_MODULE(_pyjet, m)
{
    m.doc() = "Python bindings for the Jet 3D software rasteriser";
    m.attr("PIXEL_FORMAT") = "RGB565";

    m.def("rgb565", [](int r, int g, int b) {
              if (r < 0 || r > 255 || g < 0 || g > 255 || b < 0 || b > 255) {
                  throw py::value_error("rgb565 components must be in [0, 255]");
              }
              return pack_rgb565(static_cast<unsigned>(r),
                                 static_cast<unsigned>(g),
                                 static_cast<unsigned>(b));
          },
          py::arg("r"), py::arg("g"), py::arg("b"),
          R"pbdoc(
Pack 8-bit R, G and B components into an RGB565 value.

Useful for material and texture colours::

    red = pyjet3d.rgb565(255, 0, 0)   # 0xF800
)pbdoc");

    m.def("framebuffer_to_rgb",
          [](py::bytes framebuffer, int width, int height) {
              if (width <= 0 || height <= 0) {
                  throw py::value_error("width and height must be positive");
              }
              const size_t pixels = checked_product(
                  static_cast<size_t>(width), static_cast<size_t>(height),
                  "framebuffer dimensions");
              const size_t expected = checked_product(
                  pixels, sizeof(uint16_t), "framebuffer dimensions");
              if (static_cast<size_t>(PyBytes_GET_SIZE(framebuffer.ptr())) != expected) {
                  throw py::value_error(
                      "framebuffer size does not match width * height * 2");
              }
              std::vector<uint8_t> output(
                  checked_product(pixels, 3, "framebuffer dimensions"));
              const char* source = PyBytes_AS_STRING(framebuffer.ptr());
              {
                  py::gil_scoped_release release;
                  convertRGB565ToRGB888(
                      reinterpret_cast<const uint16_t*>(source),
                      output.data(), pixels);
              }
              return py::bytes(reinterpret_cast<const char*>(output.data()),
                               output.size());
          },
          py::arg("framebuffer"), py::arg("width"), py::arg("height"),
          R"pbdoc(
Convert a packed RGB565 framebuffer to RGB888 in native code.

The returned ``bytes`` object contains three bytes per pixel in R, G, B order.
This replaces the old Python-level per-frame conversion loop; the SIMD clear
and span helpers keep the hot render path independent of the Python GIL.
)pbdoc");

    m.def("framebuffer_to_rgba",
          [](py::bytes framebuffer, int width, int height) {
              if (width <= 0 || height <= 0) {
                  throw py::value_error("width and height must be positive");
              }
              const size_t pixels = checked_product(
                  static_cast<size_t>(width), static_cast<size_t>(height),
                  "framebuffer dimensions");
              const size_t expected = checked_product(
                  pixels, sizeof(uint16_t), "framebuffer dimensions");
              if (static_cast<size_t>(PyBytes_GET_SIZE(framebuffer.ptr())) != expected) {
                  throw py::value_error(
                      "framebuffer size does not match width * height * 2");
              }
              std::vector<uint32_t> output(pixels);
              const char* source = PyBytes_AS_STRING(framebuffer.ptr());
              {
                  py::gil_scoped_release release;
                  convertRGB565ToRGBA8888(
                      reinterpret_cast<const uint16_t*>(source),
                      output.data(), pixels);
              }
              return py::bytes(reinterpret_cast<const char*>(output.data()),
                               checked_product(output.size(), sizeof(uint32_t),
                                               "framebuffer dimensions"));
          },
          py::arg("framebuffer"), py::arg("width"), py::arg("height"),
          R"pbdoc(
Convert a packed RGB565 framebuffer to opaque RGBA8888 bytes.

Each pixel is returned as four bytes in R, G, B, 0xFF order, which is directly
usable by Pillow ``RGBA`` images and true RGBA surfaces.
)pbdoc");

    py::class_<Vector3>(m, "Vector3", "Engine-space integer vector (world units).")
        .def(py::init<int32_t, int32_t, int32_t>(),
             py::arg("x") = 0, py::arg("y") = 0, py::arg("z") = 0)
        .def_readwrite("x", &Vector3::x)
        .def_readwrite("y", &Vector3::y)
        .def_readwrite("z", &Vector3::z)
        .def("__repr__", [](const Vector3& v) {
            return "Vector3(" + std::to_string(v.x) + ", " +
                   std::to_string(v.y) + ", " + std::to_string(v.z) + ")";
        });

    py::class_<Color>(m, "Color", "8-bit RGB colour used by lights.")
        .def(py::init([](int r, int g, int b) {
                 return Color{checked_component(r, "red"),
                              checked_component(g, "green"),
                              checked_component(b, "blue")};
             }),
             py::arg("r") = 255, py::arg("g") = 255, py::arg("b") = 255)
        .def_readwrite("r", &Color::r)
        .def_readwrite("g", &Color::g)
        .def_readwrite("b", &Color::b)
        .def("__repr__", [](const Color& c) {
            return "Color(" + std::to_string(c.r) + ", " +
                   std::to_string(c.g) + ", " + std::to_string(c.b) + ")";
        });

    py::enum_<ShadingMode>(m, "ShadingMode")
        .value("FLAT", ShadingMode::FLAT)
        .value("GOURAUD", ShadingMode::GOURAUD)
        .value("PHONG", ShadingMode::PHONG)
        .value("WIREFRAME", ShadingMode::WIREFRAME)
        .value("UNLIT", ShadingMode::UNLIT)
        .value("WATER_REFLECT", ShadingMode::WATER_REFLECT)
        .value("ADDITIVE", ShadingMode::ADDITIVE)
        .export_values();

    py::enum_<CullingMode>(m, "CullingMode")
        .value("CULL_BACKFACES", CullingMode::CULL_BACKFACES)
        .value("CULL_FRONTFACES", CullingMode::CULL_FRONTFACES)
        .value("NO_CULLING", CullingMode::NO_CULLING)
        .export_values();

    py::enum_<BlendMode>(m, "BlendMode")
        .value("BLEND_REPLACE", BlendMode::BLEND_REPLACE)
        .value("BLEND_ADD", BlendMode::BLEND_ADD)
        .value("BLEND_SUBTRACT", BlendMode::BLEND_SUBTRACT)
        .value("BLEND_SCALE", BlendMode::BLEND_SCALE)
        .value("BLEND_AVERAGE", BlendMode::BLEND_AVERAGE)
        .value("BLEND_XOR", BlendMode::BLEND_XOR)
        .export_values();

    py::class_<Material>(m, "Material")
        .def(py::init<uint16_t>(), py::arg("color") = 0xFFFF)
        .def(py::init([](uint16_t color, int alpha) {
                 return Material(color, checked_component(alpha, "alpha"));
             }),
             py::arg("color"), py::arg("alpha"))
        .def_readwrite("color", &Material::color)
        .def_readwrite("alpha", &Material::alpha)
        .def_readwrite("diffuse", &Material::diffuse)
        .def_readwrite("specular", &Material::specular)
        .def_readwrite("emissive", &Material::emissive)
        .def_readwrite("specularExponent", &Material::specularExponent)
        .def_readwrite("perspectiveCorrect", &Material::perspectiveCorrect)
        .def_readwrite("waterYBias", &Material::waterYBias)
        .def_readwrite("waterReflectionMaxY", &Material::waterReflectionMaxY)
        .def_readwrite("shadingMode", &Material::shadingMode)
        .def_property(
            "diffuse_map",
            [](const Material& self) -> py::object {
                if (!self.diffuseMap) return py::none();
                const Texture* tex = self.diffuseMap;
                if (is_python_texture(tex)) {
                    return py::cast(static_cast<const PyTexture*>(tex),
                                    py::return_value_policy::reference);
                }
                return py::cast(tex, py::return_value_policy::reference);
            },
            py::cpp_function(
                [](Material& self, py::object value) {
                    // A Python Texture is heap-owned here so the material never
                    // dangles if the Python attribute is dropped later.  The
                    // keep_alive below also holds the Python object itself.
                    delete self.ownedDiffuseMap;
                    self.ownedDiffuseMap = nullptr;
                    self.diffuseMap = nullptr;
                    if (value.is_none()) {
                        return;
                    }
                    PyTexture& tex = py::cast<PyTexture&>(value);
                    PyTexture* copy = new PyTexture(
                        tex.width(), tex.height(), tex.hasAlpha,
                        tex.alphaColor, tex.addressMode);
                    std::memcpy(copy->data, tex.data,
                                tex.ownedData.size() * sizeof(uint16_t));
                    self.ownedDiffuseMap = copy;
                    self.diffuseMap = copy;
                },
                py::keep_alive<1, 2>()),
            R"pbdoc(
Optional diffuse texture (a :class:`pyjet3d.Texture`).

The material takes a native snapshot of the texture, so later edits to the
Python texture object do not affect an already-bound material.  Set to
``None`` to return to flat colour shading.  Textured faces need ``uvs`` on
the mesh; see :class:`pyjet3d.Mesh`.
)pbdoc");

    py::class_<Camera>(m, "Camera")
        .def(py::init<>())
        .def_property(
            "position",
            [](const Camera& self) {
                return std::make_tuple(self.position.x, self.position.y, self.position.z);
            },
            [](Camera& self, const std::tuple<int32_t, int32_t, int32_t>& p) {
                self.setPosition(std::get<0>(p), std::get<1>(p), std::get<2>(p));
            })
        .def_property(
            "rotation",
            [](const Camera& self) {
#if FLOAT_CAMERA_ANGLES
                constexpr float radToDeg = 57.29577951308232f;
                return std::make_tuple(self.rotation.x * radToDeg,
                                       self.rotation.y * radToDeg,
                                       self.rotation.z * radToDeg);
#else
                return std::make_tuple(static_cast<float>(self.rotation.x),
                                       static_cast<float>(self.rotation.y),
                                       static_cast<float>(self.rotation.z));
#endif
            },
            [](Camera& self, const std::tuple<float, float, float>& r) {
                self.setRotation(
                    checked_round(std::get<0>(r), "rotation x"),
                    checked_round(std::get<1>(r), "rotation y"),
                    checked_round(std::get<2>(r), "rotation z"));
            })
        .def_property_readonly("fov", [](const Camera& self) { return self.fov; })
        .def_readwrite("nearPlane", &Camera::nearPlane)
        .def_readwrite("farPlane", &Camera::farPlane)
        .def("setPosition", [](Camera& self, float x, float y, float z) {
            self.setPosition(
                checked_round(x, "camera x"),
                checked_round(y, "camera y"),
                checked_round(z, "camera z"));
        })
        .def("setRotation", [](Camera& self, float x, float y, float z) {
            self.setRotation(
                checked_round(x, "camera rotation x"),
                checked_round(y, "camera rotation y"),
                checked_round(z, "camera rotation z"));
        })
        .def("lookAt", [](Camera& self, float x, float y, float z) {
            self.lookAt(Vector3(
                checked_round(x, "look-at x"),
                checked_round(y, "look-at y"),
                checked_round(z, "look-at z")));
        })
        .def("setFOV", [](Camera& self, float fov, int screenWidth) {
            if (screenWidth <= 0) {
                throw py::value_error("screen_width must be positive");
            }
            if (!std::isfinite(fov) || fov <= 0.0f || fov >= 180.0f) {
                throw py::value_error("fov must be in (0, 180) degrees");
            }
            self.setFOV(fov, screenWidth);
        }, py::arg("fov"), py::arg("screen_width") = 320);

    py::class_<PyTexture>(m, "Texture", R"pbdoc(
RGB565 texture with Python-owned pixel storage.

Create it with an explicit size and fill it with :meth:`load`, :meth:`set_pixel`
or :meth:`set_pixels`.  Textures are bound to a material with
``material.diffuse_map = texture``; a mesh coordinates the image with per-vertex
``uvs`` in the 0..1 range and faces are sampled with nearest-neighbour filtering.

Pixels are packed 5-6-5 RGB values, matching the engine framebuffer format and
the ``R``/``G``/``B`` bit layout described in :func:`pyjet3d.rgb565`.
)pbdoc")
        .def(py::init([](int width, int height, bool hasAlpha,
                         int alphaColor, int addressMode) {
                 if (width <= 0 || height <= 0) {
                     throw py::value_error("texture size must be positive");
                 }
                 if (alphaColor < 0 || alphaColor > 0xFFFF) {
                     throw py::value_error("alpha_color must be in [0, 65535]");
                 }
                 return std::make_unique<PyTexture>(
                     width, height, hasAlpha,
                     static_cast<uint16_t>(alphaColor),
                     read_address_mode(addressMode));
             }),
             py::arg("width"), py::arg("height"),
             py::arg("has_alpha") = false, py::arg("alpha_color") = 0,
             py::arg("address_mode") = 0,
             R"pbdoc(
Create an empty texture.

:param width: Texture width in pixels (positive).
:param height: Texture height in pixels (positive).
:param has_alpha: When true, every texel equal to ``alpha_color`` is drawn as
    transparent (colour-key transparency).
:param alpha_color: RGB565 colour key used when ``has_alpha`` is true.
:param address_mode: 0 = WRAP (tile), 1 = CLAMP, 2 = ZERO.
)pbdoc")
        .def_property_readonly("width", &PyTexture::width)
        .def_property_readonly("height", &PyTexture::height)
        .def_property(
            "has_alpha",
            [](const PyTexture& self) { return self.hasAlpha; },
            [](PyTexture& self, bool value) { self.hasAlpha = value; },
            "Treat ``alpha_color`` texels as transparent when true.")
        .def_property(
            "alpha_color",
            [](const PyTexture& self) { return self.alphaColor; },
            [](PyTexture& self, int value) {
                if (value < 0 || value > 0xFFFF) {
                    throw py::value_error("alpha_color must be in [0, 65535]");
                }
                self.alphaColor = static_cast<uint16_t>(value);
            })
        .def_property(
            "address_mode",
            [](const PyTexture& self) { return self.addressModeValue(); },
            [](PyTexture& self, int value) {
                self.addressMode = read_address_mode(value);
            },
            "0 = WRAP, 1 = CLAMP, 2 = ZERO.")
        .def("load", &PyTexture::load_object, py::arg("image"),
             R"pbdoc(
Upload an RGB, RGBA or RGB565 image buffer.

Accepted layouts are ``(height, width, 3)`` / ``(height, width, 4)`` uint8
data (for example a Pillow image's ``tobytes()`` reshaped or a NumPy array),
``(height, width)`` uint16 RGB565 data, or a flat byte buffer of
``width * height * 3`` / ``* 4`` / ``* 2`` bytes.
)pbdoc")
        .def("set_pixels", &PyTexture::set_pixels_object, py::arg("pixels"),
             R"pbdoc(
Replace every texel from packed bytes (``width * height * 2`` little-endian
RGB565 bytes) or a sequence of ``width * height`` 16-bit integers.
)pbdoc")
        .def("get_pixels", &PyTexture::get_data,
             "Return the packed little-endian RGB565 pixel bytes.")
        .def("set_pixel", &PyTexture::set_pixel,
             py::arg("x"), py::arg("y"), py::arg("color"))
        .def("get_pixel", &PyTexture::get_pixel, py::arg("x"), py::arg("y"));

    py::class_<PyMeshWrapper>(m, "Mesh")
        .def(
            py::init<const std::vector<std::array<float, 3>>&,
                     const std::vector<std::array<uint16_t, 3>>&,
                     const std::vector<std::array<float, 3>>&,
                     const std::vector<std::array<float, 2>>&>(),
            py::arg("vertices"),
            py::arg("indices") = std::vector<std::array<uint16_t, 3>>{},
            py::arg("normals") = std::vector<std::array<float, 3>>{},
            py::arg("uvs") = std::vector<std::array<float, 2>>{},
            R"pbdoc(
Create mesh geometry from vertex positions, optional triangle indices,
optional per-vertex normals and optional per-vertex texture coordinates.

Vertices use a counter-clockwise winding order for front faces.  Use
``mesh.cullingMode = pyjet3d.CullingMode.NO_CULLING`` for double-sided meshes.

If ``normals`` is omitted, normals are computed per face.  Shared vertices
with different face normals are split automatically, so FLAT/GOURAUD/PHONG
lighting stays predictable for indexed meshes such as a cube.  Supplying one
normal per vertex enables smooth GOURAUD/PHONG shading.

Pass one ``(u, v)`` pair per vertex when the mesh uses a textured material.
Texture coordinates are normalised to 0..1 and stored at the engine's
fixed-point precision.
)pbdoc")
        .def("setPosition", &PyMeshWrapper::setPosition,
             py::arg("x"), py::arg("y"), py::arg("z"))
        .def("setRotation", &PyMeshWrapper::setRotation,
             py::arg("x"), py::arg("y"), py::arg("z"))
        .def("setScale", &PyMeshWrapper::setScale,
             py::arg("x"), py::arg("y"), py::arg("z"),
             "Bake an absolute local-space scale into the mesh vertices.")
        .def_property("cullingMode",
                      &PyMeshWrapper::cullingMode,
                      &PyMeshWrapper::setCullingMode)
        .def_property("blendMode",
                      &PyMeshWrapper::blendMode,
                      &PyMeshWrapper::setBlendMode)
        .def_property(
            "ignoreZBuffer",
            [](const PyMeshWrapper& self) { return self.object.ignoreZBuffer; },
            [](PyMeshWrapper& self, bool value) { self.object.ignoreZBuffer = value; })
        .def_property(
            "noWriteZBuffer",
            [](const PyMeshWrapper& self) { return self.object.noWriteZBuffer; },
            [](PyMeshWrapper& self, bool value) { self.object.noWriteZBuffer = value; })
        .def_property(
            "enabled",
            [](const PyMeshWrapper& self) { return self.object.enabled; },
            [](PyMeshWrapper& self, bool value) { self.object.enabled = value; });

    py::class_<DirectionalLight>(m, "DirectionalLight")
        .def(py::init([](int azimuth, int elevation, int r, int g, int b, int intensity) {
                 if (intensity < 0 || intensity > 65535) {
                     throw py::value_error("intensity must be in [0, 65535]");
                 }
                 return DirectionalLight(
                     Vector3(azimuth, elevation, 0),
                     Color{checked_component(r, "red"),
                           checked_component(g, "green"),
                           checked_component(b, "blue")},
                     static_cast<uint16_t>(intensity));
             }),
             py::arg("azimuth") = 225,
             py::arg("elevation") = 45,
             py::arg("r") = 255,
             py::arg("g") = 255,
             py::arg("b") = 255,
             py::arg("intensity") = 255)
        .def_readwrite("direction", &DirectionalLight::direction)
        .def_readwrite("color", &DirectionalLight::color)
        .def_readwrite("intensity", &DirectionalLight::intensity)
        .def("updateDirection", [](DirectionalLight& self, int azimuth, int elevation) {
            self.updateDirection(Vector3(azimuth, elevation, 0));
        }, py::arg("azimuth"), py::arg("elevation"));

    py::class_<AmbientLight>(m, "AmbientLight")
        .def(py::init([](int r, int g, int b) {
                 return AmbientLight(Color{
                     checked_component(r, "red"),
                     checked_component(g, "green"),
                     checked_component(b, "blue")});
             }),
             py::arg("r") = 32, py::arg("g") = 32, py::arg("b") = 32)
        .def_readwrite("color", &AmbientLight::color);

    py::class_<PointLight>(m, "PointLight", R"pbdoc(
A world-space diffuse point light.

The built-in FLAT, GOURAUD and PHONG paths evaluate enabled point lights.
Intensity fades linearly from full brightness at ``rangeMin`` to zero at
``rangeMax``.  When ``rangeMax <= rangeMin`` (for example both set to zero)
the light has no distance attenuation.  Point lights add a range calculation
per shaded sample, so use a small number of them in software-rendered scenes.
)pbdoc")
        .def(py::init([](int x, int y, int z,
                         int r, int g, int b,
                         int rangeMin, int rangeMax) {
                 if (rangeMin < 0 || rangeMin > 65535 ||
                     rangeMax < 0 || rangeMax > 65535 ||
                     rangeMax < rangeMin) {
                     throw py::value_error("invalid point-light range");
                 }
                 return PointLight(
                     Vector3(x, y, z),
                     Color{checked_component(r, "red"),
                           checked_component(g, "green"),
                           checked_component(b, "blue")},
                     static_cast<uint16_t>(rangeMin),
                     static_cast<uint16_t>(rangeMax));
             }),
             py::arg("x"), py::arg("y"), py::arg("z"),
             py::arg("r") = 255, py::arg("g") = 255, py::arg("b") = 255,
             py::arg("rangeMin") = 0, py::arg("rangeMax") = 255)
        .def_readwrite("position", &PointLight::position)
        .def_readwrite("color", &PointLight::color)
        .def_readwrite("rangeMin", &PointLight::rangeMin)
        .def_readwrite("rangeMax", &PointLight::rangeMax)
        .def_readwrite("enabled", &PointLight::enabled);

    py::class_<PySprite>(m, "Sprite", R"pbdoc(
Screen-space overlay drawn by :meth:`Scene.render` after all 3D geometry.

Sprites are created through :meth:`Scene.add_sprite`, which returns an object
owned by the scene.  Position, size, alpha and visibility are mutable at any
time; changes apply to the next rendered frame.
)pbdoc")
        .def_property("x",
            [](const PySprite& self) { return self.sprite.x; },
            [](PySprite& self, int value) { self.sprite.x = value; },
            "Left edge in framebuffer pixels.")
        .def_property("y",
            [](const PySprite& self) { return self.sprite.y; },
            [](PySprite& self, int value) { self.sprite.y = value; },
            "Top edge in framebuffer pixels.")
        .def_property("width",
            [](const PySprite& self) {
                return self.useTexture ? self.sprite.sourceWidth() : self.width;
            },
            [](PySprite& self, int value) {
                if (value <= 0) {
                    throw py::value_error("sprite width must be positive");
                }
                if (self.useTexture) {
                    throw py::value_error(
                        "textured sprite size follows the texture; resize it "
                        "with set_texture/set_image instead");
                }
                self.width = value;
                self.sprite.width = value;
            },
            "Width in pixels (solid sprites only; textured sprites track the texture).")
        .def_property("height",
            [](const PySprite& self) {
                return self.useTexture ? self.sprite.sourceHeight() : self.height;
            },
            [](PySprite& self, int value) {
                if (value <= 0) {
                    throw py::value_error("sprite height must be positive");
                }
                if (self.useTexture) {
                    throw py::value_error(
                        "textured sprite size follows the texture; resize it "
                        "with set_texture/set_image instead");
                }
                self.height = value;
                self.sprite.height = value;
            },
            "Height in pixels (solid sprites only; textured sprites track the texture).")
        .def_property("enabled",
            [](const PySprite& self) { return self.sprite.enabled; },
            [](PySprite& self, bool value) { self.sprite.enabled = value; },
            "When false the sprite is skipped and disappears from the frame.")
        .def_property("alpha",
            [](const PySprite& self) { return int(self.sprite.alpha); },
            [](PySprite& self, int value) {
                if (value < 0 || value > 255) {
                    throw py::value_error("sprite alpha must be in [0, 255]");
                }
                self.sprite.alpha = static_cast<uint8_t>(value);
            },
            "Per-sprite alpha multiplied with the material alpha (0..255).")
        .def_property("z_order",
            [](const PySprite& self) { return self.sprite.zOrder; },
            [](PySprite& self, int value) { self.sprite.zOrder = value; },
            "Draw order; lower values are composited first (behind).")
        .def_property("flip_x",
            [](const PySprite& self) {
                return (self.sprite.textureFlags & Sprite2D::FLIP_X) != 0;
            },
            [](PySprite& self, bool value) {
                self.sprite.textureFlags = static_cast<uint8_t>(
                    value ? (self.sprite.textureFlags | Sprite2D::FLIP_X)
                          : (self.sprite.textureFlags & ~Sprite2D::FLIP_X));
            },
            "Mirror the sprite image horizontally without changing its size.")
        .def_property("flip_y",
            [](const PySprite& self) {
                return (self.sprite.textureFlags & Sprite2D::FLIP_Y) != 0;
            },
            [](PySprite& self, bool value) {
                self.sprite.textureFlags = static_cast<uint8_t>(
                    value ? (self.sprite.textureFlags | Sprite2D::FLIP_Y)
                          : (self.sprite.textureFlags & ~Sprite2D::FLIP_Y));
            },
            "Mirror the sprite image vertically without changing its size.")
        .def_property(
            "blend_additive",
            [](const PySprite& self) {
                return self.sprite.blendMode == BlendMode::BLEND_ADD;
            },
            [](PySprite& self, bool value) {
                self.sprite.blendMode =
                    value ? BlendMode::BLEND_ADD : BlendMode::BLEND_REPLACE;
            },
            "Additive blending is ideal for glows and highlights.")
        .def("set_color", &PySprite::useSolid,
             py::arg("color"), py::arg("alpha") = 255,
             "Replace the sprite with a solid RGB565 rectangle.")
        .def("refresh_framebuffer",
             [](PySprite& self, PySceneWrapper& scene) {
                 self.useRawTexture(scene.width, scene.height,
                                    scene.colorBuf.data(), self.rawAlpha);
             },
             py::arg("scene"),
             "Re-capture the scene framebuffer into a framebuffer sprite.")
        .def("resolve", &PySprite::resolve,
             "Recompute the drawn size after changing width/height.")
        .def("set_texture", &PySprite::useTextureMap,
             py::arg("texture"), py::arg("alpha") = 255,
             "Replace the sprite with a copy of a Texture.")
        .def("set_material", &PySprite::useMaterialCopy,
             py::arg("material"),
             "Replace the sprite with a copy of a textured or solid material.")
        .def("set_image", &PySprite::useRawTexture,
             py::arg("width"), py::arg("height"), py::arg("pixels"),
             py::arg("alpha") = 255,
             R"pbdoc(
Replace the sprite with a raw RGB565 pixel buffer.

``pixels`` is a ``width * height * 2`` byte buffer in the engine's
little-endian RGB565 format, i.e. the bytes returned by
:meth:`Scene.get_framebuffer`.  The data is copied immediately, so the source
buffer can be reused straight after the call.
)pbdoc");

    py::class_<PySceneWrapper>(m, "Scene")
        .def(py::init<int, int>(), py::arg("width") = 320, py::arg("height") = 240)
        .def_property_readonly("width", [](const PySceneWrapper& self) {
            return self.width;
        })
        .def_property_readonly("height", [](const PySceneWrapper& self) {
            return self.height;
        })
        .def_property_readonly("pixel_format", [](const PySceneWrapper&) {
            return std::string("RGB565");
        })
        .def_property_readonly("frame_counter", [](const PySceneWrapper& self) {
            return self.scene->frameCounter;
        })
        .def_property_readonly("last_frame_drawn_objects", [](const PySceneWrapper& self) {
            return self.scene->lastFrameDrawnObjects;
        })
        .def_property_readonly("last_frame_drawn_triangles", [](const PySceneWrapper& self) {
            return self.scene->lastFrameDrawnTriangles;
        })
        .def_property_readonly("last_frame_rasterized_triangles", [](const PySceneWrapper& self) {
            return self.scene->lastFrameRasterizedTriangles;
        })
        .def_property("thread_count",
            [](const PySceneWrapper& self) {
                return self.scene->getThreadCount();
            },
            [](PySceneWrapper& self, int count) {
                if (count < 0) {
                    throw py::value_error("thread_count must be >= 0");
                }
                self.scene->setThreadCount(count);
            },
            R"pbdoc(
Number of CPU participants used by the tile rasterizer (including the
calling thread). 0 selects the hardware default, 1 forces the classic serial
path, and values above 1 request a specific participant count. The count is
clamped by the engine to a safe maximum.
)pbdoc")
        .def_property("threaded_rendering",
            [](const PySceneWrapper& self) {
                return self.scene->isThreadedRendering();
            },
            [](PySceneWrapper& self, bool enabled) {
                self.scene->setThreadedRendering(enabled);
            },
            "Enable or disable the internal framebuffer tile pool.")
        .def("setThreadCount",
            [](PySceneWrapper& self, int count) {
                if (count < 0) {
                    throw py::value_error("count must be >= 0");
                }
                self.scene->setThreadCount(count);
            },
            py::arg("count"),
            "Set raster participants: 0 = auto, 1 = serial, >1 = explicit.")
        .def("setCamera",
             [](PySceneWrapper& self, Camera& cam) {
                 cam.setFOV(cam.fov, self.width);
                 self.scene->setCamera(&cam);
             },
             py::arg("camera"), py::keep_alive<1, 2>(),
             "Set the active camera. The scene keeps a reference to it.")
        .def("setDirectionalLight",
             [](PySceneWrapper& self, DirectionalLight& light) {
                 self.scene->setDirectionalLight(&light);
             },
             py::arg("light"), py::keep_alive<1, 2>(),
             "Set the active directional light. The scene keeps a reference.")
        .def("setAmbientLight",
             [](PySceneWrapper& self, AmbientLight& light) {
                 self.scene->setAmbientLight(&light);
             },
             py::arg("light"), py::keep_alive<1, 2>(),
             "Set the active ambient light. The scene keeps a reference.")
        .def("addPointLight",
             [](PySceneWrapper& self, PointLight& light) {
                 self.scene->addPointLight(&light);
             },
             py::arg("light"), py::keep_alive<1, 2>(),
             "Add a point light. The scene keeps a reference.")
        .def("setBackcolor",
             [](PySceneWrapper& self, uint16_t color) {
                 self.scene->setBackcolor(color);
             },
             py::arg("color"),
             "Set the RGB565 clear colour.")
        .def("setClearBuffer",
             [](PySceneWrapper& self, bool clear) {
                 self.scene->setClearBuffer(clear);
             },
             py::arg("clear"))
        .def("addMesh",
             [](PySceneWrapper& self, const PyMeshWrapper& mesh, Material& material) {
                 add_owned_mesh(self, mesh.object, material);
             },
             py::arg("mesh"), py::arg("material"),
             py::keep_alive<1, 3>(),
             "Add a Mesh instance to the scene with a material.")
        .def("addMesh",
             [](PySceneWrapper& self,
                const std::vector<std::array<float, 3>>& vertices,
                Material& material,
                const std::vector<std::array<uint16_t, 3>>& indices,
                const std::vector<std::array<float, 3>>& normals,
                const std::vector<std::array<float, 2>>& uvs) {
                 PyMeshWrapper mesh(vertices, indices, normals, uvs);
                 add_owned_mesh(self, mesh.object, material);
             },
             py::arg("vertices"), py::arg("material"),
             py::arg("indices") = std::vector<std::array<uint16_t, 3>>{},
             py::arg("normals") = std::vector<std::array<float, 3>>{},
             py::arg("uvs") = std::vector<std::array<float, 2>>{},
             py::keep_alive<1, 3>(),
             R"pbdoc(
Add a mesh directly from Python lists.

The triangle winding is counter-clockwise for front faces.  For example:

    scene.addMesh(
        [(0, 120, 0), (120, -120, 0), (-120, -120, 0)],
        material,
    )

Pass ``indices`` to share vertices and ``normals`` (one per vertex) for
smooth shading.  The scene keeps the material alive.
)pbdoc")
        .def("render",
             [](PySceneWrapper& self) {
                 Camera* camera = self.scene->getCamera();
                 if (camera == nullptr) {
                     throw std::runtime_error(
                         "Scene has no camera; call setCamera() before render()");
                 }
                 // The camera API has no back-reference to the Scene, so keep
                 // the projection tied to the actual output width even if the
                 // caller changes FOV after setCamera().
                 camera->setFOV(camera->fov, self.width);
                 {
                     // Rendering does not touch Python objects. Releasing the
                     // GIL lets a GUI thread stay responsive and lets the tile
                     // pool use every requested CPU participant.
                     py::gil_scoped_release release;
                     self.scene->render();
                 }
             })
        .def("get_framebuffer",
             [](const PySceneWrapper& self) {
                 const size_t bytes = self.colorBuf.size() * sizeof(uint16_t);
                 return py::bytes(
                     reinterpret_cast<const char*>(self.colorBuf.data()), bytes);
             },
             "Return width*height RGB565 pixels as little-endian bytes.")
        .def("get_framebuffer_rgb888",
             [](const PySceneWrapper& self) {
                 const size_t pixels = self.colorBuf.size();
                 std::vector<uint8_t> output(
                  checked_product(pixels, 3, "framebuffer dimensions"));
                 {
                     py::gil_scoped_release release;
                     convertRGB565ToRGB888(self.colorBuf.data(), output.data(), pixels);
                 }
                 return py::bytes(reinterpret_cast<const char*>(output.data()),
                                  output.size());
             },
             "Return the current frame as packed RGB888 bytes (3 BPP).")
        .def("get_framebuffer_rgba8888",
             [](const PySceneWrapper& self) {
                 const size_t pixels = self.colorBuf.size();
                 std::vector<uint32_t> output(pixels);
                 {
                     py::gil_scoped_release release;
                     convertRGB565ToRGBA8888(self.colorBuf.data(), output.data(), pixels);
                 }
                 return py::bytes(reinterpret_cast<const char*>(output.data()),
                                  output.size() * sizeof(uint32_t));
             },
             "Return the current frame as opaque RGBA8888 bytes (4 BPP).")
        .def("clear_meshes",
             [](PySceneWrapper& self) {
                 self.scene->getObjects().clear();
                 self.ownedObjects.clear();
             },
             R"pbdoc(
Remove every mesh added with :meth:`addMesh`.

Useful when rebuilding a dynamic scene each frame: dropping the objects also
releases their meshes.  Sprites, camera, lights and the material references
kept alive through ``addMesh`` are unaffected.
)pbdoc")
        .def("add_sprite",
             [](PySceneWrapper& self, int color, int width, int height,
                int x, int y, int alpha, int z_order) {
                 if (width <= 0 || height <= 0) {
                     throw py::value_error("sprite width and height must be positive");
                 }
                 auto sprite = std::make_unique<PySprite>(z_order);
                 sprite->width = width;
                 sprite->height = height;
                 sprite->useSolid(color, alpha);
                 sprite->sprite.x = x;
                 sprite->sprite.y = y;
                 sprite->resolve();
                 return py::cast(add_owned_sprite(self, std::move(sprite)),
                                 py::return_value_policy::reference);
             },
             py::arg("color"), py::arg("width"), py::arg("height"),
             py::arg("x") = 0, py::arg("y") = 0,
             py::arg("alpha") = 255, py::arg("z_order") = 0,
             R"pbdoc(
Add a solid-colour screen-space rectangle and return its :class:`Sprite`.

    hud = scene.add_sprite(pyjet3d.rgb565(0, 0, 0), 200, 40, 8, 8, alpha=120)

The rectangle is drawn at the end of :meth:`render`, on top of all geometry.
)pbdoc")
        .def("add_texture_sprite",
             [](PySceneWrapper& self, const PyTexture& texture,
                int x, int y, int alpha, int z_order) {
                 auto sprite = std::make_unique<PySprite>(z_order);
                 sprite->useTextureMap(texture, alpha);
                 sprite->sprite.x = x;
                 sprite->sprite.y = y;
                 sprite->resolve();
                 return py::cast(add_owned_sprite(self, std::move(sprite)),
                                 py::return_value_policy::reference);
             },
             py::arg("texture"), py::arg("x") = 0, py::arg("y") = 0,
             py::arg("alpha") = 255, py::arg("z_order") = 0,
             "Add a texture blit and return its :class:`Sprite` (pixels are copied).")
        .def("add_framebuffer_sprite",
             [](PySceneWrapper& self, int x, int y, int alpha, int z_order) {
                 auto sprite = std::make_unique<PySprite>(z_order);
                 sprite->useRawTexture(self.width, self.height,
                                       self.colorBuf.data(), alpha);
                 sprite->sprite.x = x;
                 sprite->sprite.y = y;
                 sprite->resolve();
                 return py::cast(add_owned_sprite(self, std::move(sprite)),
                                 py::return_value_policy::reference);
             },
             py::arg("x") = 0, py::arg("y") = 0,
             py::arg("alpha") = 255, py::arg("z_order") = -1000,
             R"pbdoc(
Add a sprite that mirrors the framebuffer itself.

Use it for transitions, letterboxing, "echo" effects or to display the last
rendered frame scaled or mirrored.  The visible pixels are the framebuffer
contents *before* the sprite pass; call :meth:`render` again to advance it.
)pbdoc")
        .def("remove_sprite",
             [](PySceneWrapper& self, PySprite& sprite) {
                 if (!sprite.registered) return false;
                 std::vector<Sprite2D*>& sprites =
                     self.scene->getSprites();
                 sprites.erase(
                     std::remove(sprites.begin(), sprites.end(), sprite.raw()),
                     sprites.end());
                 for (auto& box : self.ownedSprites) {
                     PySprite& owned = **box;
                     if (&owned == &sprite) {
                         owned.registered = false;
                         owned.sprite.enabled = false;
                         break;
                     }
                 }
                 sprite.registered = false;
                 sprite.sprite.enabled = false;
                 return true;
             },
             py::arg("sprite"),
             "Detach a sprite from the scene; it is freed when Python drops it.")
        .def_property_readonly("sprite_count",
             [](const PySceneWrapper& self) {
                 return self.scene->getSprites().size();
             },
             "Number of sprites currently registered with the scene.")
        .def("get_pixel",
             [](const PySceneWrapper& self, int x, int y) {
                 if (x < 0 || y < 0 || x >= self.width || y >= self.height) {
                     throw py::index_error("pixel coordinate out of range");
                 }
                 return self.colorBuf[
                     static_cast<size_t>(y) * static_cast<size_t>(self.width) +
                     static_cast<size_t>(x)];
             },
             py::arg("x"), py::arg("y"))
        .def("get_statistics",
             [](PySceneWrapper& self) {
                 int objects = 0;
                 int triangles = 0;
                 int vertices = 0;
                 self.scene->getStatistics(objects, triangles, vertices);
                 return std::make_tuple(objects, triangles, vertices);
             },
             "Return (object_count, triangle_count, vertex_count).");
}
