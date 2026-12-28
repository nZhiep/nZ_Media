// Kernel 3: color_point.hlsl — Gộp ColorAdjust + Vignette + FadeToColor trong 1 lượt đọc/ghi duy nhất.
// Khớp toán học CPU của nz_image::{ColorAdjust, Vignette} và nz_effects::FadeToColor.

cbuffer PointCB : register(b0) {
    uint width;
    uint height;
    float brightness;
    float contrast_factor; // 1.0 + contrast

    float saturation;
    float inv_gamma;       // 1.0 / gamma
    float temp_r;          // 1.0 + temperature * 0.15
    float temp_b;          // 1.0 - temperature * 0.15

    float vig_strength;
    float vig_inner;       // clamp(1.0 - softness, 0.0, 0.95)
    float vig_inv_span;    // 1.0 / max(sqrt(2) - inner, 1e-4)
    float fade_weight;     // 0.0..=1.0

    float4 vig_color;      // RGB 0..1
    float4 fade_color;     // RGB 0..1
};

Texture2D<float4> srcTex : register(t0);
RWTexture2D<unorm float4> dstTex : register(u0);

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    uint x = tid.x;
    uint y = tid.y;
    if (x >= width || y >= height) return;

    float4 px = srcTex.Load(int3(x, y, 0));
    float3 rgb = px.rgb;

    // 1. ColorAdjust: brightness + contrast + gamma + temperature + saturation (Rec.709 luma)
    rgb = saturate((rgb + brightness - 0.5) * contrast_factor + 0.5);
    if (abs(inv_gamma - 1.0) >= 1e-4) {
        rgb = pow(max(rgb, 0.0), inv_gamma);
    }
    rgb.r = saturate(rgb.r * temp_r);
    rgb.b = saturate(rgb.b * temp_b);

    if (abs(saturation - 1.0) > 1e-4) {
        float luma = 0.2126 * rgb.r + 0.7152 * rgb.g + 0.0722 * rgb.b;
        rgb = saturate(luma + (rgb - luma) * saturation);
    }

    // 2. Vignette (smoothstep theo bán kính elip)
    if (vig_strength > 1e-4) {
        float cx = ((float)width - 1.0) * 0.5;
        float cy = ((float)height - 1.0) * 0.5;
        float nx = ((float)x - cx) / max(cx, 1.0);
        float ny = ((float)y - cy) / max(cy, 1.0);
        float d = sqrt(nx * nx + ny * ny);
        if (d > vig_inner) {
            float u = saturate((d - vig_inner) * vig_inv_span);
            float k = u * u * (3.0 - 2.0 * u) * vig_strength;
            rgb = lerp(rgb, vig_color.rgb, k);
        }
    }

    // 3. FadeToColor (giữ nguyên kênh alpha)
    if (fade_weight > 1e-5) {
        rgb = lerp(rgb, fade_color.rgb, fade_weight);
    }

    dstTex[tid.xy] = float4(saturate(rgb), px.a);
}
