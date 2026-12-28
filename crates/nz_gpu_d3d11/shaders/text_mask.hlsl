// text_mask.hlsl — Đánh dấu điểm "thân chữ sáng/vàng/rực sát viền tối" (giống nztv/textcand.py).
// Đầu vào: srcTex (RGBA8 đã thu nhỏ ~540px rộng). Đầu ra: dstMask (.r = 1.0 nếu là hạt giống chữ, 0.0 nếu không).

cbuffer TextMaskCB : register(b0) {
    uint width;
    uint height;
    uint _pad0;
    uint _pad1;
};

Texture2D<float4> srcTex : register(t0);
RWTexture2D<unorm float4> dstMask : register(u0);

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    if (tid.x >= width || tid.y >= height) {
        return;
    }

    float3 rgb = srcTex.Load(int3(int(tid.x), int(tid.y), 0)).rgb * 255.0;
    float r = rgb.r;
    float g = rgb.g;
    float b = rgb.b;
    float v = max(r, max(g, b));
    float mn = min(r, min(g, b));

    bool white = (mn >= 190.0);
    bool yellow = (r >= 200.0 && g >= 170.0 && b <= 120.0);
    bool vivid = (v >= 200.0 && (v - mn) >= 110.0);

    float hit = 0.0;
    if (white || yellow || vivid) {
        int x0 = max(0, int(tid.x) - 2);
        int x1 = min(int(width) - 1, int(tid.x) + 2);
        int y0 = max(0, int(tid.y) - 2);
        int y1 = min(int(height) - 1, int(tid.y) + 2);
        for (int yy = y0; yy <= y1; ++yy) {
            int dy = yy - int(tid.y);
            for (int xx = x0; xx <= x1; ++xx) {
                int dx = xx - int(tid.x);
                if (dx * dx + dy * dy <= 4) {
                    float3 nrgb = srcTex.Load(int3(xx, yy, 0)).rgb * 255.0;
                    float nv = max(nrgb.r, max(nrgb.g, nrgb.b));
                    if (nv <= 70.0) {
                        hit = 1.0;
                        break;
                    }
                }
            }
            if (hit > 0.5) {
                break;
            }
        }
    }

    dstMask[tid.xy] = float4(hit, 0.0, 0.0, 1.0);
}
