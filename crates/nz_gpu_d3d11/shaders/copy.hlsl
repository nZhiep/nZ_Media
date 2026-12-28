// Kernel mẫu copy.hlsl: kiểm chứng đường đi biên dịch HLSL -> DXBC (fxc.exe / D3DCompile) -> Compute Shader.
cbuffer CopyParams : register(b0) {
    uint width;
    uint height;
    uint _pad0;
    uint _pad1;
};

Texture2D<float4> srcTex : register(t0);
RWTexture2D<unorm float4> dstTex : register(u0);

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    if (tid.x >= width || tid.y >= height) {
        return;
    }
    dstTex[tid.xy] = srcTex.Load(int3(tid.xy, 0));
}
