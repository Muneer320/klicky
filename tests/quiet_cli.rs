use std::process::Command;

fn cli() -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_klicky"));
    cmd.arg("quiet");
    cmd
}

#[test]
fn quiet_help_and_invalid_minutes_do_not_contact_the_engine() {
    let help = cli().arg("--help").output().unwrap();
    assert!(help.status.success());
    let text = String::from_utf8(help.stdout).unwrap();
    for action in ["status", "toggle-pause", "snooze", "cancel-snooze"] {
        assert!(text.contains(action));
    }
    for minutes in ["0", "1441", "-1", "1.5", "18446744073709551616"] {
        let out = cli().args(["snooze", minutes]).output().unwrap();
        assert_eq!(out.status.code(), Some(2));
        assert!(out.stdout.is_empty());
    }
}

#[cfg(unix)]
mod unix {
    use super::*;
    use serde_json::{json, Value};
    use std::io::{BufRead, BufReader, Write};
    use std::os::unix::net::UnixListener;
    use std::time::{Duration, Instant};
    use std::{fs, thread};

    #[test]
    fn quiet_roundtrips_and_fails_closed() {
        let home = std::path::PathBuf::from(format!("/tmp/kq-{}", std::process::id()));
        fs::create_dir(&home).unwrap();
        let dir = if cfg!(target_os = "macos") {
            home.join("Library/Application Support/klicky/run")
        } else {
            home.join("klicky")
        };
        let run = |args: &[&str]| {
            cli()
                .args(args)
                .env("HOME", &home)
                .env("XDG_RUNTIME_DIR", &home)
                .env("XDG_CONFIG_HOME", &home)
                .output()
                .unwrap()
        };
        let stopped = run(&["status"]);
        assert!(!stopped.status.success() && stopped.stdout.is_empty());
        assert!(!dir.exists());
        fs::create_dir_all(&dir).unwrap();
        let pid = std::process::id();
        fs::write(dir.join("klicky.pid"), pid.to_string()).unwrap();
        let listener = UnixListener::bind(dir.join("klicky.sock")).unwrap();
        listener.set_nonblocking(true).unwrap();
        let exchange = |args: &[&str], reply: Option<Value>| {
            thread::scope(|scope| {
                let child = scope.spawn(|| run(args));
                let end = Instant::now() + Duration::from_secs(5);
                let mut socket = loop {
                    match listener.accept() {
                        Ok((s, _)) => break s,
                        Err(e)
                            if e.kind() == std::io::ErrorKind::WouldBlock
                                && Instant::now() < end =>
                        {
                            thread::sleep(Duration::from_millis(10))
                        }
                        Err(e) => panic!("missing request {args:?}: {e}"),
                    }
                };
                socket.set_nonblocking(false).unwrap();
                socket
                    .set_read_timeout(Some(Duration::from_secs(4)))
                    .unwrap();
                let mut line = String::new();
                BufReader::new(&socket).read_line(&mut line).unwrap();
                let request: Value = serde_json::from_str(&line).unwrap();
                let mut expected = json!({"action":args[0].replace('-',"_")});
                if args.len() == 2 {
                    expected["minutes"] = json!(args[1].parse::<u64>().unwrap());
                }
                assert_eq!(request, json!({"Quiet":{"command":expected}}));
                if let Some(value) = reply {
                    writeln!(socket, "{value}").unwrap();
                }
                let out = child.join().unwrap();
                assert!(listener.accept().is_err(), "unexpected retry");
                out
            })
        };
        for args in [
            &["status"][..],
            &["snooze", "1"],
            &["snooze", "1440"],
            &["toggle-pause"],
            &["cancel-snooze"],
        ] {
            let snoozed = args[0] == "snooze";
            let status = json!({"schema_version":1,"reasons":{"manual_paused":true,"microphone":true,"snoozed":snoozed},"snooze_remaining_ms":snoozed.then_some(500)});
            let out = exchange(args, Some(json!({"pid":pid,"quiet":status})));
            assert!(out.status.success(), "{out:?}");
            assert_eq!(
                serde_json::from_slice::<Value>(&out.stdout).unwrap(),
                status
            );
        }
        for reply in [
            Some(json!({"pid":pid})),
            Some(json!({"pid":pid,"quiet":{}})),
            Some(json!({"pid":pid,"error":"unsupported"})),
            None,
        ] {
            let out = exchange(&["toggle-pause"], reply);
            assert!(!out.status.success() && out.stdout.is_empty());
            assert!(String::from_utf8_lossy(&out.stderr).contains("quiet status"));
        }
        fs::remove_dir_all(home).unwrap();
    }
}
