// Kernel 5b: blur_v.hlsl — Lượt dọc Gaussian Blur tách 2 chiều dùng groupshared memory 2D (coalesced theo X).
// Nhóm 16x32 luồng + halo dọc tối đa radius=32 hai phía -> s_tile[16][96] = 24 KB (< 32 KB giới hạn DX11).

#define TILE_X 16
#define TILE_Y 32
#define MAX_RADIUS 32

cbuffer BlurCB : register(b0) {
    uint width;
    uint height;
    int radius; // 1..=32
    uint _pad0;
};

cbuffer BlurWeightsCB : register(b1) {
    float4 w_packed[16];
};

Texture2D<float4> srcTex : register(t0);
RWTexture2D<unorm float4> dstTex : register(u0);

groupshared float4 s_tile[TILE_Y + 2 * MAX_RADIUS][TILE_X];

float get_weight(int idx) {
    float4 v = w_packed[idx >> 2];
    int lane = idx & 3;
    if (lane == 0) return v.x;
    if (lane == 1) return v.y;
    if (lane == 2) return v.z;
    return v.w;
}

[numthreads(TILE_X, TILE_Y, 1)]
void cs_main(uint3 gid : SV_GroupID, uint3 gtid : SV_GroupThreadID) {
    int x = (int)(gid.x * TILE_X + gtid.x);
    int lx = (int)gtid.x;
    int ly = (int)gtid.y;
    int group_y0 = (int)(gid.y * TILE_Y);
    int max_x = (int)width - 1;
    int max_y = (int)height - 1;
    int sx = clamp(x, 0, max_x);

    // Nạp tâm
    int gy = clamp(group_y0 + ly, 0, max_y);
    s_tile[ly + MAX_RADIUS][lx] = srcTex.Load(int3(sx, gy, 0));

    // Nạp halo trên (ly < radius, vì TILE_Y == 32 == MAX_RADIUS nên 1 lượt phủ đủ!)
    if (ly < radius) {
        int hy_top = clamp(group_y0 + ly - radius, 0, max_y);
        s_tile[MAX_RADIUS - radius + ly][lx] = srcTex.Load(int3(sx, hy_top, 0));

        int hy_bot = clamp(group_y0 + TILE_Y + ly, 0, max_y);
        s_tile[MAX_RADIUS + TILE_Y + ly][lx] = srcTex.Load(int3(sx, hy_bot, 0));
    }

    GroupMemoryBarrierWithGroupSync();

    int out_y = group_y0 + ly;
    if (x >= (int)width || out_y >= (int)height) return;

    int center = ly + MAX_RADIUS;
    float4 acc = s_tile[center][lx] * get_weight(0);
    for (int d = 1; d <= radius; ++d) {
        float w = get_weight(d);
        acc += (s_tile[center - d][lx] + s_tile[center + d][lx]) * w;
    }

    dstTex[uint2(x, out_y)] = saturate(acc);
}
