// zone_edge.hlsl — Tính mật độ biên & độ khớp với khung mẫu refTex trong 1 vùng cố định (x0, y0, w, h).
// Khớp thuật toán visual_zone_presence trong nztv/covers.py.
// Ghi vào outTex (1x1 RGBA8): .r = edge_ratio, .g = mean_diff/255, .b = keep_grad_ratio, .a = has_ref_strokes.

cbuffer ZoneEdgeCB : register(b0) {
    uint x0;
    uint y0;
    uint w;
    uint h;
    uint has_ref;
    uint ref_x0;
    uint ref_y0;
    uint _pad0;
};

Texture2D<float4> curTex : register(t0);
Texture2D<float4> refTex : register(t1);
RWTexture2D<unorm float4> outTex : register(u0);

groupshared uint gs_edges[256];
groupshared uint gs_ref_cnt[256];
groupshared uint gs_keep_cnt[256];
groupshared float gs_diff[256];

float calc_grad(Texture2D<float4> tex, uint bx, uint by, uint x, uint y, uint bw, uint bh) {
    float3 gx = float3(0.0, 0.0, 0.0);
    float3 gy = float3(0.0, 0.0, 0.0);
    if (x >= 1 && x + 1 < bw) {
        float3 c1 = tex.Load(int3(int(bx + x + 1), int(by + y), 0)).rgb * 255.0;
        float3 c0 = tex.Load(int3(int(bx + x - 1), int(by + y), 0)).rgb * 255.0;
        gx = abs(c1 - c0);
    }
    if (y >= 1 && y + 1 < bh) {
        float3 c1 = tex.Load(int3(int(bx + x), int(by + y + 1), 0)).rgb * 255.0;
        float3 c0 = tex.Load(int3(int(bx + x), int(by + y - 1), 0)).rgb * 255.0;
        gy = abs(c1 - c0);
    }
    float mx = max(gx.r, max(gx.g, gx.b));
    float my = max(gy.r, max(gy.g, gy.b));
    return max(mx, my);
}

[numthreads(256, 1, 1)]
void cs_main(uint3 gtid : SV_GroupThreadID) {
    uint lane = gtid.x;
    uint total = w * h;
    uint edge_cnt = 0;
    uint ref_cnt = 0;
    uint keep_cnt = 0;
    float sum_diff = 0.0;

    for (uint idx = lane; idx < total; idx += 256) {
        uint y = idx / w;
        uint x = idx - y * w;
        float cg = calc_grad(curTex, x0, y0, x, y, w, h);
        if (cg >= 26.0) {
            edge_cnt += 1;
        }
        if (has_ref != 0) {
            float rg = calc_grad(refTex, ref_x0, ref_y0, x, y, w, h);
            if (rg >= 26.0) {
                ref_cnt += 1;
                if (cg >= 18.0) {
                    keep_cnt += 1;
                }
                float3 cc = curTex.Load(int3(int(x0 + x), int(y0 + y), 0)).rgb * 255.0;
                float3 rc = refTex.Load(int3(int(ref_x0 + x), int(ref_y0 + y), 0)).rgb * 255.0;
                float3 d = abs(cc - rc);
                sum_diff += (d.r + d.g + d.b);
            }
        }
    }

    gs_edges[lane] = edge_cnt;
    gs_ref_cnt[lane] = ref_cnt;
    gs_keep_cnt[lane] = keep_cnt;
    gs_diff[lane] = sum_diff;
    GroupMemoryBarrierWithGroupSync();

    [unroll]
    for (uint stride = 128; stride > 0; stride >>= 1) {
        if (lane < stride) {
            gs_edges[lane] += gs_edges[lane + stride];
            gs_ref_cnt[lane] += gs_ref_cnt[lane + stride];
            gs_keep_cnt[lane] += gs_keep_cnt[lane + stride];
            gs_diff[lane] += gs_diff[lane + stride];
        }
        GroupMemoryBarrierWithGroupSync();
    }

    if (lane == 0) {
        float edge_ratio = (total > 0) ? (float(gs_edges[0]) / float(total)) : 0.0;
        uint rc_tot = gs_ref_cnt[0];
        float mean_diff = (rc_tot > 0) ? (gs_diff[0] / (3.0 * float(rc_tot) * 255.0)) : 0.0;
        float keep_ratio = (rc_tot > 0) ? (float(gs_keep_cnt[0]) / float(rc_tot)) : 0.0;
        float has_strokes = (has_ref != 0 && rc_tot >= 6) ? 1.0 : 0.0;
        outTex[uint2(0, 0)] = float4(saturate(edge_ratio), saturate(mean_diff), saturate(keep_ratio), has_strokes);
    }
}
