use std::{env, fs, path::PathBuf};

fn main() {
    let manifest = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    let data = manifest.parent().unwrap().join("data");
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());
    let embed_dir = out.join("embedded-data");
    let _ = fs::remove_dir_all(&embed_dir);
    println!("cargo:rerun-if-changed={}", data.display());

    let mut arms = String::new();
    let mut files: Vec<_> = fs::read_dir(&data)
        .map(|entries| {
            entries
                .filter_map(|e| e.ok())
                .filter(|e| e.file_type().map(|t| t.is_file()).unwrap_or(false))
                .collect()
        })
        .unwrap_or_default();
    files.sort_by_key(|e| e.file_name());
    if !files.is_empty() {
        fs::create_dir_all(&embed_dir).unwrap();
    }
    for (index, entry) in files.into_iter().enumerate() {
        let name = entry.file_name().to_string_lossy().into_owned();
        fs::copy(entry.path(), embed_dir.join(format!("{index}.bin"))).unwrap();
        arms.push_str(&format!(
            "        {name:?} => Some(include_bytes!(concat!(env!(\"OUT_DIR\"), \"/embedded-data/{index}.bin\"))),\n"
        ));
    }
    let code = format!(
        "fn embedded(name: &str) -> Option<&'static [u8]> {{\n    match name {{\n{arms}        _ => None,\n    }}\n}}\n"
    );
    fs::write(out.join("embedded_data.rs"), code).unwrap();
    tauri_build::build()
}
