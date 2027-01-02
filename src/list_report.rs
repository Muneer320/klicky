//! Schema-versioned JSON formatting for `klicky list --json`.
//! Only available pack folder names belong here; never serialize paths or runtime IDs.

use anyhow::Result;
use serde::Serialize;

#[derive(Serialize)]
struct PackListReport<'a> {
    schema_version: u8,
    packs: &'a [String],
}

pub(crate) fn format_json(packs: &[String]) -> Result<String> {
    Ok(serde_json::to_string(&PackListReport {
        schema_version: 1,
        packs,
    })?)
}

pub(crate) fn print_json(packs: &[String]) -> Result<()> {
    println!("{}", format_json(packs)?);
    Ok(())
}

#[cfg(any(target_os = "linux", target_os = "macos"))]
pub(crate) fn run_unix_json() -> Result<()> {
    let packs = crate::config::available_sound_packs(&crate::config::sound_roots())?;
    print_json(&packs)
}

#[cfg(target_os = "windows")]
pub(crate) fn run_windows_json() -> Result<()> {
    let packs = crate::windows::Paths::discover()?.available_sound_packs()?;
    print_json(&packs)
}

#[cfg(test)]
mod tests {
    use super::format_json;
    use serde_json::{json, Value};

    #[test]
    fn json_format_is_versioned_empty_array_when_no_packs_exist() {
        let output = format_json(&[]).unwrap();
        assert_eq!(output, r#"{"schema_version":1,"packs":[]}"#);
    }

    #[test]
    fn json_format_escapes_quotes_backslashes_and_unicode_without_losing_order() {
        let packs = vec![
            r#"Mój "pack"\alpha"#.to_string(),
            "spaced pack".to_string(),
            "zebra".to_string(),
        ];
        let output = format_json(&packs).unwrap();
        let parsed: Value = serde_json::from_str(&output).unwrap();
        assert_eq!(
            parsed,
            json!({
                "schema_version": 1,
                "packs": [
                    "Mój \"pack\"\\alpha",
                    "spaced pack",
                    "zebra",
                ],
            })
        );
        assert!(output.starts_with(r#"{"schema_version":1,"packs":["#));
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn windows_isolated_roots_report_empty_multi_unicode_and_overrides() -> anyhow::Result<()> {
        struct EnvGuard {
            key: &'static str,
            previous: Option<std::ffi::OsString>,
        }

        impl EnvGuard {
            fn set(key: &'static str, value: &std::path::Path) -> Self {
                let previous = std::env::var_os(key);
                std::env::set_var(key, value);
                Self { key, previous }
            }
        }

        impl Drop for EnvGuard {
            fn drop(&mut self) {
                match &self.previous {
                    Some(val) => std::env::set_var(self.key, val),
                    None => std::env::remove_var(self.key),
                }
            }
        }

        let base =
            std::env::temp_dir().join(format!("klicky-list-json-win-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let paths = crate::windows::Paths::isolated(base.clone());
        let user_sounds = base.join("sounds");
        let bundled = base.join("bundled");

        // Empty when no roots exist (isolate KLICKY_SYSTEM_SOUNDS_DIR first)
        let env_guard = EnvGuard::set("KLICKY_SYSTEM_SOUNDS_DIR", &bundled);
        let empty = paths.available_sound_packs();
        assert_eq!(format_json(&empty?)?, r#"{"schema_version":1,"packs":[]}"#);

        // Create user and bundled packs with Unicode, spaces, and case-insensitive override
        std::fs::create_dir_all(user_sounds.join("Mój pack"))?;
        std::fs::create_dir_all(user_sounds.join("Shared"))?;
        std::fs::create_dir_all(bundled.join("shared"))?;
        std::fs::create_dir_all(bundled.join("beta"))?;
        // A plain file is not a pack directory
        std::fs::write(user_sounds.join("ignore-me.txt"), b"x")?;

        let result = paths.available_sound_packs();
        drop(env_guard);
        let _ = std::fs::remove_dir_all(&base);

        let packs = result?;
        assert_eq!(packs, vec!["Mój pack", "Shared", "beta"]);
        let output = format_json(&packs)?;
        assert_eq!(
            serde_json::from_str::<Value>(&output)?,
            json!({
                "schema_version": 1,
                "packs": ["Mój pack", "Shared", "beta"],
            })
        );
        Ok(())
    }
}
