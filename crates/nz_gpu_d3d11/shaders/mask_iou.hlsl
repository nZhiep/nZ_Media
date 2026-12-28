// mask_iou.hlsl — Tính IoU của hai mặt nạ text_mask trong vùng (x0, y0, w, h) trên GPU.
// Ghi vào pixel (0, 0) của outTex (1x1 RGBA8): .r = inter/union, .g = (union > 0 ? 1 : 0), .b = cntB / total.

cbuffer MaskIouCB : register(b0) {
    uint x0;
    uint y0;
    uint w;
    uint h;
};

Texture2D<float4> maskA : register(t0);
Texture2D<float4> maskB : register(t1);
RWTexture2D<unorm float4> outTex : register(u0);

groupshared uint gs_inter[256];
groupshared uint gs_union[256];
groupshared uint gs_cntb[256];

[numthreads(256, 1, 1)]
void cs_main(uint3 gtid : SV_GroupThreadID) {
    uint lane = gtid.x;
    uint total = w * h;
    uint inter_cnt = 0;
    uint union_cnt = 0;
    uint b_cnt = 0;

    for (uint idx = lane; idx < total; idx += 256) {
        uint y = idx / w;
        uint x = idx - y * w;
        int3 p = int3(int(x0 + x), int(y0 + y), 0);
        bool a = maskA.Load(p).r > 0.5;
        bool b = maskB.Load(p).r > 0.5;
        if (a && b) inter_cnt += 1;
        if (a || b) union_cnt += 1;
        if (b) b_cnt += 1;
    }

    gs_inter[lane] = inter_cnt;
    gs_union[lane] = union_cnt;
    gs_cntb[lane] = b_cnt;
    GroupMemoryBarrierWithGroupSync();

    [unroll]
    for (uint stride = 128; stride > 0; stride >>= 1) {
        if (lane < stride) {
            gs_inter[lane] += gs_inter[lane + stride];
            gs_union[lane] += gs_union[lane + stride];
            gs_cntb[lane] += gs_cntb[lane + stride];
        }
        GroupMemoryBarrierWithGroupSync();
    }

    if (lane == 0) {
        uint u = gs_union[0];
        float iou = (u > 0) ? (float(gs_inter[0]) / float(u)) : 0.0;
        float has_u = (u > 0) ? 1.0 : 0.0;
        float fill_b = (total > 0) ? (float(gs_cntb[0]) / float(total)) : 0.0;
        outTex[uint2(0, 0)] = float4(saturate(iou), has_u, saturate(fill_b), 1.0);
    }
}
