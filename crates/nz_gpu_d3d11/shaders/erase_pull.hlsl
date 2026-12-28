// Kernel 7b: erase_pull.hlsl — Phóng ngược song tuyến có trọng số từ tầng thô lên tầng mịn (Pull).

cbuffer ErasePullCB : register(b0) {
    uint coarse_w;
    uint coarse_h;
    uint fine_w;
    uint fine_h;
};

Texture2D<float4> coarseTex : register(t0);
Texture2D<float4> fineTex   : register(t1);
RWTexture2D<unorm float4> outTex : register(u0);

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    if (tid.x >= fine_w || tid.y >= fine_h) return;

    float4 fine = fineTex.Load(int3(int(tid.x), int(tid.y), 0));
    if (fine.a >= 0.999) {
        outTex[tid.xy] = float4(fine.rgb, 1.0);
        return;
    }

    float gx = ((float(tid.x) + 0.5) * float(coarse_w) / float(fine_w)) - 0.5;
    float gy = ((float(tid.y) + 0.5) * float(coarse_h) / float(fine_h)) - 0.5;

    int ix = int(floor(gx));
    int iy = int(floor(gy));
    float fx = gx - float(ix);
    float fy = gy - float(iy);

    int max_x = int(coarse_w) - 1;
    int max_y = int(coarse_h) - 1;
    int x0 = clamp(ix, 0, max_x);
    int x1 = clamp(ix + 1, 0, max_x);
    int y0 = clamp(iy, 0, max_y);
    int y1 = clamp(iy + 1, 0, max_y);

    float4 q00 = coarseTex.Load(int3(x0, y0, 0));
    float4 q10 = coarseTex.Load(int3(x1, y0, 0));
    float4 q01 = coarseTex.Load(int3(x0, y1, 0));
    float4 q11 = coarseTex.Load(int3(x1, y1, 0));

    float b00 = (1.0 - fx) * (1.0 - fy) * q00.a;
    float b10 = fx * (1.0 - fy) * q10.a;
    float b01 = (1.0 - fx) * fy * q01.a;
    float b11 = fx * fy * q11.a;
    float cw = b00 + b10 + b01 + b11;

    float3 up_rgb = (cw > 1e-5)
        ? (q00.rgb * b00 + q10.rgb * b10 + q01.rgb * b01 + q11.rgb * b11) / cw
        : fine.rgb;

    float w_known = saturate(fine.a * 2.0);
    float3 rgb = lerp(up_rgb, fine.rgb, w_known);
    float out_a = (cw > 1e-5 || fine.a > 1e-5) ? max(saturate(max(fine.a, cw)), 1.0 / 255.0) : 0.0;
    outTex[tid.xy] = float4(saturate(rgb), out_a);
}
