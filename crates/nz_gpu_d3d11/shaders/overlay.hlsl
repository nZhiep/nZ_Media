// Kernel 4: overlay.hlsl — Dán lớp ảnh/chữ RGBA nhỏ (straight alpha Porter-Duff source-over) lên dst tại (dst_x0, dst_y0).
// Chỉ dispatch đúng vùng giao nhau (span_w x span_h) để không chạm pixel thừa trên khung 4K.

cbuffer OverlayCB : register(b0) {
    uint dst_x0;
    uint dst_y0;
    uint src_x0;
    uint src_y0;

    uint span_w;
    uint span_h;
    float opacity;
    uint _pad1;
};

Texture2D<float4> bgPatch : register(t0); // bản sao đúng vùng (span_w x span_h) của dst
Texture2D<float4> layerTex : register(t1);
RWTexture2D<unorm float4> dstTex : register(u0);

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    if (tid.x >= span_w || tid.y >= span_h) return;

    float4 s = layerTex.Load(int3(src_x0 + tid.x, src_y0 + tid.y, 0));
    // Match RGBA8 group opacity on the CPU. Keep old opaque overlays bit-identical.
    if (opacity < 1.0) s.a = floor(s.a * 255.0 * opacity + 0.5) / 255.0;
    if (s.a <= 0.0) {
        return;
    }

    uint2 dst_pos = uint2(dst_x0 + tid.x, dst_y0 + tid.y);
    if (s.a >= 1.0) {
        dstTex[dst_pos] = s;
        return;
    }

    float4 d = bgPatch.Load(int3(tid.x, tid.y, 0));
    float sa = s.a;
    float da = d.a;
    float out_a = sa + da * (1.0 - sa);
    if (out_a <= 1e-6) {
        dstTex[dst_pos] = float4(0.0, 0.0, 0.0, 0.0);
        return;
    }

    float d_weight = da * (1.0 - sa);
    float3 rgb = (s.rgb * sa + d.rgb * d_weight) / out_a;
    dstTex[dst_pos] = float4(saturate(rgb), saturate(out_a));
}
