// High-speed C++17 orthographic publication molecular renderer for AutoChemy.
// Supports generalized tapered capsules (single/double/triple, TS dashed, NCI dotted,
// dative arrowheads, haptic rods, dynamic tapered bonds), 3-light studio shading,
// analytic soft cast shadows, SSAO, crisp silhouette outlines, depth fog,
// depth-of-field focal blur, and faded spectator compositing.
//
// Build (macOS arm64):
//   clang++ -O3 -std=c++17 -fPIC -shared publication_engine.cpp -o publication_engine_darwin_arm64.dylib
// Build (Linux x86_64):
//   g++ -O3 -std=c++17 -fPIC -shared publication_engine.cpp -o publication_engine_linux_x86_64.so

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

#ifdef _WIN32
#define AUTOCHEMY_EXPORT __declspec(dllexport)
#else
#define AUTOCHEMY_EXPORT
#endif

namespace {

struct PixelG {
    float z = -1.0e9f;
    float nx = 0.0f;
    float ny = 0.0f;
    float nz = 1.0f;
    float r = 0.0f;
    float g = 0.0f;
    float b = 0.0f;
    int32_t prim_id = 0;
    uint8_t hit = 0;
};

struct Light {
    float lx, ly, lz;
    float intensity;
    float r, g, b;
    bool cast_shadow;
};

inline float clampf(float v, float lo, float hi) {
    return v < lo ? lo : (v > hi ? hi : v);
}

inline float smoothstep(float edge0, float edge1, float x) {
    float denom = edge1 - edge0;
    if (std::fabs(denom) < 1.0e-6f) {
        return x >= edge1 ? 1.0f : 0.0f;
    }
    float t = clampf((x - edge0) / denom, 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

void rasterize_sphere_g(
    std::vector<PixelG>& gbuf,
    int w,
    int h,
    const float* sp,
    int32_t prim_id
) {
    const float cx = sp[0];
    const float cy = sp[1];
    const float cz = sp[2];
    const float rad = sp[3];
    if (!(rad > 0.35f)) return;

    const float cr = sp[4];
    const float cg = sp[5];
    const float cb = sp[6];

    const int x0 = std::max(0, static_cast<int>(std::floor(cx - rad - 0.5f)));
    const int x1 = std::min(w - 1, static_cast<int>(std::ceil(cx + rad + 0.5f)));
    const int y0 = std::max(0, static_cast<int>(std::floor(cy - rad - 0.5f)));
    const int y1 = std::min(h - 1, static_cast<int>(std::ceil(cy + rad + 0.5f)));
    if (x1 < x0 || y1 < y0) return;

    const float r2 = rad * rad;
    const float inv_r = 1.0f / rad;

    for (int y = y0; y <= y1; ++y) {
        const float dy = cy - static_cast<float>(y);
        const float dy2 = dy * dy;
        PixelG* row = &gbuf[static_cast<size_t>(y) * w];
        for (int x = x0; x <= x1; ++x) {
            const float dx = static_cast<float>(x) - cx;
            const float z2 = r2 - dx * dx - dy2;
            if (z2 < 0.0f) continue;
            const float z_surf = std::sqrt(z2);
            const float depth = cz + z_surf;
            PixelG& px = row[x];
            if (depth > px.z) {
                px.z = depth;
                px.nx = dx * inv_r;
                px.ny = dy * inv_r;
                px.nz = z_surf * inv_r;
                px.r = cr;
                px.g = cg;
                px.b = cb;
                px.prim_id = prim_id;
                px.hit = 1;
            }
        }
    }
}

void rasterize_capsule_g(
    std::vector<PixelG>& gbuf,
    int w,
    int h,
    const float* cap,
    int32_t prim_id
) {
    const float ax = cap[0], ay = cap[1], az = cap[2], ra = cap[3];
    const float bx = cap[4], by = cap[5], bz = cap[6], rb = cap[7];
    const float max_r = std::max(ra, rb);
    if (!(max_r > 0.25f)) return;

    const float ra_col = cap[8], ga_col = cap[9], ba_col = cap[10];
    const float rb_col = cap[11], gb_col = cap[12], bb_col = cap[13];
    const bool solid_col = cap[14] > 0.5f;

    const float vx = bx - ax;
    const float vy = by - ay;
    const float vz = bz - az;
    const float len2 = vx * vx + vy * vy;

    if (len2 < 1.0e-5f) {
        if (az >= bz && ra > 0.3f) {
            float tmp[8] = {ax, ay, az, ra, ra_col, ga_col, ba_col, cap[15]};
            rasterize_sphere_g(gbuf, w, h, tmp, prim_id);
        } else if (rb > 0.3f) {
            float tmp[8] = {bx, by, bz, rb, rb_col, gb_col, bb_col, cap[15]};
            rasterize_sphere_g(gbuf, w, h, tmp, prim_id);
        }
        return;
    }

    const float inv_len2 = 1.0f / len2;
    const int x0 = std::max(0, static_cast<int>(std::floor(std::min(ax, bx) - max_r - 0.5f)));
    const int x1 = std::min(w - 1, static_cast<int>(std::ceil(std::max(ax, bx) + max_r + 0.5f)));
    const int y0 = std::max(0, static_cast<int>(std::floor(std::min(ay, by) - max_r - 0.5f)));
    const int y1 = std::min(h - 1, static_cast<int>(std::ceil(std::max(ay, by) + max_r + 0.5f)));
    if (x1 < x0 || y1 < y0) return;

    for (int y = y0; y <= y1; ++y) {
        const float yf = static_cast<float>(y);
        PixelG* row = &gbuf[static_cast<size_t>(y) * w];
        for (int x = x0; x <= x1; ++x) {
            const float xf = static_cast<float>(x);
            const float t = clampf(((xf - ax) * vx + (yf - ay) * vy) * inv_len2, 0.0f, 1.0f);
            const float r = ra + t * (rb - ra);
            if (!(r > 0.15f)) continue;
            const float px_a = ax + t * vx;
            const float py_a = ay + t * vy;
            const float pz_a = az + t * vz;
            const float dx = xf - px_a;
            const float dy = py_a - yf;
            const float z2 = r * r - dx * dx - dy * dy;
            if (z2 < 0.0f) continue;

            const float z_surf = std::sqrt(z2);
            const float depth = pz_a + z_surf;
            PixelG& px = row[x];
            if (depth > px.z) {
                const float inv_r = 1.0f / r;
                px.z = depth;
                px.nx = dx * inv_r;
                px.ny = dy * inv_r;
                px.nz = z_surf * inv_r;
                if (solid_col) {
                    px.r = ra_col;
                    px.g = ga_col;
                    px.b = ba_col;
                } else {
                    const float blend = clampf((t - 0.48f) / 0.04f, 0.0f, 1.0f);
                    px.r = ra_col * (1.0f - blend) + rb_col * blend;
                    px.g = ga_col * (1.0f - blend) + gb_col * blend;
                    px.b = ba_col * (1.0f - blend) + bb_col * blend;
                }
                px.prim_id = prim_id;
                px.hit = 1;
            }
        }
    }
}

inline float compute_shadow_occlusion(
    float px, float py, float pz,
    float nx, float ny, float nz,
    int32_t prim_id,
    const Light& light,
    const std::vector<int>& main_sphere_ids,
    const float* spheres,
    float base_radius,
    float shadow_softness
) {
    const float bias = std::max(1.2f, 0.08f * base_radius);
    const float ox = px + nx * bias;
    const float oy = py - ny * bias;  // screen Y increases downward while normal +Y is upward
    const float oz = pz + nz * bias;

    // Light direction in screen space: +lx right, +ly up (so -ly in screen Y), +lz toward viewer
    const float lx = light.lx;
    const float ly_scr = -light.ly;
    const float lz = light.lz;

    float max_occ = 0.0f;
    const float soft_k = std::max(0.04f, shadow_softness * 0.14f);

    for (int idx : main_sphere_ids) {
        if (idx == prim_id) continue;
        const float* sp = spheres + static_cast<size_t>(idx) * 8;
        const float vx = sp[0] - ox;
        const float vy = sp[1] - oy;
        const float vz = sp[2] - oz;
        const float proj = vx * lx + vy * ly_scr + vz * lz;
        if (proj <= 0.25f) continue;

        const float d2 = vx * vx + vy * vy + vz * vz;
        const float perp2 = std::max(0.0f, d2 - proj * proj);
        const float rad = sp[3];
        const float penumbra = std::max(0.8f, soft_k * proj);
        const float max_reach = rad + penumbra;
        if (perp2 >= max_reach * max_reach) continue;

        const float d_perp = std::sqrt(perp2);
        const float occ = smoothstep(rad + penumbra, std::max(0.0f, rad - penumbra), d_perp);
        if (occ > max_occ) {
            max_occ = occ;
            if (max_occ > 0.995f) return 1.0f;
        }
    }
    return max_occ;
}

void shade_pass(
    const std::vector<PixelG>& gbuf,
    std::vector<float>& out_rgb,
    int w,
    int h,
    const std::vector<Light>& lights,
    const std::vector<int>& main_sphere_ids,
    const float* spheres,
    float ambient,
    float spec_strength,
    float spec_power,
    float rim_dark,
    float shadow_strength,
    float shadow_softness,
    float base_radius,
    bool do_shadows,
    bool is_faded_pass
) {
    for (int y = 0; y < h; ++y) {
        const float yf = static_cast<float>(y);
        const PixelG* grow = &gbuf[static_cast<size_t>(y) * w];
        float* crow = &out_rgb[static_cast<size_t>(y) * w * 3];
        for (int x = 0; x < w; ++x) {
            const PixelG& p = grow[x];
            if (!p.hit) continue;

            const float rim = 1.0f - std::max(0.0f, p.nz);
            const float rim_factor = 1.0f - rim_dark * rim * rim;

            float diff_r = ambient;
            float diff_g = ambient;
            float diff_b = ambient;
            float sp_r = 0.0f;
            float sp_g = 0.0f;
            float sp_b = 0.0f;

            for (const auto& l : lights) {
                const float ndotl = std::max(0.0f, p.nx * l.lx + p.ny * l.ly + p.nz * l.lz);
                if (ndotl <= 1.0e-5f) continue;

                float vis = 1.0f;
                if (do_shadows && !is_faded_pass && l.cast_shadow && shadow_strength > 1.0e-3f) {
                    const float occ = compute_shadow_occlusion(
                        static_cast<float>(x), yf, p.z,
                        p.nx, p.ny, p.nz,
                        p.prim_id, l, main_sphere_ids, spheres,
                        base_radius, shadow_softness
                    );
                    vis = 1.0f - shadow_strength * occ;
                }

                const float w_diff = l.intensity * ndotl * vis;
                diff_r += w_diff * l.r;
                diff_g += w_diff * l.g;
                diff_b += w_diff * l.b;

                if (spec_strength > 1.0e-4f) {
                    // Half-vector with view = (0, 0, 1)
                    float hx = l.lx;
                    float hy = l.ly;
                    float hz = l.lz + 1.0f;
                    const float hlen = std::sqrt(hx * hx + hy * hy + hz * hz);
                    if (hlen > 1.0e-5f) {
                        const float ndoth = std::max(0.0f, (p.nx * hx + p.ny * hy + p.nz * hz) / hlen);
                        if (ndoth > 0.05f) {
                            const float spec = std::pow(ndoth, spec_power) * spec_strength * (l.intensity / 0.58f) * vis;
                            sp_r += 255.0f * spec * l.r;
                            sp_g += 255.0f * spec * l.g;
                            sp_b += 255.0f * spec * l.b;
                        }
                    }
                }
            }

            float* dst = crow + x * 3;
            dst[0] = clampf(p.r * diff_r * rim_factor + sp_r, 0.0f, 255.0f);
            dst[1] = clampf(p.g * diff_g * rim_factor + sp_g, 0.0f, 255.0f);
            dst[2] = clampf(p.b * diff_b * rim_factor + sp_b, 0.0f, 255.0f);
        }
    }
}

}  // namespace

extern "C" AUTOCHEMY_EXPORT int render_scene_cpp(
    const float* spheres,
    int n_spheres,
    const float* capsules,
    int n_capsules,
    const float* lights_raw,
    int n_lights,
    const float* params,
    int w,
    int h,
    uint8_t* out_rgba
) {
    if (w < 1 || h < 1 || w > 8192 || h > 8192 || !params || !out_rgba) {
        return 0;
    }

    const float ambient = params[0];
    const float spec_strength = params[1];
    const float spec_power = std::max(1.0f, params[2]);
    const float rim_dark = params[3];
    const float ao_strength = params[4];
    const float outline_strength = params[5];
    const float outline_width = params[6];
    const float shadow_strength = params[7];
    const float shadow_softness = params[8];
    const float fog_density = params[9];
    const float fog_start_z = params[10];
    const float dof_strength = params[11];
    const float focus_z = params[12];
    const float spectator_opacity = clampf(params[13], 0.05f, 0.95f);
    const float base_radius = std::max(1.5f, params[14]);
    const bool transparent_bg = params[15] > 0.5f;
    const float bg_r = params[16], bg_g = params[17], bg_b = params[18];
    const float out_r = params[19], out_g = params[20], out_b = params[21];
    const bool quick = params[22] > 0.5f;

    std::vector<Light> lights;
    for (int i = 0; i < n_lights && i < 3; ++i) {
        const float* l = lights_raw + i * 8;
        if (l[3] <= 1.0e-4f) continue;
        float len = std::sqrt(l[0] * l[0] + l[1] * l[1] + l[2] * l[2]);
        if (len < 1.0e-5f) continue;
        lights.push_back({
            l[0] / len, l[1] / len, l[2] / len,
            l[3],
            l[4] / 255.0f, l[5] / 255.0f, l[6] / 255.0f,
            l[7] > 0.5f
        });
    }
    if (lights.empty()) {
        lights.push_back({-0.40f, 0.52f, 0.75f, 0.52f, 1.0f, 1.0f, 1.0f, false});
    }

    const size_t npix = static_cast<size_t>(w) * h;
    std::vector<PixelG> g1(npix);
    std::vector<PixelG> g2(npix);
    std::vector<int> main_sphere_ids;
    main_sphere_ids.reserve(std::max(0, n_spheres));
    bool has_faded = false;

    for (int i = 0; i < n_spheres; ++i) {
        const float* sp = spheres + static_cast<size_t>(i) * 8;
        if (sp[7] > 0.5f) {
            has_faded = true;
            rasterize_sphere_g(g2, w, h, sp, i + 1);
        } else {
            main_sphere_ids.push_back(i);
            rasterize_sphere_g(g1, w, h, sp, i + 1);
        }
    }

    for (int k = 0; k < n_capsules; ++k) {
        const float* cap = capsules + static_cast<size_t>(k) * 16;
        if (cap[15] > 0.5f) {
            has_faded = true;
            rasterize_capsule_g(g2, w, h, cap, -(k + 1));
        } else {
            rasterize_capsule_g(g1, w, h, cap, -(k + 1));
        }
    }

    std::vector<float> c1(npix * 3, 0.0f);
    shade_pass(
        g1, c1, w, h, lights, main_sphere_ids, spheres,
        ambient, spec_strength, spec_power, rim_dark,
        shadow_strength, shadow_softness, base_radius,
        !quick, false
    );

    // Depth-buffer SSAO on Pass 1
    if (!quick && ao_strength > 1.0e-3f) {
        const int r1 = std::max(2, std::min(16, static_cast<int>(std::round(0.48f * base_radius))));
        const int r2 = std::max(r1 + 2, std::min(30, static_cast<int>(std::round(1.15f * base_radius))));
        const int ox[8] = {1, -1, 0, 0, 1, -1, 1, -1};
        const int oy[8] = {0, 0, 1, -1, 1, 1, -1, -1};
        const float max_dz = std::max(2.0f, 2.8f * base_radius);
        const float norm_dz = std::max(1.5f, 1.45f * base_radius);

        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                const size_t idx = static_cast<size_t>(y) * w + x;
                if (!g1[idx].hit) continue;
                const float z = g1[idx].z;
                float occ = 0.0f;
                int samples = 0;
                for (int rad : {r1, r2}) {
                    for (int d = 0; d < 8; ++d) {
                        const int dx = static_cast<int>(std::round(ox[d] * rad / (ox[d] && oy[d] ? 1.414f : 1.0f)));
                        const int dy = static_cast<int>(std::round(oy[d] * rad / (ox[d] && oy[d] ? 1.414f : 1.0f)));
                        const int nx_p = x + dx;
                        const int ny_p = y + dy;
                        if (nx_p >= 0 && nx_p < w && ny_p >= 0 && ny_p < h) {
                            const PixelG& nbr = g1[static_cast<size_t>(ny_p) * w + nx_p];
                            if (nbr.hit) {
                                const float dz = nbr.z - z;
                                if (dz > 0.35f && dz < max_dz) {
                                    occ += std::min(1.0f, dz / norm_dz);
                                }
                            }
                        }
                        ++samples;
                    }
                }
                if (samples > 0) {
                    occ /= static_cast<float>(samples);
                    const float factor = 1.0f - clampf(ao_strength * 1.15f * occ, 0.0f, 0.68f);
                    c1[idx * 3 + 0] *= factor;
                    c1[idx * 3 + 1] *= factor;
                    c1[idx * 3 + 2] *= factor;
                }
            }
        }
    }

    // Crisp Silhouette & Depth-Jump Outlines on Pass 1
    if (outline_strength > 1.0e-3f) {
        const int pad = std::max(1, std::min(4, static_cast<int>(std::round(outline_width))));
        const float pad2 = (pad + 0.35f) * (pad + 0.35f);
        const float depth_thresh = std::max(2.0f, 0.42f * base_radius);
        const float o_alpha = std::min(1.0f, 0.92f * outline_strength);

        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                const size_t idx = static_cast<size_t>(y) * w + x;
                const PixelG& p = g1[idx];
                if (!p.hit) continue;

                bool ext_edge = false;
                float max_nbr_z = -1.0e9f;
                for (int dy = -pad; dy <= pad && !ext_edge; ++dy) {
                    for (int dx = -pad; dx <= pad; ++dx) {
                        if (dx == 0 && dy == 0) continue;
                        if (dx * dx + dy * dy > pad2) continue;
                        const int nx_p = x + dx;
                        const int ny_p = y + dy;
                        if (nx_p < 0 || nx_p >= w || ny_p < 0 || ny_p >= h) {
                            ext_edge = true;
                            break;
                        }
                        const PixelG& nbr = g1[static_cast<size_t>(ny_p) * w + nx_p];
                        if (!nbr.hit) {
                            ext_edge = true;
                            break;
                        }
                        if (std::abs(dx) <= 1 && std::abs(dy) <= 1) {
                            max_nbr_z = std::max(max_nbr_z, nbr.z);
                        }
                    }
                }
                const bool int_edge = (max_nbr_z - p.z) > depth_thresh;
                if (ext_edge || int_edge) {
                    c1[idx * 3 + 0] = c1[idx * 3 + 0] * (1.0f - o_alpha) + out_r * o_alpha;
                    c1[idx * 3 + 1] = c1[idx * 3 + 1] * (1.0f - o_alpha) + out_g * o_alpha;
                    c1[idx * 3 + 2] = c1[idx * 3 + 2] * (1.0f - o_alpha) + out_b * o_alpha;
                }
            }
        }
    }

    // Optional Depth Fog on Pass 1
    if (fog_density > 1.0e-3f) {
        const float fog_scale = 1.0f / std::max(1.0f, 2.8f * base_radius);
        for (size_t idx = 0; idx < npix; ++idx) {
            if (!g1[idx].hit) continue;
            const float dz = std::max(0.0f, (fog_start_z - g1[idx].z) * fog_scale);
            const float ff = 1.0f - std::exp(-fog_density * dz);
            if (!transparent_bg) {
                c1[idx * 3 + 0] = c1[idx * 3 + 0] * (1.0f - ff) + bg_r * ff;
                c1[idx * 3 + 1] = c1[idx * 3 + 1] * (1.0f - ff) + bg_g * ff;
                c1[idx * 3 + 2] = c1[idx * 3 + 2] * (1.0f - ff) + bg_b * ff;
            } else {
                c1[idx * 3 + 0] = c1[idx * 3 + 0] * (1.0f - 0.55f * ff) + bg_r * (0.55f * ff);
                c1[idx * 3 + 1] = c1[idx * 3 + 1] * (1.0f - 0.55f * ff) + bg_g * (0.55f * ff);
                c1[idx * 3 + 2] = c1[idx * 3 + 2] * (1.0f - 0.55f * ff) + bg_b * (0.55f * ff);
            }
        }
    }

    // Shade Pass 2 (Faded Spectators)
    std::vector<float> c2;
    if (has_faded) {
        c2.assign(npix * 3, 0.0f);
        shade_pass(
            g2, c2, w, h, lights, main_sphere_ids, spheres,
            ambient, spec_strength * 0.5f, spec_power, rim_dark * 0.5f,
            0.0f, 0.0f, base_radius, false, true
        );
    }

    // Composite into float RGBA buffer
    std::vector<float> rgba(npix * 4, 0.0f);
    std::vector<float> comp_z(npix, -1.0e9f);

    for (size_t idx = 0; idx < npix; ++idx) {
        const bool h1 = g1[idx].hit != 0;
        const bool h2 = has_faded && (g2[idx].hit != 0);

        float rr = bg_r, gg = bg_g, bb = bg_b, aa = transparent_bg ? 0.0f : 255.0f;
        float zz = -1.0e9f;

        if (h1) {
            rr = c1[idx * 3 + 0];
            gg = c1[idx * 3 + 1];
            bb = c1[idx * 3 + 2];
            aa = 255.0f;
            zz = g1[idx].z;
        }
        if (h2) {
            if (h1 && g2[idx].z > g1[idx].z) {
                rr = rr * (1.0f - spectator_opacity) + c2[idx * 3 + 0] * spectator_opacity;
                gg = gg * (1.0f - spectator_opacity) + c2[idx * 3 + 1] * spectator_opacity;
                bb = bb * (1.0f - spectator_opacity) + c2[idx * 3 + 2] * spectator_opacity;
                aa = 255.0f;
                zz = g2[idx].z;
            } else if (!h1) {
                if (transparent_bg) {
                    rr = c2[idx * 3 + 0];
                    gg = c2[idx * 3 + 1];
                    bb = c2[idx * 3 + 2];
                    aa = 255.0f * spectator_opacity;
                } else {
                    rr = bg_r * (1.0f - spectator_opacity) + c2[idx * 3 + 0] * spectator_opacity;
                    gg = bg_g * (1.0f - spectator_opacity) + c2[idx * 3 + 1] * spectator_opacity;
                    bb = bg_b * (1.0f - spectator_opacity) + c2[idx * 3 + 2] * spectator_opacity;
                    aa = 255.0f;
                }
                zz = g2[idx].z;
            }
        }
        rgba[idx * 4 + 0] = rr;
        rgba[idx * 4 + 1] = gg;
        rgba[idx * 4 + 2] = bb;
        rgba[idx * 4 + 3] = aa;
        comp_z[idx] = zz;
    }

    // Optional Depth-of-Field Focal Blur (preserves crisp foreground focal plane)
    if (!quick && dof_strength > 1.0e-3f) {
        const float dof_scale = 1.0f / std::max(1.0f, 3.0f * base_radius);
        const float max_blur = std::min(9.0f, std::max(2.0f, 0.55f * base_radius));
        const float kx[12] = {1.0f, 0.5f, -0.5f, -1.0f, -0.5f, 0.5f, 0.866f, 0.0f, -0.866f, -0.866f, 0.0f, 0.866f};
        const float ky[12] = {0.0f, 0.866f, 0.866f, 0.0f, -0.866f, -0.866f, 0.5f, 1.0f, 0.5f, -0.5f, -1.0f, -0.5f};

        std::vector<float> blurred = rgba;
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                const size_t idx = static_cast<size_t>(y) * w + x;
                const float z = comp_z[idx];
                if (z < -1.0e8f) continue;
                const float coc = clampf(std::fabs(z - focus_z) * dof_scale * dof_strength * 3.0f, 0.0f, max_blur);
                if (coc < 0.7f) continue;

                float sum_r = rgba[idx * 4 + 0];
                float sum_g = rgba[idx * 4 + 1];
                float sum_b = rgba[idx * 4 + 2];
                float sum_a = rgba[idx * 4 + 3];
                float w_sum = 1.0f;

                for (int ring : {1, 2}) {
                    const float rad = coc * (ring == 1 ? 0.55f : 1.0f);
                    for (int t = 0; t < 12; ++t) {
                        const int sx_p = clampf(static_cast<float>(x) + kx[t] * rad, 0.0f, static_cast<float>(w - 1));
                        const int sy_p = clampf(static_cast<float>(y) + ky[t] * rad, 0.0f, static_cast<float>(h - 1));
                        const size_t sidx = static_cast<size_t>(sy_p) * w + sx_p;
                        const float sz = comp_z[sidx];
                        // Avoid bleeding sharp in-focus foreground atoms into blurry background
                        if (sz > z + 0.6f * base_radius) {
                            const float scoc = clampf(std::fabs(sz - focus_z) * dof_scale * dof_strength * 3.0f, 0.0f, max_blur);
                            if (scoc < 0.7f) continue;
                        }
                        sum_r += rgba[sidx * 4 + 0];
                        sum_g += rgba[sidx * 4 + 1];
                        sum_b += rgba[sidx * 4 + 2];
                        sum_a += rgba[sidx * 4 + 3];
                        w_sum += 1.0f;
                    }
                }
                blurred[idx * 4 + 0] = sum_r / w_sum;
                blurred[idx * 4 + 1] = sum_g / w_sum;
                blurred[idx * 4 + 2] = sum_b / w_sum;
                blurred[idx * 4 + 3] = sum_a / w_sum;
            }
        }
        rgba.swap(blurred);
    }

    for (size_t i = 0; i < npix * 4; ++i) {
        out_rgba[i] = static_cast<uint8_t>(clampf(rgba[i], 0.0f, 255.0f));
    }
    return 1;
}
