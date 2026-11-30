#include "Material.hpp"
#include "Shader.hpp"

namespace Renderer {

Material::Material(uint16_t color, Texture* diffuseMap, Shader* shader, bool emissive, uint8_t alpha, uint8_t diffuse, uint8_t specular)
    : color(color), diffuseMap(diffuseMap), shader(shader), emissive(emissive), alpha(alpha), diffuse(diffuse), specular(specular) {

}

Material::Material(uint16_t color, uint8_t alpha)
    : color(color), diffuseMap(nullptr), shader(nullptr), emissive(false), alpha(alpha), diffuse(255) {

}

namespace {
// Copy every field except embedding ownership.  `ownedDiffuseMap` is a
// unique-ownership pointer, so the copy keeps only the borrowed view.
void copyMaterialFields(Material& dst, const Material& src) {
    dst.color = src.color;
    dst.diffuseMap = src.diffuseMap;
    dst.shader = src.shader;
    dst.emissive = src.emissive;
    dst.alpha = src.alpha;
    dst.diffuse = src.diffuse;
    dst.specular = src.specular;
    dst.perspectiveCorrect = src.perspectiveCorrect;
    dst.specularExponent = src.specularExponent;
    dst.waterYBias = src.waterYBias;
    dst.waterReflectionMaxY = src.waterReflectionMaxY;
    dst.shadingMode = src.shadingMode;
    dst.name = src.name;
    dst.ownedDiffuseMap = nullptr;
}
} // namespace

Material::Material(const Material& other) {
    copyMaterialFields(*this, other);
}

Material& Material::operator=(const Material& other) {
    if (this != &other) {
        delete ownedDiffuseMap;
        copyMaterialFields(*this, other);
    }
    return *this;
}

Material::~Material() {
    delete ownedDiffuseMap;
    ownedDiffuseMap = nullptr;
}

uint16_t Material::getColor(Vector2 uv) {
    return getColor(uv.x, uv.y);
}

uint16_t Material::getColor(int u, int v) {
    #if !TEXTURE_MAPPING
    return color;
    #endif

    if (diffuseMap) {
        return diffuseMap->getPixel(u, v);
    } else {
        return color;
    }
}

} // namespace Renderer
