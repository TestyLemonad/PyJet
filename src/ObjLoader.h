#pragma once
#include "Object.hpp"
#include "Material.hpp"
#include <cstdio>
#include <cstring>
#include <cmath>
#include <array>
#include <map>
#include <string>
#include <vector>
#include <algorithm>

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-function"

namespace Loader
{
// Scoped to namespace Loader so the class `Renderer` (a member of namespace
// `Renderer`) doesn't leak into the global namespace, which on MSVC would
// make `Renderer::Object` ambiguous (C2872) in any TU including this header.
using namespace Renderer;
    [[maybe_unused]] static Texture* LoadRawBMP(const char *fileName) {
        FILE *file = fopen(fileName, "rb");
        if (!file)
        {
            printf("Error: Unable to open file %s\n", fileName);
            return nullptr;
        }

        // Make sure the file is large enough to even possibly be a BMP
        fseek(file, 0, SEEK_END);
        long fileSize = ftell(file);
        if (fileSize < 54)
        {
            printf("Error: File is too small to be a BMP\n");
            fclose(file);
            return nullptr;
        }
        fseek(file, 0, SEEK_SET);

        // Read the header
        uint8_t header[54];
        if (fread(header, sizeof(uint8_t), 54, file) != 54)
        {
            printf("Error: Unable to read the BMP header\n");
            fclose(file);
            return nullptr;
        }

        // Make sure that it's a 16-bit image
        if (header[28] != 16)
        {
            printf("Error: Only 16-bit BMP images are supported\n");
            fclose(file);
            return nullptr;
        }

        // Extract image dimensions
        const int width = header[18] | (header[19] << 8);
        const int height = header[22] | (header[23] << 8);
        if (width <= 0 || height <= 0)
        {
            printf("Error: BMP has invalid dimensions\n");
            fclose(file);
            return nullptr;
        }

        // Read the image data
        const size_t pixels = static_cast<size_t>(width) * static_cast<size_t>(height);
        uint16_t *data = new uint16_t[pixels];
        if (fread(data, sizeof(uint16_t), pixels, file) != pixels)
        {
            printf("Error: BMP pixel data is truncated\n");
            delete[] data;
            fclose(file);
            return nullptr;
        }

        auto texture = new Texture(width, height, data, false, 0, false, TextureAddressMode::WRAP);

        // Close the file
        fclose(file);
        return texture;
    }

    static void LoadMtlData(const char *fileData, std::vector<Material*> *materialLibrary, std::vector<Texture*> *textureLibrary) {
        const char *line = fileData;
        Material *currentMaterial = nullptr;

        while (*line)
        {
            if (line[0] == 'n' && line[1] == 'e')
            {
                char materialName[256];
                if (sscanf(line, "newmtl %255s", materialName) == 1)
                {
                    currentMaterial = new Material();
                    currentMaterial->name = strdup(materialName);  // Use strdup to allocate memory for the name
                    materialLibrary->push_back(currentMaterial);
                    printf("Loaded material %s\n",
                           currentMaterial->name ? currentMaterial->name : "(unnamed)");
                }
                // A malformed "ne..." line is ignored; aborting here used to
                // discard every material that followed it.
            }
            else if (currentMaterial != nullptr) // Ensure currentMaterial is not null before assigning properties
            {
                if (line[0] == 'K' && line[1] == 'd')
                {
                    float r=1, g=1, b=1;
                    sscanf(line, "Kd %f %f %f", &r, &g, &b);
                    r=std::clamp(r,0.f,1.f);g=std::clamp(g,0.f,1.f);b=std::clamp(b,0.f,1.f);
                    uint8_t rInt = static_cast<uint8_t>(r * 255);
                    uint8_t gInt = static_cast<uint8_t>(g * 255);
                    uint8_t bInt = static_cast<uint8_t>(b * 255);
                    currentMaterial->color = (rInt >> 3) << 11 | (gInt >> 2) << 5 | (bInt >> 3);
                }
                else if (line[0] == 'd')
                {
                    float alpha=1;
                    sscanf(line, "d %f", &alpha);
                    alpha=std::clamp(alpha,0.f,1.f);
                    currentMaterial->alpha = static_cast<uint8_t>(alpha * 255);
                }
                else if (std::strncmp(line,"map_Kd ",7)==0)
                {
                    // Names may contain spaces. Unresolved maps retain the
                    // material colour instead of creating a null pixel texture.
                    char textureName[256]={};
                    if (sscanf(line,"map_Kd %255[^\r\n]",textureName)==1 && textureLibrary) {
                        for(auto* texture : *textureLibrary) {
                            if(texture && texture->name && std::strcmp(texture->name,textureName)==0) {
                                currentMaterial->diffuseMap=texture;
                                break;
                            }
                        }
                    }
                }
            }

            // Move to the next line
            while (*line && *line != '\n')
                line++;
            if (*line)
                line++;
        }
    }

    // `scale` is a runtime multiplier applied to every loaded vertex
    // position on top of the engine's internal FIXED_POINT_SCALE/8
    // baseline. Use it to enlarge content authored at "unit = 1 world
    // unit" so the renderer runs at a coarser world grid — useful at
    // high screen resolutions where each world unit is several pixels
    // and the renderer's integer rotation chain produces visible vertex
    // wobble. UVs and normals are not affected. Default 1.0f preserves
    // the historical behaviour.
    static Object *LoadFromObjData(const char *fileData, Material *defaultMaterial = nullptr, std::vector<Material*> *materialLibrary = nullptr, float scale = 1.0f)
    {
        Object *obj = new Object();
        const char *line = fileData;
        std::vector<float> tempVertices;
        std::vector<float> tempUVs;
        std::vector<float> tempNormals;
        std::map<std::array<int,4>,uint16_t> vertexLookup;
        int uniqueFaceCounter = 0; // key tail that isolates faces without normals
        Material *currentMaterial = defaultMaterial;

        const float SCALE = (FIXED_POINT_SCALE / 8) * scale;

        while (*line)
        {
            //Custom: "mr" for material reset - revert to default material
            if (line[0] == 'm' && line[1] == 'd')
            {
                currentMaterial = defaultMaterial;
            }
            //Custom: "mt <16-bit hex> <optional 0-255 alpha, default 255>" for material set
            else if (line[0] == 'm' && line[1] == 't' && line[2] == ' ')
            {
                // "mt <rgb565 hex> [alpha]". Previously a malformed line left
                // `color` uninitialised and still allocated a material from it.
                unsigned color = 0;
                unsigned alpha = 255;
                const int matched = sscanf(line, "mt %x %u", &color, &alpha);
                if (matched >= 1)
                {
                    if (alpha > 255u) alpha = 255u;
                    currentMaterial = new Material(static_cast<uint16_t>(color),
                                                  static_cast<uint8_t>(alpha));
                }
            }
            // "usemtl" handler
            else if (line[0] == 'u' && line[1] == 's')
            {
                char materialName[256];
                if (sscanf(line, "usemtl %255s", materialName) != 1)
                {
                    // Malformed/useless line: keep loading the rest of the file.
                }
                else if (materialLibrary == nullptr)
                {
                    printf("Warning: Material library not provided, ignoring material\n");
                }
                else 
                {
                    bool materialFound = false;
                    for (auto material : *materialLibrary)
                    {
                        if (material && material->name &&
                            strcmp(material->name, materialName) == 0)
                        {
                            currentMaterial = material;
                            materialFound = true;
                            break;
                        }
                    }
                    if (!materialFound)
                    {
                        printf("Warning: Material '%s' not found in the library\n", materialName);
                        printf("Available materials are:\n");
                        for (auto material : *materialLibrary)
                        {
                            printf("  %s\n",
                                   (material && material->name) ? material->name
                                                               : "(unnamed)");
                        }
                    }
                }
            }
            else if (line[0] == 'v' && line[1] == ' ')
            {
                float x, y, z;
                sscanf(line, "v %f %f %f", &x, &y, &z);
                tempVertices.push_back(x);
                tempVertices.push_back(y);
                tempVertices.push_back(z);
            }
            else if (line[0] == 'v' && line[1] == 't')
            {
                float u, v;
                sscanf(line, "vt %f %f", &u, &v);
                tempUVs.push_back(u);
                tempUVs.push_back(v);
            }
            else if (line[0] == 'v' && line[1] == 'n')
            {
                float x, y, z;
                sscanf(line, "vn %f %f %f", &x, &y, &z);
                tempNormals.push_back(x);
                tempNormals.push_back(y);
                tempNormals.push_back(z);
            }
            else if (line[0] == 'f' && (line[1] == ' ' || line[1] == '\t'))
            {
                // Face corners may be written as "v", "v/vt", "v//vn" or
                // "v/vt/vn", and every index may be negative (relative to the
                // data seen so far). The previous parser only accepted
                // "v/vt/vn" with positive indices, silently dropping whole
                // meshes authored in any of the other common styles.
                struct FaceCorner { int v; int t; int n; bool hasT; bool hasN; };
                std::vector<FaceCorner> corners;
                const char* ptr = line + 1;

                const int vertexCount = static_cast<int>(tempVertices.size() / 3);
                const int uvCount     = static_cast<int>(tempUVs.size() / 2);
                const int normalCount = static_cast<int>(tempNormals.size() / 3);
                auto resolveIndex = [](int index, int count) {
                    if (index == 0) return 0;
                    return index < 0 ? count + index + 1 : index;
                };

                bool parsed = true;
                while (parsed)
                {
                    while (*ptr == ' ' || *ptr == '\t' || *ptr == '\r') ++ptr;
                    if (!*ptr || *ptr == '\n' || *ptr == '#') break;

                    const char* end = ptr;
                    while (*end && *end != ' ' && *end != '\t' && *end != '\n' && *end != '\r') ++end;
                    const std::string token(ptr, end);
                    ptr = end;

                    int v = 0, t = 0, n = 0;
                    int matched = sscanf(token.c_str(), "%d/%d/%d", &v, &t, &n);
                    bool hasT = matched >= 2;
                    bool hasN = matched >= 3;
                    if (matched < 2 && sscanf(token.c_str(), "%d//%d", &v, &n) == 2)
                    {
                        hasT = false; hasN = true;
                    }
                    else if (matched < 2 && sscanf(token.c_str(), "%d/%d", &v, &t) == 2)
                    {
                        hasT = true; hasN = false;
                    }
                    else if (matched < 2 && sscanf(token.c_str(), "%d", &v) != 1)
                    {
                        parsed = false;
                        break;
                    }

                    v = resolveIndex(v, vertexCount);
                    if (hasT) t = resolveIndex(t, uvCount);
                    if (hasN) n = resolveIndex(n, normalCount);
                    if (v < 1 || v > vertexCount ||
                        (hasT && (t < 1 || t > uvCount)) ||
                        (hasN && (n < 1 || n > normalCount)))
                    {
                        parsed = false;
                        break;
                    }
                    corners.push_back({v, t, n, hasT, hasN});
                }

                if (parsed && corners.size() >= 3)
                {
                    // A face without authored normals gets its own copy of the
                    // corners so that the computed flat normal cannot leak into
                    // a neighbouring face through a shared vertex.
                    const bool needsNormals =
                        std::any_of(corners.begin(), corners.end(),
                                    [](const FaceCorner& c) { return !c.hasN; });
                    const int uniqueFace = needsNormals ? ++uniqueFaceCounter : 0;

                    std::vector<uint16_t> face;
                    face.reserve(corners.size());
                    bool valid = true;
                    for (const FaceCorner& c : corners)
                    {
                        const std::array<int, 4> key{c.v, c.hasT ? c.t : 0,
                                                     c.hasN ? c.n : 0, uniqueFace};
                        auto found = vertexLookup.find(key);
                        if (found != vertexLookup.end())
                        {
                            face.push_back(found->second);
                            continue;
                        }
                        if (obj->vertices.size() >= 65536) { valid = false; break; }

                        Object::Vertex vert;
                        vert.position = {
                            (int32_t)(tempVertices[(c.v - 1) * 3]     * SCALE),
                            (int32_t)(tempVertices[(c.v - 1) * 3 + 1] * SCALE),
                            (int32_t)(tempVertices[(c.v - 1) * 3 + 2] * SCALE)
                        };
                        if (c.hasT)
                        {
                            vert.uv = {
                                (int32_t)(tempUVs[(c.t - 1) * 2]     * FIXED_POINT_SCALE),
                                (int32_t)(tempUVs[(c.t - 1) * 2 + 1] * FIXED_POINT_SCALE)
                            };
                        }
                        // Lighting needs per-vertex normals in fixed-point with
                        // magnitude FIXED_POINT_SCALE. Without this assignment
                        // every imported model lit only by ambient (Lambert's
                        // dot product is always 0 for a zero-length normal),
                        // which is why ship faces never changed colour with
                        // orientation regardless of how the directional light
                        // was configured.
                        if (c.hasN)
                        {
                            vert.normal = {
                                (int32_t)(tempNormals[(c.n - 1) * 3]     * FIXED_POINT_SCALE),
                                (int32_t)(tempNormals[(c.n - 1) * 3 + 1] * FIXED_POINT_SCALE),
                                (int32_t)(tempNormals[(c.n - 1) * 3 + 2] * FIXED_POINT_SCALE)
                            };
                        }
                        const uint16_t index = static_cast<uint16_t>(obj->vertices.size());
                        obj->addVertex(vert);
                        vertexLookup.emplace(key, index);
                        face.push_back(index);
                    }

                    if (valid)
                    {
                        // Fill in a face normal for corners that arrived without
                        // one (only the still-zero normals are touched).
                        auto assignMissingNormals = [&](uint16_t a, uint16_t b, uint16_t c) {
                            Object::Vertex& va = obj->vertices[a];
                            Object::Vertex& vb = obj->vertices[b];
                            Object::Vertex& vc = obj->vertices[c];
                            const bool aMissing = !va.normal.x && !va.normal.y && !va.normal.z;
                            const bool bMissing = !vb.normal.x && !vb.normal.y && !vb.normal.z;
                            const bool cMissing = !vc.normal.x && !vc.normal.y && !vc.normal.z;
                            if (!aMissing && !bMissing && !cMissing) return;
                            const int64_t ux = (int64_t)vb.position.x - va.position.x;
                            const int64_t uy = (int64_t)vb.position.y - va.position.y;
                            const int64_t uz = (int64_t)vb.position.z - va.position.z;
                            const int64_t wx = (int64_t)vc.position.x - va.position.x;
                            const int64_t wy = (int64_t)vc.position.y - va.position.y;
                            const int64_t wz = (int64_t)vc.position.z - va.position.z;
                            const double nx = (double)uy * wz - (double)uz * wy;
                            const double ny = (double)uz * wx - (double)ux * wz;
                            const double nz = (double)ux * wy - (double)uy * wx;
                            const double magnitude = std::sqrt(nx * nx + ny * ny + nz * nz);
                            if (!(magnitude > 0.0)) return;
                            const double scaleToUnit = (double)FIXED_POINT_SCALE / magnitude;
                            const Vector3 normal((int32_t)std::llround(nx * scaleToUnit),
                                                 (int32_t)std::llround(ny * scaleToUnit),
                                                 (int32_t)std::llround(nz * scaleToUnit));
                            if (aMissing) va.normal = normal;
                            if (bMissing) vb.normal = normal;
                            if (cMissing) vc.normal = normal;
                        };

                        for (size_t i = 1; i + 1 < face.size(); ++i)
                        {
                            obj->addTriangle(face[0], face[i], face[i + 1], currentMaterial);
                            if (needsNormals)
                                assignMissingNormals(face[0], face[i], face[i + 1]);
                        }
                    }
                }
            }

            // Advance to next line
            while (*line && *line != '\n')
                line++;
            if (*line)
                line++;
        }

        obj->calculateBoundingBox();

        return obj;
    }

    [[maybe_unused]] static Object *LoadFromObjFile(char *filename, Material *defaultMaterial = nullptr, float scale = 1.0f) {
        FILE *file = fopen(filename, "rb");
        if (!file) {
            return nullptr;
        }

        fseek(file, 0, SEEK_END);
        const long fileSize = ftell(file);
        fseek(file, 0, SEEK_SET);
        if (fileSize <= 0)
        {
            fclose(file);
            return nullptr;
        }

        char *fileData = new char[fileSize + 1];
        const size_t read = fread(fileData, 1, (size_t)fileSize, file);
        fileData[read] = 0;

        fclose(file);

        Object *obj = LoadFromObjData(fileData, defaultMaterial, nullptr, scale);
        delete[] fileData;

        return obj;
    }
}

#pragma GCC diagnostic pop