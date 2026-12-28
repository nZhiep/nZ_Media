// Kernel 5a: blur_h.hlsl — Lượt ngang Gaussian Blur tách 2 chiều dùng groupshared memory.
// Nhóm 256 luồng ngang + halo tối đa radius=32 hai bên -> tile[320].

#define TILE_W 256
#define MAX_RADIUS 32

cbuffer BlurCB : register(b0) {
    uint width;
    uint height;
    int radius; // 1..=32
    uint _pad0;
};

// Trọng số đối xứng weights[0..=radius] đóng gói vào float4[16] (tối đa 64 trọng số).
cbuffer BlurWeightsCB : register(b1) {
    float4 w_packed[16];
};

Texture2D<float4> srcTex : register(t0);
RWTexture2D<unorm float4> dstTex : register(u0);

groupshared float4 s_row[TILE_W + 2 * MAX_RADIUS];

float get_weight(int idx) {
    float4 v = w_packed[idx >> 2];
    int lane = idx & 3;
    if (lane == 0) return v.x;
    if (lane == 1) return v.y;
    if (lane == 2) return v.z;
    return v.w;
}

[numthreads(TILE_W, 1, 1)]
void cs_main(uint3 gid : SV_GroupID, uint3 gtid : SV_GroupThreadID) {
    int y = (int)gid.y;
    if (y >= (int)height) return;

    int group_x0 = (int)(gid.x * TILE_W);
    int lx = (int)gtid.x;
    int max_x = (int)width - 1;

    // Nạp tâm
    int gx = clamp(group_x0 + lx, 0, max_x);
    s_row[lx + MAX_RADIUS] = srcTex.Load(int3(gx, y, 0));

    // Nạp halo trái (radius luồng đầu)
    if (lx < radius) {
        int hx = clamp(group_x0 + lx - radius, 0, max_x);
        s_row[MAX_RADIUS - radius + lx] = srcTex.Load(int3(hx, y, 0));
    }

    // Nạp halo phải (radius luồng cuối)
    if (lx >= TILE_W - radius) {
        int offset = lx - (TILE_W - radius); // 0..radius-1
        int hx = clamp(group_x0 + TILE_W + offset, 0, max_x);
        s_row[MAX_RADIUS + TILE_W + offset] = srcTex.Load(int3(hx, y, 0));
    }

    GroupMemoryBarrierWithGroupSync();

    int out_x = group_x0 + lx;
    if (out_x >= (int)width) return;

    int center = lx + MAX_RADIUS;
    float4 acc = s_row[center] * get_weight(0);
    for (int d = 1; d <= radius; ++d) {
        float w = get_weight(d);
        acc += (s_row[center - d] + s_row[center + d]) * w;
    }

    dstTex[uint2(out_x, y)] = saturate(acc);
}
