// Kernel 1b: transform_lanczos.hlsl — Biến đổi affine 2x3 + lấy mẫu Lanczos3 (khớp nz_image::ResizeLanczos).

cbuffer TransformCB : register(b0) {
    float m00;
    float m01;
    float tx;
    float m10;

    float m11;
    float ty;
    uint src_w;
    uint src_h;

    uint dst_w;
    uint dst_h;
    uint sampler_mode;
    uint border_mode;

    uint clip_x0;
    uint clip_y0;
    uint clip_x1;
    uint clip_y1;

    uint dst_x0;
    uint dst_y0;
    uint dst_x1;
    uint dst_y1;

    float4 solid_color;
    float filter_scale_x;
    float filter_scale_y;
    uint _pad0;
    uint _pad1;
};

Texture2D<float4> srcTex : register(t0);
Texture2D<float4> bgTex : register(t1);
RWTexture2D<unorm float4> dstTex : register(u0);

static const float PI = 3.14159265358979323846;

float sinc_f(float x) {
    float ax = abs(x);
    if (ax < 1e-6) return 1.0;
    float px = PI * x;
    return sin(px) / px;
}

float lanczos3_w(float x) {
    float ax = abs(x);
    if (ax >= 3.0) return 0.0;
    return sinc_f(x) * sinc_f(x * (1.0 / 3.0));
}

float4 composite_over(float4 bg, float4 fg) {
    if (fg.a >= 0.9999) return fg;
    if (fg.a <= 1e-5) return bg;
    float out_a = fg.a + bg.a * (1.0 - fg.a);
    if (out_a <= 1e-6) return float4(0.0, 0.0, 0.0, 0.0);
    float3 rgb = (fg.rgb * fg.a + bg.rgb * bg.a * (1.0 - fg.a)) / out_a;
    return float4(saturate(rgb), saturate(out_a));
}

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    uint dx = tid.x;
    uint dy = tid.y;
    if (dx >= dst_w || dy >= dst_h) return;

    if (border_mode != 0) {
        if (dx < dst_x0 || dx >= dst_x1 || dy < dst_y0 || dy >= dst_y1) {
            dstTex[tid.xy] = (border_mode == 1) ? solid_color : bgTex.Load(int3(dx, dy, 0));
            return;
        }
    }

    float sx = m00 * (float)dx + m01 * (float)dy + tx;
    float sy = m10 * (float)dx + m11 * (float)dy + ty;

    float fsx = max(filter_scale_x, 1.0);
    float fsy = max(filter_scale_y, 1.0);
    float sup_x = min(3.0 * fsx, 12.0);
    float sup_y = min(3.0 * fsy, 12.0);

    int x_lo = max((int)clip_x0, (int)floor(sx - sup_x));
    int x_hi = min((int)clip_x1, (int)ceil(sx + sup_x));
    int y_lo = max((int)clip_y0, (int)floor(sy - sup_y));
    int y_hi = min((int)clip_y1, (int)ceil(sy + sup_y));

    float inv_fsx = 1.0 / fsx;
    float inv_fsy = 1.0 / fsy;

    float4 acc = float4(0.0, 0.0, 0.0, 0.0);
    float w_sum = 0.0;

    for (int y = y_lo; y <= y_hi; ++y) {
        float wy = lanczos3_w(((float)y - sy) * inv_fsy);
        if (wy == 0.0) continue;

        float4 row_acc = float4(0.0, 0.0, 0.0, 0.0);
        float row_w = 0.0;
        for (int x = x_lo; x <= x_hi; ++x) {
            float wx = lanczos3_w(((float)x - sx) * inv_fsx);
            if (wx == 0.0) continue;
            row_acc += srcTex.Load(int3(x, y, 0)) * wx;
            row_w += wx;
        }
        acc += row_acc * wy;
        w_sum += row_w * wy;
    }

    float4 fg;
    if (abs(w_sum) > 1e-6) {
        fg = saturate(acc / w_sum);
    } else {
        int ix = clamp((int)round(sx), (int)clip_x0, (int)clip_x1);
        int iy = clamp((int)round(sy), (int)clip_y0, (int)clip_y1);
        fg = srcTex.Load(int3(ix, iy, 0));
    }

    if (border_mode == 0) {
        dstTex[tid.xy] = fg;
    } else if (border_mode == 1) {
        dstTex[tid.xy] = composite_over(solid_color, fg);
    } else {
        dstTex[tid.xy] = composite_over(bgTex.Load(int3(dx, dy, 0)), fg);
    }
}
