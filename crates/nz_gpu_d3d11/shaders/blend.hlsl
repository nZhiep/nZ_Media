// Kernel 2: blend.hlsl — Chuyển cảnh giữa 2 khung A và B:
// mode 0 = Fade, 1 = SlideLeft, 2 = SlideRight, 3 = SlideUp, 4 = SlideDown,
// 5 = ZoomIn/ZoomOut (dùng inv_a, inv_b), 6 = Glitch (dùng bảng band tất định từ CPU).

cbuffer BlendCB : register(b0) {
    uint width;
    uint height;
    uint mode;
    uint shift_px;

    float k;       // tiến độ hòa tan 0..1
    float inv_a;   // 1 / scale_a (cho Zoom)
    float inv_b;   // 1 / scale_b (cho Zoom)
    int rgb_split; // độ lệch kênh RGB (cho Glitch)

    uint slices;   // số dải ngang Glitch (1..=256)
    uint _pad0;
    uint _pad1;
    uint _pad2;
};

// 128 * int4 = 256 cặp (shift, use_to): dải b nằm ở (bands[b/2].xy) nếu b chẵn, (.zw) nếu b lẻ.
cbuffer GlitchBandsCB : register(b1) {
    int4 bands[128];
};

Texture2D<float4> texA : register(t0);
Texture2D<float4> texB : register(t1);
RWTexture2D<unorm float4> dstTex : register(u0);

float4 sample_bilinear(Texture2D<float4> tex, float sx, float sy) {
    float max_x = (float)(width - 1);
    float max_y = (float)(height - 1);
    float cx = clamp(sx, 0.0, max_x);
    float cy = clamp(sy, 0.0, max_y);
    int x0 = (int)floor(cx);
    int y0 = (int)floor(cy);
    int x1 = min(x0 + 1, (int)width - 1);
    int y1 = min(y0 + 1, (int)height - 1);
    float fx = cx - (float)x0;
    float fy = cy - (float)y0;

    float4 p00 = tex.Load(int3(x0, y0, 0));
    float4 p10 = tex.Load(int3(x1, y0, 0));
    float4 p01 = tex.Load(int3(x0, y1, 0));
    float4 p11 = tex.Load(int3(x1, y1, 0));
    return lerp(lerp(p00, p10, fx), lerp(p01, p11, fx), fy);
}

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    uint x = tid.x;
    uint y = tid.y;
    if (x >= width || y >= height) return;

    if (mode == 0) {
        // CrossFade
        float4 a = texA.Load(int3(x, y, 0));
        float4 b = texB.Load(int3(x, y, 0));
        dstTex[tid.xy] = lerp(a, b, k);
        return;
    }

    if (mode == 1) {
        // SlideLeft
        uint split = width - shift_px;
        if (x < split) {
            dstTex[tid.xy] = texA.Load(int3(x + shift_px, y, 0));
        } else {
            dstTex[tid.xy] = texB.Load(int3(x - split, y, 0));
        }
        return;
    }

    if (mode == 2) {
        // SlideRight
        uint split = shift_px;
        if (x < split) {
            dstTex[tid.xy] = texB.Load(int3(x + (width - shift_px), y, 0));
        } else {
            dstTex[tid.xy] = texA.Load(int3(x - split, y, 0));
        }
        return;
    }

    if (mode == 3) {
        // SlideUp
        uint split = height - shift_px;
        if (y < split) {
            dstTex[tid.xy] = texA.Load(int3(x, y + shift_px, 0));
        } else {
            dstTex[tid.xy] = texB.Load(int3(x, y - split, 0));
        }
        return;
    }

    if (mode == 4) {
        // SlideDown
        uint split = shift_px;
        if (y < split) {
            dstTex[tid.xy] = texB.Load(int3(x, y + (height - shift_px), 0));
        } else {
            dstTex[tid.xy] = texA.Load(int3(x, y - split, 0));
        }
        return;
    }

    if (mode == 5) {
        // ZoomIn / ZoomOut
        float cx = ((float)width - 1.0) * 0.5;
        float cy = ((float)height - 1.0) * 0.5;
        float dx = (float)x - cx;
        float dy = (float)y - cy;
        float4 pa = sample_bilinear(texA, cx + dx * inv_a, cy + dy * inv_a);
        float4 pb = sample_bilinear(texB, cx + dx * inv_b, cy + dy * inv_b);
        dstTex[tid.xy] = lerp(pa, pb, k);
        return;
    }

    // mode == 6: Glitch
    uint band = min((y * slices) / height, slices - 1);
    int4 packed = bands[band >> 1];
    int b_shift = ((band & 1) == 0) ? packed.x : packed.z;
    int use_to = ((band & 1) == 0) ? packed.y : packed.w;

    int xi = (int)x + b_shift;
    int max_x = (int)width - 1;
    int xr = clamp(xi - rgb_split, 0, max_x);
    int xg = clamp(xi, 0, max_x);
    int xb = clamp(xi + rgb_split, 0, max_x);

    float4 pr, pg, pb;
    if (use_to != 0) {
        pr = texB.Load(int3(xr, y, 0));
        pg = texB.Load(int3(xg, y, 0));
        pb = texB.Load(int3(xb, y, 0));
    } else {
        pr = texA.Load(int3(xr, y, 0));
        pg = texA.Load(int3(xg, y, 0));
        pb = texA.Load(int3(xb, y, 0));
    }
    dstTex[tid.xy] = float4(pr.r, pg.g, pb.b, pg.a);
}
