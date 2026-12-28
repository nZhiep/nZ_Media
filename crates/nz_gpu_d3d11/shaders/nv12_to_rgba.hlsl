// Kernel 6b: nv12_to_rgba.hlsl — Chuyển NV12 (2 SRV R8_UNORM + R8G8_UNORM) -> RGBA8.
// Hỗ trợ đủ 4 không gian màu: 0=BT.709 Limited, 1=BT.601 Limited, 2=BT.709 Full, 3=BT.601 Full.

cbuffer Nv12ToRgbaCB : register(b0) {
    uint width;
    uint height;
    uint color_space; // 0 = Bt709Limited, 1 = Bt601Limited, 2 = Bt709Full, 3 = Bt601Full
    uint _pad0;
};

Texture2D<unorm float> srcY : register(t0);
Texture2D<unorm float2> srcUV : register(t1);
RWTexture2D<unorm float4> dstRgba : register(u0);

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    uint x = tid.x;
    uint y = tid.y;
    if (x >= width || y >= height) return;

    float yv = srcY.Load(int3(x, y, 0)) * 255.0;
    float2 uv = srcUV.Load(int3(x >> 1, y >> 1, 0)) * 255.0;
    float uf = uv.x - 128.0;
    float vf = uv.y - 128.0;

    float3 rgb;
    if (color_space == 0) {
        // BT.709 Limited (16-235) — khớp nz_core::color::yuv709_to_rgb
        float yf = 1.16438 * (yv - 16.0);
        rgb = float3(
            yf + 1.79274 * vf,
            yf - 0.21325 * uf - 0.53291 * vf,
            yf + 2.11240 * uf
        );
    } else if (color_space == 1) {
        // BT.601 Limited (16-235)
        float yf = 1.16438 * (yv - 16.0);
        rgb = float3(
            yf + 1.59603 * vf,
            yf - 0.39176 * uf - 0.81297 * vf,
            yf + 2.01723 * uf
        );
    } else if (color_space == 2) {
        // BT.709 Full (0-255)
        rgb = float3(
            yv + 1.57480 * vf,
            yv - 0.18732 * uf - 0.46812 * vf,
            yv + 1.85560 * uf
        );
    } else {
        // BT.601 Full (0-255)
        rgb = float3(
            yv + 1.40200 * vf,
            yv - 0.34414 * uf - 0.71414 * vf,
            yv + 1.77200 * uf
        );
    }

    dstRgba[tid.xy] = float4(saturate(round(rgb) / 255.0), 1.0);
}
