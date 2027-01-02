#![cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]

use std::process::Command;

#[cfg(any(target_os = "linux", target_os = "macos"))]
use serde_json::{json, Value};

fn list_cmd() -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_klicky"));
    cmd.arg("list").env_remove("KLICKY_SYSTEM_SOUNDS_DIR");
    cmd
}

#[cfg(any(target_os = "linux", target_os = "macos"))]
fn isolated_home(tag: &str) -> (std::path::PathBuf, std::path::PathBuf, std::path::PathBuf) {
    let home = std::env::temp_dir().join(format!("klicky-list-{tag}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&home);
    #[cfg(target_os = "linux")]
    let app_dir = home.join("config/klicky");
    #[cfg(target_os = "macos")]
    let app_dir = home.join("Library/Application Support/klicky");
    let bundled = home.join("bundled-sounds");
    (home, app_dir, bundled)
}

#[cfg(any(target_os = "linux", target_os = "macos"))]
#[test]
fn empty_roots_emit_versioned_empty_array_and_keep_plain_output() {
    let (home, _app_dir, bundled) = isolated_home("empty");
    let configure = |cmd: &mut Command| {
        cmd.env("HOME", &home)
            .env("XDG_CONFIG_HOME", home.join("config"))
            .env("XDG_RUNTIME_DIR", home.join("runtime"))
            .env("KLICKY_SYSTEM_SOUNDS_DIR", &bundled);
    };

    let mut plain_cmd = list_cmd();
    configure(&mut plain_cmd);
    let plain = plain_cmd.output().unwrap();
    assert!(plain.status.success(), "{plain:?}");
    assert_eq!(
        String::from_utf8(plain.stdout).unwrap(),
        "No sound packs found\n"
    );
    assert!(plain.stderr.is_empty());

    let mut json_cmd = list_cmd();
    configure(&mut json_cmd);
    json_cmd.arg("--json");
    let output = json_cmd.output().unwrap();
    assert!(output.status.success(), "{output:?}");
    assert_eq!(
        String::from_utf8(output.stdout).unwrap(),
        "{\"schema_version\":1,\"packs\":[]}\n"
    );
    assert!(output.stderr.is_empty());
    // Offline listing must never create missing directories or config files.
    assert!(!home.exists());
}

#[cfg(any(target_os = "linux", target_os = "macos"))]
#[test]
fn lists_multiple_packs_overrides_escaped_names_and_ignores_bad_config_in_json() {
    let (home, app_dir, bundled) = isolated_home("multi");
    let user_sounds = app_dir.join("sounds");
    let escaped_name = r#"Mój "pack"\one"#;
    std::fs::create_dir_all(user_sounds.join(escaped_name)).unwrap();
    std::fs::create_dir_all(user_sounds.join("alpha")).unwrap();
    std::fs::create_dir_all(bundled.join("alpha")).unwrap();
    std::fs::create_dir_all(bundled.join("spaced pack")).unwrap();
    std::fs::write(user_sounds.join("not-a-pack.txt"), b"ignore").unwrap();
    // Broken config must not affect read-only `list --json`.
    std::fs::write(app_dir.join("config.toml"), b"this is = [invalid toml").unwrap();

    let json_output = list_cmd()
        .arg("--json")
        .env("HOME", &home)
        .env("XDG_CONFIG_HOME", home.join("config"))
        .env("XDG_RUNTIME_DIR", home.join("runtime"))
        .env("KLICKY_SYSTEM_SOUNDS_DIR", &bundled)
        .output()
        .unwrap();
    assert!(json_output.status.success(), "{json_output:?}");
    let stdout = String::from_utf8(json_output.stdout).unwrap();
    assert!(stdout.starts_with(r#"{"schema_version":1,"packs":["#));
    let parsed: Value = serde_json::from_str(&stdout).unwrap();
    assert_eq!(
        parsed,
        json!({
            "schema_version": 1,
            "packs": [escaped_name, "alpha", "spaced pack"],
        })
    );
    assert!(json_output.stderr.is_empty());

    // Plain `list` stays byte-for-byte identical when config is valid.
    std::fs::write(
        app_dir.join("config.toml"),
        b"sound_pack = \"alpha\"\nvolume = 0.5\n",
    )
    .unwrap();
    let plain_output = list_cmd()
        .env("HOME", &home)
        .env("XDG_CONFIG_HOME", home.join("config"))
        .env("XDG_RUNTIME_DIR", home.join("runtime"))
        .env("KLICKY_SYSTEM_SOUNDS_DIR", &bundled)
        .output()
        .unwrap();
    let _ = std::fs::remove_dir_all(&home);
    assert!(plain_output.status.success(), "{plain_output:?}");
    assert_eq!(
        String::from_utf8(plain_output.stdout).unwrap(),
        format!("  {escaped_name}\n  alpha (active)\n  spaced pack\n")
    );
}

#[cfg(unix)]
#[test]
fn unreadable_root_exits_nonzero_without_partial_json() {
    use std::os::unix::fs::PermissionsExt;

    // Skip when running as root (chmod 000 still allows directory reads).
    if unsafe { libc::geteuid() } == 0 {
        return;
    }

    let (home, app_dir, bundled) = isolated_home("unreadable");
    // Put a visible user pack first so early output would trip the empty-stdout assertion.
    std::fs::create_dir_all(app_dir.join("sounds/visible")).unwrap();
    std::fs::create_dir_all(&bundled).unwrap();
    let original = std::fs::metadata(&bundled).unwrap().permissions();
    let mut blocked = original.clone();
    blocked.set_mode(0o000);
    std::fs::set_permissions(&bundled, blocked).unwrap();

    let output = list_cmd()
        .arg("--json")
        .env("HOME", &home)
        .env("XDG_CONFIG_HOME", home.join("config"))
        .env("XDG_RUNTIME_DIR", home.join("runtime"))
        .env("KLICKY_SYSTEM_SOUNDS_DIR", &bundled)
        .output()
        .unwrap();

    std::fs::set_permissions(&bundled, original).unwrap();
    let _ = std::fs::remove_dir_all(&home);

    assert!(!output.status.success(), "{output:?}");
    assert!(
        output.stdout.is_empty(),
        "unexpected stdout: {:?}",
        output.stdout
    );
    assert!(!output.stderr.is_empty(), "expected stderr diagnostic");
}

#[cfg(target_os = "windows")]
#[test]
fn windows_invalid_system_sounds_override_never_prints_partial_json() {
    let output = list_cmd()
        .arg("--json")
        .env("KLICKY_SYSTEM_SOUNDS_DIR", "relative")
        .output()
        .unwrap();
    assert!(!output.status.success(), "{output:?}");
    assert!(
        output.stdout.is_empty(),
        "unexpected stdout: {:?}",
        output.stdout
    );
    assert!(!output.stderr.is_empty(), "expected stderr diagnostic");
}
