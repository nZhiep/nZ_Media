// Kernel 7d: erase_composite.hlsl — Khôi phục giữ sắc nét cạnh nền (8 trục tia đồng nhất màu + tiên nghiệm Push-Pull)
// rồi ghép mượt với Clean Plate vào khung đích theo mask.
//
// Khi `m == 0` (ngoài nét chữ) hoặc `w_clean >= 0.999` (đã mượn 100% nền sạch), shader bỏ qua hoàn toàn bước bắn tia.

cbuffer EraseCompositeCB : register(b0) {
    uint dst_x0;
    uint dst_y0;
    uint src_x0;
    uint src_y0;

    uint span_w;
    uint span_h;
    uint has_clean;
    uint _pad0;
};

Texture2D<float4> bgPatch   : register(t0);
Texture2D<float4> pullTex   : register(t1);
Texture2D<float4> maskTex   : register(t2);
Texture2D<float4> cleanTex  : register(t3);
Texture2D<float4> weightTex : register(t4);
RWTexture2D<unorm float4> dstTex : register(u0);

static const int MAX_RAY_STEPS = 256;
// sigma_c = 18/255 -> 1 / (2 * sigma_c^2) ≈ 100.347
static const float INV_2SIGMA2 = 100.34722;
static const float VALID_MASK_THR = 32.0 / 255.0;

static const float2 AXES[8] = {
    float2(0.0, 1.0),    // dọc (90°)
    float2(1.0, 0.0),    // ngang (0°)
    float2(1.0, 1.0),    // chéo 45°
    float2(1.0, -1.0),   // chéo 135°
    float2(0.5, 1.0),    // dốc ~63°
    float2(-0.5, 1.0),   // dốc ~117°
    float2(1.0, 0.5),    // thoai thoải ~27°
    float2(1.0, -0.5)    // thoai thoải ~153°
};

bool cast_ray(int2 origin, float2 dir, float step_len, out float dist_out, out float3 col_out) {
    int sw = int(span_w);
    int sh = int(span_h);
    int sx0 = int(src_x0);
    int sy0 = int(src_y0);

    [loop]
    for (int s = 1; s <= MAX_RAY_STEPS; ++s) {
        int px = int(round(float(origin.x) + dir.x * float(s)));
        int py = int(round(float(origin.y) + dir.y * float(s)));
        if (px < 0 || px >= sw || py < 0 || py >= sh) {
            break;
        }
        float m = maskTex.Load(int3(sx0 + px, sy0 + py, 0)).r;
        if (m < VALID_MASK_THR) {
            dist_out = float(s) * step_len;
            col_out = bgPatch.Load(int3(px, py, 0)).rgb;
            return true;
        }
    }
    dist_out = 1e6;
    col_out = float3(0.0, 0.0, 0.0);
    return false;
}

float3 edge_aware_fill(int2 origin, float3 pp_rgb) {
    float3 num = float3(0.0, 0.0, 0.0);
    float den = 0.0;
    float max_coh = 0.0;

    [loop]
    for (int a = 0; a < 8; ++a) {
        float2 d = AXES[a];
        float slen = length(d);
        float dp, dn;
        float3 cp, cn;
        if (cast_ray(origin, d, slen, dp, cp) && cast_ray(origin, -d, slen, dn, cn)) {
            float span = dp + dn;
            float3 diff = cp - cn;
            float diff2 = dot(diff, diff) * (1.0 / 3.0);
            // Ưu tiên mạnh các trục song song cạnh nền (2 đầu mút cùng màu), triệt tiêu trục cắt ngang cạnh.
            float coh = exp(-diff2 * INV_2SIGMA2);
            max_coh = max(max_coh, coh);
            float w = coh / pow(span + 2.0, 1.25);
            float3 c_interp = (dn * cp + dp * cn) / span;
            num += c_interp * w;
            den += w;
        }
    }
    // Khi có trục đồng nhất màu cao (max_coh ≈ 1), tiên nghiệm Push-Pull gần 0 để không làm nhoè cạnh sắc;
    // chỉ khi mọi trục đều lệch màu (góc/ngã ba) mới tăng tiên nghiệm để lùi mượt về Push-Pull.
    float prior_w = 0.0001 + (1.0 - max_coh) * 0.02;
    return (num + pp_rgb * prior_w) / (den + prior_w);
}

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    if (tid.x >= span_w || tid.y >= span_h) return;

    int3 mpos = int3(int(src_x0 + tid.x), int(src_y0 + tid.y), 0);
    float m = maskTex.Load(mpos).r;
    if (m <= 0.0) {
        return;
    }

    float4 bg = bgPatch.Load(int3(int(tid.x), int(tid.y), 0));
    float w_clean = (has_clean != 0) ? weightTex.Load(int3(0, 0, 0)).r : 0.0;

    float3 fill;
    if (w_clean >= 0.999) {
        fill = cleanTex.Load(mpos).rgb;
    } else {
        float3 pp = pullTex.Load(int3(int(tid.x), int(tid.y), 0)).rgb;
        float3 edge_pp = edge_aware_fill(int2(int(tid.x), int(tid.y)), pp);
        if (w_clean > 0.0) {
            float3 cl = cleanTex.Load(mpos).rgb;
            fill = lerp(edge_pp, cl, w_clean);
        } else {
            fill = edge_pp;
        }
    }

    float3 out_rgb = lerp(bg.rgb, fill, saturate(m));
    dstTex[uint2(dst_x0 + tid.x, dst_y0 + tid.y)] = float4(saturate(out_rgb), bg.a);
}
