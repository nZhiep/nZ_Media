// Kernel 1a: transform_bilinear.hlsl — Biến đổi affine 2x3 + lấy mẫu Bilinear (ít thanh ghi, tối đa occupancy).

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
    uint border_mode; // 0 = Clamp, 1 = Solid, 2 = Background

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

    float sx = clamp(m00 * (float)dx + m01 * (float)dy + tx, (float)clip_x0, (float)clip_x1);
    float sy = clamp(m10 * (float)dx + m11 * (float)dy + ty, (float)clip_y0, (float)clip_y1);

    int x0 = (int)floor(sx);
    int y0 = (int)floor(sy);
    int x1 = min(x0 + 1, (int)clip_x1);
    int y1 = min(y0 + 1, (int)clip_y1);

    float fx = sx - (float)x0;
    float fy = sy - (float)y0;

    float4 p00 = srcTex.Load(int3(x0, y0, 0));
    float4 p10 = srcTex.Load(int3(x1, y0, 0));
    float4 p01 = srcTex.Load(int3(x0, y1, 0));
    float4 p11 = srcTex.Load(int3(x1, y1, 0));

    float4 fg = lerp(lerp(p00, p10, fx), lerp(p01, p11, fx), fy);

    if (border_mode == 0) {
        dstTex[tid.xy] = fg;
    } else if (border_mode == 1) {
        dstTex[tid.xy] = composite_over(solid_color, fg);
    } else {
        dstTex[tid.xy] = composite_over(bgTex.Load(int3(dx, dy, 0)), fg);
    }
}
