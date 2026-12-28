//! Optional A9 sidecar. Only load the application shipped beside this executable.
use serde_json::{json, Value};
use std::{io::Write, process::Command};

pub fn run(
    file: &str,
    cache: Option<&std::path::Path>,
    as_json: bool,
    out: &mut dyn Write,
    err: &mut dyn Write,
) -> i32 {
    let run = || -> Result<Value, String> {
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let helper = exe.with_file_name("NZM-Voice").join("NZM-Voice.exe");
        if !helper.is_file() {
            return Err(
                "Thiếu NZM-Voice/NZM-Voice.exe cạnh nzm.exe. Giải nén đầy đủ gói A9.".into(),
            );
        }
        let mut cmd = Command::new(helper);
        if file == "list" {
            cmd.arg("list");
        } else {
            cmd.arg("render").arg(file);
            if let Some(dir) = cache {
                cmd.arg("--cache").arg(dir);
            }
        }
        let output = cmd.output().map_err(|e| e.to_string())?;
        let value: Value = serde_json::from_slice(&output.stdout)
            .map_err(|_| "Bộ đổi giọng không trả về báo cáo JSON.".to_string())?;
        if !output.status.success() || value["ok"] != true {
            return Err(value["error"].as_str().unwrap_or("Lỗi đổi giọng").into());
        }
        Ok(value)
    };
    match run() {
        Ok(v) => {
            if as_json || file == "list" {
                super::json_out(out, &v);
            } else {
                super::say(
                    out,
                    &format!(
                        "{} · dùng lại {} câu, xử lý {} câu",
                        v["output"], v["hits"], v["misses"]
                    ),
                );
            }
            0
        }
        Err(e) => {
            if as_json {
                super::json_out(out, &json!({"ok":false,"error":e}));
            } else {
                super::say(err, &e);
            }
            1
        }
    }
}
