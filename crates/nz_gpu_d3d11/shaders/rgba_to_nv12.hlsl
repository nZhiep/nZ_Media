// Kernel 6a: rgba_to_nv12.hlsl — Chuyển RGBA8 -> NV12 (BT.709 limited 16-235), ghi trực tiếp 2 UAV (R8_UNORM + R8G8_UNORM)
// trên cùng texture DXGI_FORMAT_NV12 (phương án chính 1B đã chốt ở gpu-0-spike).

cbuffer Nv12CB : register(b0) {
    uint width;
    uint height;
    uint _pad0;
    uint _pad1;
};

Texture2D<float4> srcRgba : register(t0);
RWTexture2D<unorm float> dstY : register(u0);
RWTexture2D<unorm float2> dstUV : register(u1);

// Khớp chính xác hệ số nz_core::color::rgb_to_yuv709
float3 rgb_to_yuv709_limited(float3 rgb255) {
    float y = 16.0 + 0.18259 * rgb255.r + 0.61423 * rgb255.g + 0.06201 * rgb255.b;
    float u = 128.0 - 0.10064 * rgb255.r - 0.33857 * rgb255.g + 0.43922 * rgb255.b;
    float v = 128.0 + 0.43922 * rgb255.r - 0.39894 * rgb255.g - 0.04027 * rgb255.b;
    return saturate(round(float3(y, u, v)) / 255.0);
}

[numthreads(8, 8, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    uint cx = tid.x;
    uint cy = tid.y;
    uint x0 = cx * 2;
    uint y0 = cy * 2;
    if (x0 + 1 >= width || y0 + 1 >= height) return;

    float3 c00 = srcRgba.Load(int3(x0,     y0,     0)).rgb * 255.0;
    float3 c10 = srcRgba.Load(int3(x0 + 1, y0,     0)).rgb * 255.0;
    float3 c01 = srcRgba.Load(int3(x0,     y0 + 1, 0)).rgb * 255.0;
    float3 c11 = srcRgba.Load(int3(x0 + 1, y0 + 1, 0)).rgb * 255.0;

    dstY[uint2(x0,     y0    )] = rgb_to_yuv709_limited(c00).x;
    dstY[uint2(x0 + 1, y0    )] = rgb_to_yuv709_limited(c10).x;
    dstY[uint2(x0,     y0 + 1)] = rgb_to_yuv709_limited(c01).x;
    dstY[uint2(x0 + 1, y0 + 1)] = rgb_to_yuv709_limited(c11).x;

    // Trung bình 2x2 khớp công thức làm tròn số nguyên của nz_videoio_mf::yuv::rgba_to_nv12_bt709
    float3 avgRgb = floor((c00 + c10 + c01 + c11 + 2.0) * 0.25);
    float3 yuv = rgb_to_yuv709_limited(avgRgb);
    dstUV[uint2(cx, cy)] = yuv.yz;
}
