// Orthographic C++17 CPU renderer for smooth 3D molecular orbital isosurfaces
// (Surface Nets + Taubin non-shrinking smoothing + CYLview Pearl ball-and-stick).
// Compile on macOS arm64:
//   clang++ -O3 -std=c++17 -fPIC -shared orbital_surface_engine.cpp -o orbital_surface_engine_darwin_arm64.dylib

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

struct Vec3 {
    float x = 0.f, y = 0.f, z = 0.f;
    Vec3 operator+(const Vec3& o) const { return {x + o.x, y + o.y, z + o.z}; }
    Vec3 operator-(const Vec3& o) const { return {x - o.x, y - o.y, z - o.z}; }
    Vec3 operator*(float s) const { return {x * s, y * s, z * s}; }
    float dot(const Vec3& o) const { return x * o.x + y * o.y + z * o.z; }
    Vec3 cross(const Vec3& o) const {
        return {y * o.z - z * o.y, z * o.x - x * o.z, x * o.y - y * o.x};
    }
    float len2() const { return x * x + y * y + z * z; }
    Vec3 unit() const {
        float l2 = len2();
        if (l2 < 1.e-18f) return {0.f, 0.f, 1.f};
        return (*this) * (1.f / std::sqrt(l2));
    }
};

struct Vertex {
    Vec3 pos;
    Vec3 normal;
};

struct Tri {
    int a, b, c;
    int sign; // +1 or -1
};

struct MolPixel {
    float z = -1.e10f;
    Vec3 col = {255.f, 255.f, 255.f};
};

struct OrbPixel {
    float z1 = -1.e10f;
    Vec3 col1 = {0.f, 0.f, 0.f};
    int sign1 = 0;
    float ndv1 = 1.f;
    float z2 = -1.e10f;
    Vec3 col2 = {0.f, 0.f, 0.f};
    int sign2 = 0;
    float ndv2 = 1.f;
};

static inline Vec3 clamp_rgb(Vec3 c) {
    return {
        std::clamp(c.x, 0.f, 255.f),
        std::clamp(c.y, 0.f, 255.f),
        std::clamp(c.z, 0.f, 255.f),
    };
}

// Soft key, cool bounce, rim darken & specular highlight matching CYLview Pearl style
static Vec3 shade_molecule(Vec3 base_col, Vec3 n) {
    Vec3 key_dir = Vec3{-0.40f, 0.54f, 0.74f}.unit();
    Vec3 fill_dir = Vec3{0.72f, -0.32f, 0.52f}.unit();
    Vec3 half_dir = Vec3{-0.22f, 0.30f, 0.928f}.unit();

    float diff_key = std::max(0.f, n.dot(key_dir));
    float diff_fill = std::max(0.f, n.dot(fill_dir));
    float spec = std::max(0.f, n.dot(half_dir));
    float spec2 = spec * spec;
    float spec4 = spec2 * spec2;
    float spec16 = spec4 * spec4;
    float spec32 = spec16 * spec16;

    float rim = 1.f - std::max(0.f, n.z);
    float light = (0.54f + 0.52f * diff_key + 0.17f * diff_fill) * (1.f - 0.32f * rim * rim);
    Vec3 shaded = base_col * light + Vec3{1.f, 1.f, 1.f} * (102.f * spec32) + Vec3{12.f, 16.f, 22.f} * (diff_fill * rim);
    return clamp_rgb(shaded);
}

// Smooth glossy lobe shading with subtle Fresnel rim so phases pop cleanly on white or dark BG
static Vec3 shade_lobe(Vec3 base_col, Vec3 n) {
    if (n.z < 0.f) n = n * -1.f;
    Vec3 key_dir = Vec3{-0.38f, 0.55f, 0.74f}.unit();
    Vec3 fill_dir = Vec3{0.62f, -0.38f, 0.60f}.unit();
    Vec3 half_dir = Vec3{-0.20f, 0.30f, 0.933f}.unit();

    float key = std::max(0.f, n.dot(key_dir));
    float fill = std::max(0.f, n.dot(fill_dir));
    float sp = std::max(0.f, n.dot(half_dir));
    float sp2 = sp * sp;
    float sp4 = sp2 * sp2;
    float sp16 = sp4 * sp4;
    float sp24 = sp16 * sp4 * sp4;

    float fresnel = 1.f - std::max(0.f, n.z);
    float f2 = fresnel * fresnel;

    // Slight brightening on grazing edges gives clean publication contour without dark muddy rims
    Vec3 shaded = base_col * (0.48f + 0.48f * key + 0.16f * fill)
                + Vec3{255.f, 255.f, 255.f} * (0.28f * sp24)
                + base_col * (0.12f * f2)
                + Vec3{245.f, 248.f, 255.f} * (0.08f * f2 * fresnel);
    return clamp_rgb(shaded);
}

static void render_molecule_geometry(
    std::vector<MolPixel>& pixels,
    int w,
    int h,
    const std::vector<Vec3>& proj_pos,
    const float* atoms,
    int na,
    const int* bonds,
    int nb,
    float scale
) {
    auto atom_col = [&](int i) -> Vec3 {
        const float* a = atoms + 7 * i;
        return {a[4], a[5], a[6]};
    };
    auto draw_capsule = [&](Vec3 a, Vec3 b, float r, Vec3 c1, Vec3 c2) {
        if (!(r > 0.f)) return;
        Vec3 d = b - a;
        float dxy2 = std::max(1.e-8f, d.x * d.x + d.y * d.y);
        int x0 = std::max(0, static_cast<int>(std::floor(std::min(a.x, b.x) - r - 1.f)));
        int x1 = std::min(w - 1, static_cast<int>(std::ceil(std::max(a.x, b.x) + r + 1.f)));
        int y0 = std::max(0, static_cast<int>(std::floor(std::min(a.y, b.y) - r - 1.f)));
        int y1 = std::min(h - 1, static_cast<int>(std::ceil(std::max(a.y, b.y) + r + 1.f)));
        float inv_r = 1.f / r;
        float r2 = r * r;
        for (int y = y0; y <= y1; ++y) {
            for (int x = x0; x <= x1; ++x) {
                float t = std::clamp(((x - a.x) * d.x + (y - a.y) * d.y) / dxy2, 0.f, 1.f);
                Vec3 p = a + d * t;
                float dx = static_cast<float>(x) - p.x;
                float dy = p.y - static_cast<float>(y);
                float z2 = r2 - dx * dx - dy * dy;
                if (z2 < 0.f) continue;
                float z = std::sqrt(z2);
                float z_hit = p.z + z;
                MolPixel& px = pixels[y * w + x];
                if (z_hit > px.z) {
                    Vec3 c = (t < 0.5f) ? c1 : c2;
                    px = {z_hit, shade_molecule(c, Vec3{dx, dy, z} * inv_r)};
                }
            }
        }
    };

    // Draw atoms (note atom[3] is world radius in Å)
    for (int i = 0; i < na; ++i) {
        float rad_px = atoms[7 * i + 3] * scale;
        draw_capsule(proj_pos[i], proj_pos[i], rad_px, atom_col(i), atom_col(i));
    }

    // Metallic silver-grey covalent sticks with multi-order (single/double/triple) support
    float base_bond_rad = 0.135f * scale;
    const Vec3 metallic_silver{194.f, 200.f, 208.f};
    for (int k = 0; k < nb; ++k) {
        int i = bonds[3 * k];
        int j = bonds[3 * k + 1];
        int order = std::clamp(bonds[3 * k + 2], 1, 3);
        if (i < 0 || j < 0 || i >= na || j >= na) continue;
        Vec3 c1 = atom_col(i) * 0.18f + metallic_silver * 0.82f;
        Vec3 c2 = atom_col(j) * 0.18f + metallic_silver * 0.82f;
        Vec3 a = proj_pos[i];
        Vec3 b = proj_pos[j];
        if (order == 1) {
            draw_capsule(a, b, base_bond_rad, c1, c2);
        } else {
            float rad = base_bond_rad * (order == 2 ? 0.62f : 0.48f);
            Vec3 d = b - a;
            Vec3 perp = Vec3{-d.y, d.x, 0.f}.unit() * (2.35f * rad);
            for (int q = 0; q < order; ++q) {
                Vec3 off = perp * (static_cast<float>(q) - 0.5f * static_cast<float>(order - 1));
                draw_capsule(a + off, b + off, rad, c1, c2);
            }
        }
    }

    // Crisp subtle silhouette / depth-jump outline for atoms & bonds
    std::vector<Vec3> outlined(w * h);
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            int idx = y * w + x;
            const MolPixel& p = pixels[idx];
            outlined[idx] = p.col;
            if (p.z < -1.e9f) continue;
            float max_dz = 0.f;
            bool bg_neighbor = false;
            const int dx_off[4] = {-1, 1, 0, 0};
            const int dy_off[4] = {0, 0, -1, 1};
            for (int d = 0; d < 4; ++d) {
                int nx = x + dx_off[d];
                int ny = y + dy_off[d];
                if (nx < 0 || nx >= w || ny < 0 || ny >= h) {
                    bg_neighbor = true;
                    continue;
                }
                const MolPixel& nb_px = pixels[ny * w + nx];
                if (nb_px.z < -1.e9f) {
                    bg_neighbor = true;
                } else {
                    max_dz = std::max(max_dz, nb_px.z - p.z);
                }
            }
            if (bg_neighbor || max_dz > 0.32f * scale) {
                outlined[idx] = p.col * 0.64f + Vec3{24.f, 30.f, 40.f} * 0.36f;
            }
        }
    }
    for (int idx = 0; idx < w * h; ++idx) {
        pixels[idx].col = outlined[idx];
    }
}

static void laplacian_smooth_pass(
    std::vector<Vec3>& pos,
    const std::vector<std::vector<int>>& adj,
    float lambda
) {
    std::vector<Vec3> next = pos;
    for (size_t i = 0; i < pos.size(); ++i) {
        const auto& nbrs = adj[i];
        if (nbrs.empty()) continue;
        Vec3 avg{0.f, 0.f, 0.f};
        for (int n : nbrs) avg = avg + pos[n];
        avg = avg * (1.f / static_cast<float>(nbrs.size()));
        next[i] = pos[i] + (avg - pos[i]) * lambda;
    }
    pos.swap(next);
}

} // namespace

struct OrbMesh {
    std::vector<Vertex> vertices;
    std::vector<Tri> tris;
};

extern "C" AUTOCHEMY_EXPORT OrbMesh* extract_isosurface(
    const float* grid,
    int nx,
    int ny,
    int nz,
    const float* origin3,
    const float* axes9,
    float iso,
    int smooth_iters
) {
    if (!grid || !origin3 || !axes9 || nx < 2 || ny < 2 || nz < 2 || !(iso > 0.f)) {
        return nullptr;
    }
    int64_t total = static_cast<int64_t>(nx) * static_cast<int64_t>(ny) * static_cast<int64_t>(nz);
    if (total <= 0 || total > 64000000LL) {
        return nullptr;
    }

    auto* mesh = new OrbMesh();
    try {
        Vec3 origin{origin3[0], origin3[1], origin3[2]};
        Vec3 vx{axes9[0], axes9[1], axes9[2]};
        Vec3 vy{axes9[3], axes9[4], axes9[5]};
        Vec3 vz{axes9[6], axes9[7], axes9[8]};

        // Dual basis transform approximation for analytical gradient in voxel space
        float step_len[3] = {
            std::max(1.e-5f, std::sqrt(vx.len2())),
            std::max(1.e-5f, std::sqrt(vy.len2())),
            std::max(1.e-5f, std::sqrt(vz.len2()))
        };
        Vec3 ux = vx.unit();
        Vec3 uy = vy.unit();
        Vec3 uz = vz.unit();

        int sx = ny * nz;
        int sy = nz;
        int sz = 1;
        int strides[3] = {sx, sy, sz};

        std::vector<Vec3> raw_pos;
        std::vector<Vec3> raw_grad_norm;
        std::vector<int> ids(static_cast<size_t>(total), -1);

        for (int sign : {1, -1}) {
            std::fill(ids.begin(), ids.end(), -1);
            for (int x = 0; x < nx - 1; ++x) {
                for (int y = 0; y < ny - 1; ++y) {
                    for (int z = 0; z < nz - 1; ++z) {
                        int k = x * sx + y * sy + z * sz;
                        int mask = 0;
                        float f[8];
                        for (int j = 0; j < 8; ++j) {
                            int off = ((j & 1) ? sx : 0) + ((j & 2) ? sy : 0) + ((j & 4) ? sz : 0);
                            float val = grid[k + off];
                            if (!std::isfinite(val)) val = 0.f;
                            f[j] = sign * val - iso;
                            if (f[j] > 0.f) mask |= (1 << j);
                        }
                        if (mask == 0 || mask == 255) continue;

                        float sum[3] = {0.f, 0.f, 0.f};
                        float grad[3] = {0.f, 0.f, 0.f};
                        int count = 0;
                        for (int axis = 0; axis < 3; ++axis) {
                            int bit = 1 << axis;
                            for (int j = 0; j < 8; ++j) {
                                if (j & bit) continue;
                                float a = f[j];
                                float b = f[j | bit];
                                // Outward direction: where f decreases (from + to -)
                                grad[axis] += (a - b) / step_len[axis];
                                if ((a > 0.f) == (b > 0.f)) continue;
                                float t = a / (a - b);
                                ++count;
                                for (int d = 0; d < 3; ++d) {
                                    sum[d] += static_cast<float>((j >> d) & 1);
                                }
                                sum[axis] += t;
                            }
                        }
                        if (count == 0) continue;
                        if (raw_pos.size() >= 3000000U) {
                            delete mesh;
                            return nullptr;
                        }

                        int vid = static_cast<int>(raw_pos.size());
                        ids[k] = vid;
                        float fx = static_cast<float>(x) + sum[0] / static_cast<float>(count);
                        float fy = static_cast<float>(y) + sum[1] / static_cast<float>(count);
                        float fz = static_cast<float>(z) + sum[2] / static_cast<float>(count);
                        Vec3 p_world = origin + vx * fx + vy * fy + vz * fz;
                        Vec3 n_out = (ux * grad[0] + uy * grad[1] + uz * grad[2]).unit();
                        raw_pos.push_back(p_world);
                        raw_grad_norm.push_back(n_out);

                        int xyz[3] = {x, y, z};
                        for (int t = 0; t < 3; ++t) {
                            int u = (t + 1) % 3;
                            int v = (t + 2) % 3;
                            if (xyz[u] == 0 || xyz[v] == 0) continue;
                            if ((f[0] > 0.f) == (f[1 << t] > 0.f)) continue;
                            int a = ids[k - strides[u]];
                            int b = ids[k - strides[u] - strides[v]];
                            int c = ids[k - strides[v]];
                            if (std::min({a, b, c}) < 0) continue;

                            auto add_tri = [&](int i0, int i1, int i2) {
                                Vec3 e1 = raw_pos[i1] - raw_pos[i0];
                                Vec3 e2 = raw_pos[i2] - raw_pos[i0];
                                Vec3 fn = e1.cross(e2);
                                Vec3 avg_g = (raw_grad_norm[i0] + raw_grad_norm[i1] + raw_grad_norm[i2]);
                                if (fn.dot(avg_g) < 0.f) {
                                    mesh->tris.push_back({i0, i2, i1, sign});
                                } else {
                                    mesh->tris.push_back({i0, i1, i2, sign});
                                }
                            };
                            add_tri(vid, a, b);
                            add_tri(vid, b, c);
                        }
                    }
                }
            }
        }

        if (mesh->tris.empty() || raw_pos.empty()) {
            delete mesh;
            return nullptr;
        }

        // Taubin non-shrinking Laplacian smoothing + smooth area-weighted vertex normals
        int nv = static_cast<int>(raw_pos.size());
        if (smooth_iters > 0) {
            std::vector<std::vector<int>> adj(nv);
            for (const Tri& tr : mesh->tris) {
                adj[tr.a].push_back(tr.b);
                adj[tr.a].push_back(tr.c);
                adj[tr.b].push_back(tr.a);
                adj[tr.b].push_back(tr.c);
                adj[tr.c].push_back(tr.a);
                adj[tr.c].push_back(tr.b);
            }
            for (auto& lst : adj) {
                std::sort(lst.begin(), lst.end());
                lst.erase(std::unique(lst.begin(), lst.end()), lst.end());
            }
            int iters = std::clamp(smooth_iters, 0, 8);
            for (int it = 0; it < iters; ++it) {
                laplacian_smooth_pass(raw_pos, adj, 0.45f);
                laplacian_smooth_pass(raw_pos, adj, -0.32f);
            }
        }

        std::vector<Vec3> accum_norm(nv, Vec3{0.f, 0.f, 0.f});
        for (const Tri& tr : mesh->tris) {
            Vec3 e1 = raw_pos[tr.b] - raw_pos[tr.a];
            Vec3 e2 = raw_pos[tr.c] - raw_pos[tr.a];
            Vec3 fn = e1.cross(e2);
            accum_norm[tr.a] = accum_norm[tr.a] + fn;
            accum_norm[tr.b] = accum_norm[tr.b] + fn;
            accum_norm[tr.c] = accum_norm[tr.c] + fn;
        }

        mesh->vertices.resize(nv);
        for (int i = 0; i < nv; ++i) {
            Vec3 n = accum_norm[i].len2() > 1.e-18f ? accum_norm[i].unit() : raw_grad_norm[i];
            if (n.dot(raw_grad_norm[i]) < 0.f) n = n * -1.f;
            mesh->vertices[i] = {raw_pos[i], n};
        }
        return mesh;
    } catch (...) {
        delete mesh;
        return nullptr;
    }
}

extern "C" AUTOCHEMY_EXPORT void drop_isosurface(OrbMesh* mesh) {
    delete mesh;
}

extern "C" AUTOCHEMY_EXPORT int render_orbital_scene(
    const OrbMesh* mesh,
    const float* atoms,
    int na,
    const int* bonds,
    int nb,
    const float* rot9,
    const float* center3,
    float scale,
    int w,
    int h,
    float alpha,
    const float* pos_rgb3,
    const float* neg_rgb3,
    const float* bg_rgb3,
    int transparent_bg,
    uint8_t* out_rgba
) {
    if (!rot9 || !center3 || !pos_rgb3 || !neg_rgb3 || !bg_rgb3 || !out_rgba) return 0;
    if (w < 1 || h < 1 || w > 16000 || h > 16000 || static_cast<int64_t>(w) * h > 100000000LL) return 0;
    if (na < 0 || nb < 0 || (na > 0 && !atoms) || (nb > 0 && !bonds)) return 0;
    if (!(scale > 0.f) || !std::isfinite(scale)) return 0;

    try {
        float a_orb = std::clamp(alpha, 0.02f, 1.0f);
        Vec3 cx{center3[0], center3[1], center3[2]};
        auto rotate = [&](Vec3 a) -> Vec3 {
            return {
                rot9[0] * a.x + rot9[1] * a.y + rot9[2] * a.z,
                rot9[3] * a.x + rot9[4] * a.y + rot9[5] * a.z,
                rot9[6] * a.x + rot9[7] * a.y + rot9[8] * a.z,
            };
        };
        auto project = [&](Vec3 a) -> Vec3 {
            Vec3 p = rotate(a - cx) * scale;
            return {w * 0.5f + p.x, h * 0.5f - p.y, p.z};
        };

        std::vector<MolPixel> mol_px(static_cast<size_t>(w) * h);
        std::vector<Vec3> atom_proj(na);
        for (int i = 0; i < na; ++i) {
            const float* a = atoms + 7 * i;
            if (!std::isfinite(a[0]) || !std::isfinite(a[1]) || !std::isfinite(a[2])) return 0;
            atom_proj[i] = project({a[0], a[1], a[2]});
        }
        render_molecule_geometry(mol_px, w, h, atom_proj, atoms, na, bonds, nb, scale);

        std::vector<OrbPixel> orb_px(static_cast<size_t>(w) * h);
        if (mesh && !mesh->vertices.empty() && !mesh->tris.empty()) {
            std::vector<Vertex> pv;
            pv.reserve(mesh->vertices.size());
            for (const Vertex& v : mesh->vertices) {
                pv.push_back({project(v.pos), rotate(v.normal).unit()});
            }

            Vec3 col_pos{pos_rgb3[0], pos_rgb3[1], pos_rgb3[2]};
            Vec3 col_neg{neg_rgb3[0], neg_rgb3[1], neg_rgb3[2]};

            for (const Tri& tr : mesh->tris) {
                const Vertex& va = pv[tr.a];
                const Vertex& vb = pv[tr.b];
                const Vertex& vc = pv[tr.c];
                Vec3 pa = va.pos;
                Vec3 u = vb.pos - pa;
                Vec3 v = vc.pos - pa;
                float det = u.x * v.y - u.y * v.x;
                if (std::fabs(det) < 1.e-7f) continue;
                float inv = 1.f / det;

                int x0 = std::max(0, static_cast<int>(std::floor(std::min({pa.x, vb.pos.x, vc.pos.x}))));
                int x1 = std::min(w - 1, static_cast<int>(std::ceil(std::max({pa.x, vb.pos.x, vc.pos.x}))));
                int y0 = std::max(0, static_cast<int>(std::floor(std::min({pa.y, vb.pos.y, vc.pos.y}))));
                int y1 = std::min(h - 1, static_cast<int>(std::ceil(std::max({pa.y, vb.pos.y, vc.pos.y}))));
                Vec3 base = (tr.sign > 0) ? col_pos : col_neg;

                for (int y = y0; y <= y1; ++y) {
                    float dy = static_cast<float>(y) - pa.y;
                    for (int x = x0; x <= x1; ++x) {
                        float dx = static_cast<float>(x) - pa.x;
                        float s = (dx * v.y - dy * v.x) * inv;
                        float t = (dy * u.x - dx * u.y) * inv;
                        if (s < -1.e-4f || t < -1.e-4f || s + t > 1.0002f) continue;

                        float z = pa.z + s * u.z + t * v.z;
                        int idx = y * w + x;
                        // Hidden behind opaque molecule atom/bond
                        if (z <= mol_px[idx].z) continue;

                        OrbPixel& op = orb_px[idx];
                        if (z <= op.z2) continue;

                        float w0 = std::max(0.f, 1.f - s - t);
                        Vec3 n = (va.normal * w0 + vb.normal * s + vc.normal * t).unit();
                        float ndv = std::clamp(std::fabs(n.z), 0.f, 1.f);
                        Vec3 sc = shade_lobe(base, n);

                        if (z > op.z1) {
                            // Demote previous front surface only if it is an opposite-sign or deeper separate lobe
                            if (op.sign1 != 0 && (op.sign1 != tr.sign || (op.z1 - z) < -3.f)) {
                                op.z2 = op.z1;
                                op.col2 = op.col1;
                                op.sign2 = op.sign1;
                                op.ndv2 = op.ndv1;
                            }
                            op.z1 = z;
                            op.col1 = sc;
                            op.sign1 = tr.sign;
                            op.ndv1 = ndv;
                        } else if (z > op.z2 && tr.sign != op.sign1) {
                            op.z2 = z;
                            op.col2 = sc;
                            op.sign2 = tr.sign;
                            op.ndv2 = ndv;
                        }
                    }
                }
            }
        }

        auto fresnel_alpha = [a_orb](float ndv, float mult) -> float {
            float rim = 1.f - std::clamp(ndv, 0.f, 1.f);
            return std::clamp(a_orb * mult * (0.56f + 0.44f * std::pow(rim, 1.6f)), 0.02f, 0.96f);
        };

        Vec3 bg{bg_rgb3[0], bg_rgb3[1], bg_rgb3[2]};
        size_t n_px = static_cast<size_t>(w) * h;
        for (size_t idx = 0; idx < n_px; ++idx) {
            bool has_mol = (mol_px[idx].z > -1.e9f);
            bool has_o1 = (orb_px[idx].sign1 != 0);
            bool has_o2 = (orb_px[idx].sign2 != 0);
            float a1 = has_o1 ? fresnel_alpha(orb_px[idx].ndv1, 1.0f) : 0.f;
            float a2 = has_o2 ? fresnel_alpha(orb_px[idx].ndv2, 0.55f) : 0.f;

            Vec3 rgb = has_mol ? mol_px[idx].col : bg;
            float out_a = 1.f;

            if (transparent_bg) {
                if (!has_mol && !has_o1 && !has_o2) {
                    out_rgba[4 * idx + 0] = 0;
                    out_rgba[4 * idx + 1] = 0;
                    out_rgba[4 * idx + 2] = 0;
                    out_rgba[4 * idx + 3] = 0;
                    continue;
                }
                if (has_mol) {
                    rgb = mol_px[idx].col;
                    if (has_o2) rgb = rgb * (1.f - a2 * 0.85f) + orb_px[idx].col2 * (a2 * 0.85f);
                    if (has_o1) rgb = rgb * (1.f - a1) + orb_px[idx].col1 * a1;
                    out_a = 1.f;
                } else {
                    if (has_o2 && has_o1) {
                        float comb_a = a1 + a2 * (1.f - a1);
                        rgb = (orb_px[idx].col1 * a1 + orb_px[idx].col2 * (a2 * (1.f - a1))) * (1.f / std::max(1.e-5f, comb_a));
                        out_a = comb_a;
                    } else {
                        rgb = orb_px[idx].col1;
                        out_a = a1;
                    }
                }
            } else {
                if (has_o2) {
                    rgb = rgb * (1.f - a2) + orb_px[idx].col2 * a2;
                }
                if (has_o1) {
                    rgb = rgb * (1.f - a1) + orb_px[idx].col1 * a1;
                }
            }

            rgb = clamp_rgb(rgb);
            out_rgba[4 * idx + 0] = static_cast<uint8_t>(std::lround(rgb.x));
            out_rgba[4 * idx + 1] = static_cast<uint8_t>(std::lround(rgb.y));
            out_rgba[4 * idx + 2] = static_cast<uint8_t>(std::lround(rgb.z));
            out_rgba[4 * idx + 3] = static_cast<uint8_t>(std::lround(std::clamp(out_a * 255.f, 0.f, 255.f)));
        }
        return 1;
    } catch (...) {
        return 0;
    }
}
