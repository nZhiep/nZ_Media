// Kernel 7a: erase_push.hlsl — Khởi tạo tầng 0 hoặc thu nhỏ 2x2 tháp Push-Pull (lưu màu đã chuẩn hóa + trọng số hợp lệ).

cbuffer ErasePushCB : register(b0) {
    uint src_w;
    uint src_h;
    uint dst_w;
    uint dst_h;

    uint mode; // 0 = khởi tạo tầng 0 từ bgPatch + maskTex; 1 = thu nhỏ 2x2 từ tầng trước
    uint mask_x0;
    uint mask_y0;
    uint _pad0;
};

Texture2D<float4> srcTex  : register(t0);
Texture2D<float4> maskTex : register(t1);
RWTexture2D<unorm float4> dstTex : register(u0);

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    if (tid.x >= dst_w || tid.y >= dst_h) return;

    if (mode == 0) {
        float4 bg = srcTex.Load(int3(int(tid.x), int(tid.y), 0));
        float m = maskTex.Load(int3(int(mask_x0 + tid.x), int(mask_y0 + tid.y), 0)).r;
        // Chỉ lấy điểm nền thực sự ngoài nét chữ (mask < 32/255) để viền chữ trắng/đen không lem vào tháp.
        float valid = (m < (32.0 / 255.0)) ? 1.0 : 0.0;
        dstTex[tid.xy] = float4(bg.rgb * valid, valid);
        return;
    }

    int max_x = int(src_w) - 1;
    int max_y = int(src_h) - 1;
    int x0 = min(int(tid.x * 2), max_x);
    int x1 = min(int(tid.x * 2 + 1), max_x);
    int y0 = min(int(tid.y * 2), max_y);
    int y1 = min(int(tid.y * 2 + 1), max_y);

    float4 s00 = srcTex.Load(int3(x0, y0, 0));
    float4 s10 = srcTex.Load(int3(x1, y0, 0));
    float4 s01 = srcTex.Load(int3(x0, y1, 0));
    float4 s11 = srcTex.Load(int3(x1, y1, 0));

    float w_sum = s00.a + s10.a + s01.a + s11.a;
    if (w_sum <= 1e-5) {
        dstTex[tid.xy] = float4(0.0, 0.0, 0.0, 0.0);
        return;
    }

    float3 rgb = (s00.rgb * s00.a + s10.rgb * s10.a + s01.rgb * s01.a + s11.rgb * s11.a) / w_sum;
    // Giữ a >= 1/255 khi có ít nhất 1 điểm hợp lệ để không bị lượng tử hóa về 0 trên UNORM8 qua nhiều tầng.
    float a = max(0.25 * w_sum, 1.0 / 255.0);
    dstTex[tid.xy] = float4(saturate(rgb), saturate(a));
}
