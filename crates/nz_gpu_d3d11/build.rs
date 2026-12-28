use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

fn main() {
    println!("cargo:rustc-check-cfg=cfg(nz_precompiled_dxbc)");
    println!("cargo:rerun-if-changed=shaders");
    println!("cargo:rerun-if-env-changed=FXC_PATH");

    let target_os = env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    if target_os != "windows" {
        return;
    }

    let shaders_dir = PathBuf::from("shaders");
    let mut hlsl_files: Vec<PathBuf> = match fs::read_dir(&shaders_dir) {
        Ok(entries) => entries
            .filter_map(|e| e.ok().map(|x| x.path()))
            .filter(|p| p.extension().and_then(|s| s.to_str()) == Some("hlsl"))
            .collect(),
        Err(_) => return,
    };
    hlsl_files.sort();

    for f in &hlsl_files {
        println!("cargo:rerun-if-changed={}", f.display());
    }

    let Some(fxc) = find_fxc() else {
        println!(
            "cargo:warning=Không tìm thấy fxc.exe trong Windows Kits hay PATH; nz_gpu_d3d11 sẽ biên dịch HLSL bằng D3DCompile lúc chạy."
        );
        return;
    };

    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR chưa đặt"));
    for hlsl in &hlsl_files {
        let stem = hlsl
            .file_stem()
            .and_then(|s| s.to_str())
            .expect("tên file shader không hợp lệ");
        let out_dxbc = out_dir.join(format!("{stem}.dxbc"));
        let output = Command::new(&fxc)
            .args([
                "/nologo",
                "/T",
                "cs_5_0",
                "/E",
                "cs_main",
                "/O3",
                "/Fo",
            ])
            .arg(&out_dxbc)
            .arg(hlsl)
            .output()
            .unwrap_or_else(|e| panic!("không chạy được fxc.exe ({}): {e}", fxc.display()));

        if !output.status.success() {
            let stdout = String::from_utf8_lossy(&output.stdout);
            let stderr = String::from_utf8_lossy(&output.stderr);
            panic!(
                "fxc.exe biên dịch {} thất bại (exit {:?}):\n{stdout}\n{stderr}",
                hlsl.display(),
                output.status.code()
            );
        }
    }

    println!("cargo:rustc-cfg=nz_precompiled_dxbc");
}

fn find_fxc() -> Option<PathBuf> {
    if let Ok(p) = env::var("FXC_PATH") {
        let pb = PathBuf::from(p);
        if pb.is_file() {
            return Some(pb);
        }
    }

    // Tìm phiên bản mới nhất trong Windows Kits\10\bin\*\x64\fxc.exe
    let kits_root = Path::new(r"C:\Program Files (x86)\Windows Kits\10\bin");
    if let Ok(entries) = fs::read_dir(kits_root) {
        let mut versions: Vec<PathBuf> = entries
            .filter_map(|e| e.ok().map(|x| x.path()))
            .filter(|p| p.is_dir())
            .collect();
        versions.sort();
        for dir in versions.into_iter().rev() {
            let candidate = dir.join("x64").join("fxc.exe");
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }

    // Dự phòng: fxc.exe có sẵn trong PATH
    if Command::new("fxc.exe").arg("/?").output().is_ok() {
        return Some(PathBuf::from("fxc.exe"));
    }

    None
}
