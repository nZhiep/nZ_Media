//! Chạy thử recipe (tạm thời, đến khi có nz_cli):
//!
//!   cargo run --release -p nz_recipe --example recipe -- schema            # JSON Schema cho AI
//!   cargo run --release -p nz_recipe --example recipe -- help              # tài liệu op
//!   cargo run --release -p nz_recipe --example recipe -- check  file.json  # chỉ kiểm lỗi
//!   cargo run --release -p nz_recipe --example recipe -- dry-run file.json # chạy trong bộ nhớ, in báo cáo JSON
//!   cargo run --release -p nz_recipe --example recipe -- run file.json     # chạy và ghi output

use nz_recipe::{load, run_file, Registry, RecipeError, RunOptions};

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let reg = Registry::builtin();
    let code = match (args.first().map(String::as_str), args.get(1)) {
        (Some("schema"), _) => {
            println!("{}", serde_json::to_string_pretty(&reg.json_schema()).unwrap());
            0
        }
        (Some("help"), _) => {
            print!("{}", reg.help());
            0
        }
        (Some("check"), Some(f)) => match std::fs::read_to_string(f).map_err(|e| e.to_string()).and_then(|t| load(&t, &reg).map_err(|v| join(&v))) {
            Ok(l) => {
                println!("hợp lệ ({} bước, {} cảnh báo)", l.recipe.pipeline.len(), l.warnings.len());
                l.warnings.iter().for_each(|w| println!("{w}"));
                0
            }
            Err(e) => fail(&e),
        },
        (Some(cmd @ ("dry-run" | "run")), Some(f)) => {
            let opts = RunOptions { write: cmd == "run", ..Default::default() };
            match run_file(f, &reg, &opts) {
                Ok(rep) => {
                    println!("{}", rep.to_json());
                    0
                }
                Err(RecipeError::Invalid(v)) => fail(&join(&v)),
                Err(e) => fail(&e.to_string()),
            }
        }
        _ => {
            eprintln!("dùng: recipe <schema|help|check|dry-run|run> [file.json]");
            2
        }
    };
    std::process::exit(code);
}

fn join(v: &[nz_recipe::Issue]) -> String {
    v.iter().map(|i| i.to_string()).collect::<Vec<_>>().join("\n")
}

fn fail(msg: &str) -> i32 {
    eprintln!("{msg}");
    1
}
