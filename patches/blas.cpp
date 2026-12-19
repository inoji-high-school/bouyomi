// Accelerate and OpenBLAS share the same row-major SGEMM interface.
#ifdef __APPLE__
#define ACCELERATE_NEW_LAPACK
#include <Accelerate/Accelerate.h>
#else
#include <cblas.h>
#endif
#if defined(__aarch64__)
#include <arm_neon.h>
#endif
#include <algorithm>
#include <cmath>
#include <cstring>
#include <stdexcept>
#include "kernels.h"
#include "parallel.h"

namespace irodori {
namespace {

float half_value(uint16_t bits) {
    _Float16 h;
    std::memcpy(&h, &bits, sizeof h);
    return h;
}

void pack(const Source &w, Format format, Packed &p) {
    if (format == Format::F32 || format == Format::Q8_0) return plain_kernels().pack(w, format, p);
    if (format != Format::F16) throw std::logic_error("SGEMM requires precision f32");
    p.in = w.in;
    p.out = w.out;
    p.k = w.k;
    p.format = Format::F32;
    const int64_t count = w.in * w.out * w.k;
    p.reserve(count * sizeof(float));
    auto dst = reinterpret_cast<float *>(p.store.get());
    // Preserve the original conversion order within each Q8 block. The
    // existing pool shares both conversion and first-touch page allocation.
    constexpr int64_t chunk = 64 * 1024;
    static_assert(chunk % kQ8Block == 0);
    if (w.type == DType::Q8_0 && count % kQ8Block)
        throw std::logic_error("incomplete Q8 block");
    parallel_for((count + chunk - 1) / chunk, [&](int64_t index) {
        const int64_t begin = index * chunk;
        const int64_t end = std::min(count, begin + chunk);
        if (w.type == DType::Q8_0) {
            const auto blocks = static_cast<const Q8Block *>(w.data);
            for (int64_t b = begin / kQ8Block; b < end / kQ8Block; ++b) {
                const float scale = half_value(blocks[b].d);
                float *row = dst + b * kQ8Block;
#if defined(__aarch64__)
                // Round through binary16 exactly as in the scalar kernel.
                const auto unpack = [scale](int32x4_t q) {
                    const auto x = vmulq_n_f32(vcvtq_f32_s32(q), scale);
                    return vcvt_f32_f16(vcvt_f16_f32(x));
                };
                static_assert(kQ8Block % 8 == 0);
                for (int j = 0; j < kQ8Block; j += 8) {
                    const auto q = vmovl_s8(vld1_s8(blocks[b].q + j));
                    vst1q_f32(row + j, unpack(vmovl_s16(vget_low_s16(q))));
                    vst1q_f32(row + j + 4, unpack(vmovl_high_s16(q)));
                }
#else
                for (int j = 0; j < kQ8Block; ++j)
                    row[j] = static_cast<_Float16>(scale * blocks[b].q[j]);
#endif
            }
        } else {
            const auto src = static_cast<const uint16_t *>(w.data);
            for (int64_t i = begin; i < end; ++i) dst[i] = half_value(src[i]);
        }
    });
    p.values = dst;
}

// Each kernel tap acts on a contiguous range of input frames. Transposed
// convolution writes every stride-th output frame, directly via ldc.
void convolution(const float *x, int64_t t, const Packed &w, const float *bias,
                 int64_t dilation, int64_t stride, int64_t pad, float *y) {
    const auto weights = static_cast<const float *>(w.values);
    for (int64_t i = 0; i < t * stride; ++i)
        std::copy_n(bias, w.out, y + i * w.out);
    for (int64_t tap = 0; tap < w.k; ++tap) {
        const int64_t delta = dilation * tap - pad;
        const int64_t begin = std::max<int64_t>(0, (stride-1-delta)/stride);
        const int64_t end = std::min(t, (t*stride + stride-1-delta)/stride);
        if (end <= begin) continue;
        cblas_sgemm(CblasRowMajor, CblasNoTrans, CblasTrans,
                    end-begin, w.out, w.in, 1.f, x+begin*w.in, w.in,
                    weights + tap*w.out*w.in, w.in, 1.f,
                    y + (begin*stride+delta)*w.out, stride*w.out);
    }
}

void conv(const float *x, int64_t t, const Packed &w, const float *b, int64_t d, float *y) {
    if (w.format == Format::Q8_0) return plain_kernels().conv1d(x, t, w, b, d, y);
    convolution(x, t, w, b, -d, 1, -(w.k-1)*d/2, y);
}

// As in plain.cpp, modulate the shared input once, then use SGEMM for each projection.
void linear_group(const float *x, int64_t t, const LinearOut *outs, int n, const RmsModulate *mod, float *work) {
    if (n <= 0) return;
    std::vector<float> tmp;
    if (mod) {
        const int64_t in = outs[0].w->in;
        if (!work) {
            tmp.resize(t * in);
            work = tmp.data();
        }
        plain_kernels().rms_norm_modulate(x, t, in, mod->eps, mod->shift, mod->scale, work);
        x = work;
    }
    for (int i = 0; i < n; ++i) conv(x, t, *outs[i].w, outs[i].bias, 1, outs[i].y);
}

void transpose(const float *x, int64_t t, const Packed &w, const float *b, int64_t s, float *y) {
    convolution(x, t, w, b, 1, s, s/2, y);
}

// Split independent elements, preserving the plain kernels' arithmetic.
template <auto op>
void gate(float *x, const float *y, int64_t n) {
    constexpr int64_t chunk = 16384;
    const auto fn = plain_kernels().*op;
    parallel_for((n + chunk - 1) / chunk, [&](int64_t i) {
        const int64_t start = i * chunk;
        fn(x + start, y + start, std::min(chunk, n - start));
    });
}

void snake(const float *x, float *y, int64_t t, int64_t c, const float *a, const float *inv) {
    parallel_for((t+127)/128, [&](int64_t block) {
        const auto start = block*128;
        plain_kernels().snake(x+start*c, y+start*c, std::min<int64_t>(128,t-start), c, a, inv);
    });
}

void snake_conv(const float *x, int64_t t, const Snake &s, float *work, const Packed &w,
                const float *b, int64_t d, float *y) {
    snake(x, work, t, w.in, s.alpha, s.inv_alpha);
    conv(work, t, w, b, d, y);
}

void snake_transpose(const float *x, int64_t t, const Snake &s, float *work, const Packed &w,
                     const float *b, int64_t stride, float *y) {
    snake(x, work, t, w.in, s.alpha, s.inv_alpha);
    transpose(work, t, w, b, stride, y);
}

float *residual(float *x, int64_t t, const ResidualUnit *units, int n, float *work) {
    std::vector<float> h;
    for (int j = 0; j < n; ++j) {
        const auto &u = units[j];
        h.resize(t*u.conv1->out);
        if (u.spectrum) {
            snake(x, work, t, u.conv1->in, u.snake1.alpha, u.snake1.inv_alpha);
            plain_kernels().conv1d_spectral(work, t, u.spectrum, u.bias1, u.dilation, h.data());
        } else {
            snake_conv(x,t,u.snake1,work,*u.conv1,u.bias1,u.dilation,h.data());
        }
        // The first convolution has consumed work. It has the size of x.
        snake_conv(h.data(),t,u.snake2,h.data(),*u.conv2,u.bias2,1,work);
        for (int64_t i=0; i<t*u.conv2->out; ++i) x[i] += work[i];
    }
    return x;
}

// Keys and values for one head are far apart in the original tensor.
// Pack them once per head, including the speaker scale, and reuse across queries.
void attention(const float *q, int64_t rows, const KvSegment *segs, int n,
               int64_t heads, int64_t dim, float scale, float *y) {
    constexpr int channels = 64;
    if (dim != channels || rows < 8)
        return plain_kernels().attention(q, rows, segs, n, heads, dim, scale, y);
    int64_t count = 0;
    for (int s = 0; s < n; ++s) count += segs[s].len;
    const int64_t width = heads * channels;
    parallel_for(heads, [&](int64_t h) {
        std::vector<float> data(count * (2 * channels + 1));
        float *keys = data.data();
        float *values = keys + count * channels;
        float *weights = values + count * channels;
        int64_t pos = 0;
        for (int s = 0; s < n; ++s) {
            const auto &seg = segs[s];
            for (int64_t j = 0; j < seg.len; ++j, ++pos) {
                const auto at = j * width + h * channels;
                for (int i = 0; i < channels; ++i) {
                    keys[pos * channels + i] = seg.k[at + i] * seg.scale;
                    values[pos * channels + i] = seg.v[at + i] * seg.scale;
                }
            }
        }
        for (int64_t r = 0; r < rows; ++r) {
            const auto at = r * width + h * channels;
            float peak = -INFINITY;
            for (int64_t j = 0; j < count; ++j) {
                // Keep plain.cpp's eight running sums and reduction order.
                float a[8] = {};
                for (int i = 0; i < channels; i += 8)
                    for (int e = 0; e < 8; ++e)
                        a[e] += q[at + i + e] * keys[j * channels + i + e];
                const float d = ((a[0]+a[1])+(a[2]+a[3])) + ((a[4]+a[5])+(a[6]+a[7]));
                weights[j] = d * scale;
                peak = std::max(peak, weights[j]);
            }
            double sum = 0;
            for (int64_t j = 0; j < count; ++j)
                sum += (weights[j] = std::exp(weights[j] - peak));
            const float inv = (float) (1.0 / sum);
            float out[channels] = {};
            for (int64_t j = 0; j < count; ++j) {
                const float weight = weights[j] * inv;
                for (int i = 0; i < channels; ++i)
                    out[i] += weight * values[j * channels + i];
            }
            std::copy_n(out, channels, y + at);
        }
    });
}

Kernels make_blas_kernels() {
    auto k = plain_kernels();
#ifdef __APPLE__
    k.name = "accelerate";
#else
    k.name = "openblas";
#endif
    k.upsample = nullptr;
    k.direct_residual = true;
    k.attention = attention;
    k.pack = pack;
    k.conv1d = conv;
    k.linear_group = linear_group;
    k.conv_transpose = transpose;
    k.swiglu = gate<&Kernels::swiglu>;
    k.sigmoid_gate = gate<&Kernels::sigmoid_gate>;
    k.snake = snake;
    k.snake_conv1d = snake_conv;
    k.snake_conv_transpose = snake_transpose;
    k.residual_units = residual;
    return k;
}
} // namespace

const Kernels & blas_kernels() {
    static const Kernels result = make_blas_kernels();
    return result;
}
} // namespace irodori
