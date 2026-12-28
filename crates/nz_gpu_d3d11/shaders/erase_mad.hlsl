// Kernel 7c: erase_mad.hlsl — Đo MAD của các điểm nền (mask < 16/255) bên trong ROI giữa bgPatch và cleanTex,
// rồi tính hệ số trộn mượt w_clean ghi vào texel (0,0) của weightTex (1x1).

cbuffer EraseMadCB : register(b0) {
    uint span_w;
    uint span_h;
    uint has_clean;
    uint src_x0;

    uint src_y0;
    float thr_lo;
    float thr_hi;
    uint _pad0;
};

Texture2D<float4> bgPatch  : register(t0);
Texture2D<float4> maskTex  : register(t1);
Texture2D<float4> cleanTex : register(t2);
RWTexture2D<unorm float4> weightTex : register(u0);

groupshared float gs_diff[256];
groupshared uint  gs_cnt[256];

[numthreads(256, 1, 1)]
void cs_main(uint3 gtid : SV_GroupThreadID) {
    uint lane = gtid.x;
    if (has_clean == 0) {
        if (lane == 0) {
            weightTex[uint2(0, 0)] = float4(0.0, 0.0, 0.0, 1.0);
        }
        return;
    }
    if (thr_lo >= 1.0) {
        if (lane == 0) {
            weightTex[uint2(0, 0)] = float4(1.0, 1.0, 1.0, 1.0);
        }
        return;
    }

    uint total = span_w * span_h;
    float sum_diff = 0.0;
    uint cnt = 0;

    for (uint idx = lane; idx < total; idx += 256) {
        uint y = idx / span_w;
        uint x = idx - y * span_w;
        int3 mpos = int3(int(src_x0 + x), int(src_y0 + y), 0);
        float m = maskTex.Load(mpos).r;
        if (m < (16.0 / 255.0)) {
            float3 bg = bgPatch.Load(int3(int(x), int(y), 0)).rgb;
            float3 cl = cleanTex.Load(mpos).rgb;
            float3 d = abs(bg - cl);
            sum_diff += (d.r + d.g + d.b);
            cnt += 1;
        }
    }

    gs_diff[lane] = sum_diff;
    gs_cnt[lane] = cnt;
    GroupMemoryBarrierWithGroupSync();

    [unroll]
    for (uint stride = 128; stride > 0; stride >>= 1) {
        if (lane < stride) {
            gs_diff[lane] += gs_diff[lane + stride];
            gs_cnt[lane] += gs_cnt[lane + stride];
        }
        GroupMemoryBarrierWithGroupSync();
    }

    if (lane == 0) {
        float w_clean = 0.0;
        uint total_cnt = gs_cnt[0];
        if (total_cnt >= 24) {
            float mad = gs_diff[0] / (3.0 * float(total_cnt));
            float denom = max(1e-5, thr_hi - thr_lo);
            w_clean = saturate((thr_hi - mad) / denom);
        }
        weightTex[uint2(0, 0)] = float4(w_clean, w_clean, w_clean, 1.0);
    }
}
