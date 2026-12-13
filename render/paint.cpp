#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

struct Point { float x, y, z; };
struct Pixel { uint8_t r, g, b; };
struct Triangle { Point a, b, c; Pixel color; uint8_t material; };
static_assert(sizeof(Triangle) == 40 && sizeof(Pixel) == 3);

uint8_t channel(float value) {
    return static_cast<uint8_t>(std::clamp(value, 0.f, 255.f));
}

Pixel add(Pixel color, float r, float g, float b) {
    return {channel(color.r+r), channel(color.g+g), channel(color.b+b)};
}

float repeat(float value, float period) {
    return value - std::floor(value/period)*period;
}

Pixel facade(Pixel color, float along, float height, uint8_t material) {
    const bool venue = material == 6;
    const float bay = repeat(along, venue ? 4.1f : 2.85f);
    const float floor = repeat(height, venue ? 3.2f : 2.85f);
    const float windowEnd = venue ? 3.f : 1.65f;
    if (bay > .64f && bay < windowEnd && floor > .62f && floor < 1.67f) {
        return {channel(color.r*.40f+5), channel(color.g*.55f+13), channel(color.b*.60f+22)};
    }
    if (bay > .49f && bay < windowEnd+.12f && floor > .42f && floor < .63f) {
        return add(color, 15, 15, 11);
    }
    if (floor < .18f) return add(color, -11, -9, -6);
    return color;
}

struct Projection {
    int width, height, worldWidth, worldHeight;
    float scale, directionX, directionY;
    Point project(Point p) const {
        const float x = p.x - worldWidth * .5f;
        const float y = p.y - worldHeight * .5f;
        const float front = directionX * x + directionY * y;
        const float elevation = p.z - 18;
        return {width * .5f + scale * (directionY*x - directionX*y),
                height * .5f + scale * (.5f*front - .8660254f*elevation),
                .8660254f*front + .5f*elevation};
    }
};

struct Raster {
    Projection view;
    std::vector<Pixel> image, texture, venue;
    std::vector<float> depth;
    std::vector<uint8_t> materials;
    int venueX = 0, venueY = 0;
    static constexpr int venueWidth = 240, venueHeight = 220;

    explicit Raster(Projection p)
        : view(p), image(p.width*p.height, Pixel{0,0,0}),
          texture(p.worldWidth*p.worldHeight), depth(p.width*p.height, -100000.f),
          materials(p.width*p.height) {}

    void draw(const Triangle &triangle) {
        const Point a = view.project(triangle.a);
        const Point b = view.project(triangle.b);
        const Point c = view.project(triangle.c);
        const float ux = b.x-a.x, uy = b.y-a.y, vx = c.x-a.x, vy = c.y-a.y;
        const float determinant = ux*vy - uy*vx;
        if (std::abs(determinant) < .001f) return;
        const float oneOver = 1.f / determinant;
        const float stepU = vy*oneOver, stepV = -uy*oneOver;
        const int x0 = std::max(0, static_cast<int>(std::floor(std::min({a.x,b.x,c.x}))));
        const int x1 = std::min(view.width-1, static_cast<int>(std::ceil(std::max({a.x,b.x,c.x}))));
        const int y0 = std::max(0, static_cast<int>(std::floor(std::min({a.y,b.y,c.y}))));
        const int y1 = std::min(view.height-1, static_cast<int>(std::ceil(std::max({a.y,b.y,c.y}))));
        const auto [wa, wb, wc, color, kind] = triangle;
        const bool intersectsEdge = kind > 1 && (
            std::min({wa.x,wb.x,wc.x}) < 0 || std::max({wa.x,wb.x,wc.x}) > view.worldWidth
            || std::min({wa.y,wb.y,wc.y}) < 0 || std::max({wa.y,wb.y,wc.y}) > view.worldHeight);
        const float wz1 = wb.z-wa.z, wz2 = wc.z-wa.z;
        const float slope = std::abs(wb.x-wa.x)+std::abs(wc.x-wa.x)
                          - std::abs(wb.y-wa.y)-std::abs(wc.y-wa.y);
        for (int y = y0; y <= y1; ++y) {
            const float dx = x0+.5f-a.x, dy = y+.5f-a.y;
            float u = (dx*vy-dy*vx)*oneOver, v = (ux*dy-uy*dx)*oneOver;
            for (int x = x0; x <= x1; ++x, u += stepU, v += stepV) {
                if (u < -.0002f || v < -.0002f || u+v > 1.0002f) continue;
                if (intersectsEdge) {
                    const float mx = wa.x + u*(wb.x-wa.x) + v*(wc.x-wa.x);
                    const float my = wa.y + u*(wb.y-wa.y) + v*(wc.y-wa.y);
                    if (mx < 0 || mx > view.worldWidth || my < 0 || my > view.worldHeight) continue;
                }
                const float z = a.z + u*(b.z-a.z) + v*(c.z-a.z);
                const auto i = y*view.width + x;
                if (z <= depth[i]) continue;
                depth[i] = z;
                materials[i] = kind;
                if (kind == 1) {
                    const float mx = wa.x + u*(wb.x-wa.x) + v*(wc.x-wa.x);
                    const float my = wa.y + u*(wb.y-wa.y) + v*(wc.y-wa.y);
                    const auto sx = std::clamp(static_cast<int>(mx), 0, view.worldWidth-1);
                    const auto sy = std::clamp(view.worldHeight-1-static_cast<int>(my), 0, view.worldHeight-1);
                    image[i] = texture[sy*view.worldWidth+sx];
                } else if (kind == 3 || kind == 6) {
                    const float wallX = slope > 0.f
                        ? wa.x + u*(wb.x-wa.x) + v*(wc.x-wa.x)
                        : wa.y + u*(wb.y-wa.y) + v*(wc.y-wa.y);
                    image[i] = facade(color, wallX, wa.z + u*wz1 + v*wz2, kind);
                } else if (kind == 5 && !venue.empty()) {
                    const float mx = wa.x + u*(wb.x-wa.x) + v*(wc.x-wa.x);
                    const float my = wa.y + u*(wb.y-wa.y) + v*(wc.y-wa.y);
                    const int sx = std::clamp(static_cast<int>((mx-venueX)*2), 0, venueWidth-1);
                    const int sy = std::clamp(venueHeight-1-static_cast<int>((my-venueY)*2),
                                              0, venueHeight-1);
                    const Pixel sample = venue[sy*venueWidth+sx];
                    const int light = (sample.r + sample.g + sample.b)/3;
                    const int contrast = std::clamp((light-126)/11*9, -33, 75);
                    image[i] = add(color, contrast-4, contrast+3, contrast+12);
                } else if (kind == 7) {
                    const float mx = wa.x + u*(wb.x-wa.x) + v*(wc.x-wa.x);
                    const float my = wa.y + u*(wb.y-wa.y) + v*(wc.y-wa.y);
                    const float row = repeat(mx*.71f + my*.71f, 1.1f);
                    const float tile = row < .28f ? -6.f : 3.f;
                    image[i] = add(color, tile, tile, tile);
                } else {
                    image[i] = color;
                }
            }
        }
    }

    void ink() {
        for (int y = 1; y < view.height-1; ++y) {
            for (int x = 1; x < view.width-1; ++x) {
                const auto i = y*view.width+x;
                const auto material = materials[i];
                const float z = depth[i];
                if (material == 1) {
                    if (materials[i-view.width] > 1 && depth[i-view.width] > z+1.25f) {
                        image[i] = add(image[i], -15, -12, -9);
                    }
                    continue;
                }
                if (material == 0) continue;
                const float edge = std::max({z-depth[i-1], z-depth[i+1],
                                             z-depth[i-view.width], z-depth[i+view.width]});
                if (edge < 1.45f) continue;
                auto &p = image[i];
                const float factor = material == 4 ? .78f : .72f;
                p = {static_cast<uint8_t>(p.r*factor), static_cast<uint8_t>(p.g*factor),
                     static_cast<uint8_t>(p.b*factor)};
            }
        }
    }
};

template <typename T>
void readGrid(const std::filesystem::path &path, std::vector<T> &values) {
    std::ifstream input(path, std::ios::binary);
    input.read(reinterpret_cast<char *>(values.data()),
               static_cast<std::streamsize>(values.size()*sizeof(T)));
    if (!input) throw std::runtime_error("Cannot read " + path.string());
}

int main(int argc, char **argv) {
    try {
        if (argc != 9) throw std::runtime_error("Usage: paint input output worldWidth worldHeight scale azimuth venueX venueY");
        const std::filesystem::path folder(argv[1]);
        const std::string prefix(argv[2]);
        const int worldWidth = std::stoi(argv[3]), worldHeight = std::stoi(argv[4]);
        const float scale = std::stof(argv[5]), angle = std::stof(argv[6])*.01745329252f;
        const float east = std::sin(angle), north = std::cos(angle);
        const int width = static_cast<int>(std::ceil((std::abs(north)*worldWidth
                        + std::abs(east)*worldHeight)*scale)) + 36;
        const int height = static_cast<int>(std::ceil((std::abs(east)*worldWidth
                         + std::abs(north)*worldHeight)*.5f*scale)) + 240;
        Raster raster({width, height, worldWidth, worldHeight, scale, east, north});
        readGrid(folder / "ground.rgb", raster.texture);
        raster.venueX = std::stoi(argv[7]);
        raster.venueY = std::stoi(argv[8]);
        if (std::filesystem::exists(folder / "venue.rgb")) {
            raster.venue.resize(Raster::venueWidth*Raster::venueHeight);
            readGrid(folder / "venue.rgb", raster.venue);
        }
        std::vector<float> elevation(worldWidth*worldHeight);
        readGrid(folder / "terrain.f32", elevation);
        const auto vertex = [&](int x, int y) -> Point {
            const int row = std::max(0, worldHeight-1-y);
            const int col = std::min(x, worldWidth-1);
            return {static_cast<float>(x), static_cast<float>(y), elevation[row*worldWidth+col]};
        };
        // Fine enough to follow local terrain while leaving colour on its metre grid.
        constexpr int interval = 6;
        for (int y = 0; y < worldHeight; y += interval) {
            for (int x = 0; x < worldWidth; x += interval) {
                const int nextX = std::min(x+interval, worldWidth);
                const int nextY = std::min(y+interval, worldHeight);
                const Point a = vertex(x,y), b = vertex(nextX,y);
                const Point c = vertex(nextX,nextY), d = vertex(x,nextY);
                raster.draw({a,b,c,{},1});
                raster.draw({a,c,d,{},1});
            }
        }
        std::ifstream objects(folder / "objects.bin", std::ios::binary);
        if (!objects) throw std::runtime_error("Cannot open objects.bin");
        Triangle triangle{};
        while (objects.read(reinterpret_cast<char *>(&triangle), sizeof(triangle))) {
            raster.draw(triangle);
        }
        if (!objects.eof() || objects.gcount()) throw std::runtime_error("Incomplete object triangle");
        raster.ink();
        std::ofstream picture(prefix+".ppm", std::ios::binary);
        std::ofstream mask(prefix+".pgm", std::ios::binary);
        picture << "P6\n" << width << " " << height << "\n255\n";
        mask << "P5\n" << width << " " << height << "\n255\n";
        picture.write(reinterpret_cast<const char *>(raster.image.data()), raster.image.size()*sizeof(Pixel));
        mask.write(reinterpret_cast<const char *>(raster.materials.data()), raster.materials.size());
        if (!picture || !mask) throw std::runtime_error("Cannot write render output");
        std::cout << width << " " << height << "\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << "\n";
        return 1;
    }
}
