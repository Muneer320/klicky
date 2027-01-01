//! Durable per-user acknowledgement marker for the Windows Raw Input disclosure.
use std::fs::{self, OpenOptions};
use std::io::{self, Read};
use std::os::windows::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use ::windows::Win32::Storage::FileSystem::FILE_FLAG_OPEN_REPARSE_POINT;
use anyhow::{bail, Context, Result};
use serde::{Deserialize, Serialize};

use super::{config, files, Paths};

pub const SCHEMA_VERSION: u32 = 1;
pub const NOTICE_VERSION: u32 = 1;
pub const SECURITY_POLICY_URL: &str = "https://github.com/Muneer320/klicky/blob/master/SECURITY.md";
pub const PRIVACY_POLICY_URL: &str = "https://klicky.muneer320.tech/privacy.html";

const FILE_NAME: &str = "input-notice.json";
const LOCK_NAME: &str = "input-notice.lock";
const TEMP_PREFIX: &str = ".input-notice.json.";
const MAX_BYTES: u64 = 64 * 1024;
const WRITE_TIMEOUT: Duration = Duration::from_secs(3);

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Marker {
    schema_version: u32,
    notice_version: u32,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Status {
    Acknowledged,
    Missing,
    Invalid(String),
}

impl Status {
    pub fn is_acknowledged(&self) -> bool {
        matches!(self, Self::Acknowledged)
    }
}

pub fn marker_path(paths: &Paths) -> PathBuf {
    paths.data_dir().join(FILE_NAME)
}

/// Read-only check: never creates directories, lock files or the marker itself.
/// Missing, corrupt, oversized, unknown-version or reparse-point markers fail closed.
pub fn load(paths: &Paths) -> Status {
    match load_checked(paths) {
        Ok(status) => status,
        Err(error) => Status::Invalid(format!("{error:#}")),
    }
}

fn load_checked(paths: &Paths) -> Result<Status> {
    let data_dir = paths.data_dir();
    match fs::symlink_metadata(data_dir) {
        Ok(metadata) => files::check_metadata(&metadata, data_dir, true)?,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(Status::Missing),
        Err(error) => return Err(error).with_context(|| format!("inspect {}", data_dir.display())),
    }
    let path = marker_path(paths);
    load_file(&path)
}

fn load_file(path: &Path) -> Result<Status> {
    files::check_file_if_present(path)?;
    let file = match OpenOptions::new()
        .read(true)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT.0)
        .open(path)
    {
        Ok(file) => file,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(Status::Missing),
        Err(error) => return Err(error).with_context(|| format!("open {}", path.display())),
    };
    files::check_metadata(&file.metadata()?, path, false)?;
    let mut contents = String::new();
    file.take(MAX_BYTES + 1)
        .read_to_string(&mut contents)
        .with_context(|| format!("read {}", path.display()))?;
    if contents.len() as u64 > MAX_BYTES {
        bail!("keyboard input notice marker exceeds 64 KiB");
    }
    let marker: Marker =
        serde_json::from_str(&contents).with_context(|| format!("parse {}", path.display()))?;
    if marker.schema_version != SCHEMA_VERSION {
        bail!(
            "unsupported keyboard input notice schema version {}",
            marker.schema_version
        );
    }
    if marker.notice_version != NOTICE_VERSION {
        return Ok(Status::Invalid(format!(
            "keyboard input notice updated (found version {}, requires {NOTICE_VERSION})",
            marker.notice_version
        )));
    }
    Ok(Status::Acknowledged)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SaveOutcome {
    Committed,
    CancelledBeforeCommit,
    CommittedDuringCancel,
}

/// Durably record acknowledgement using the same lock and atomic replace guards as config.toml.
#[cfg(test)]
pub fn acknowledge(paths: &Paths) -> Result<()> {
    match acknowledge_cancellable(paths, &|| false)? {
        SaveOutcome::Committed => Ok(()),
        SaveOutcome::CancelledBeforeCommit | SaveOutcome::CommittedDuringCancel => {
            bail!("keyboard input notice save cancelled")
        }
    }
}

/// Cancellation-aware acknowledgement save. Checks cancellation immediately before rename
/// and rolls back a newly created marker (under the writer lock) if cancelled right after rename.
pub fn acknowledge_cancellable(
    paths: &Paths,
    cancelled: &impl Fn() -> bool,
) -> Result<SaveOutcome> {
    if cancelled() {
        return Ok(SaveOutcome::CancelledBeforeCommit);
    }
    let deadline = Instant::now() + WRITE_TIMEOUT;
    paths.ensure_data_dir()?;
    let _writer = files::lock(&paths.data_dir().join(LOCK_NAME), deadline)?;
    if cancelled() {
        return Ok(SaveOutcome::CancelledBeforeCommit);
    }
    paths.ensure_data_dir()?;
    let path = marker_path(paths);
    let prior_missing = matches!(load_file(&path), Ok(Status::Missing));
    let marker = Marker {
        schema_version: SCHEMA_VERSION,
        notice_version: NOTICE_VERSION,
    };
    let bytes = serde_json::to_vec_pretty(&marker).context("serialize keyboard input notice")?;
    let committed =
        config::replace_file_cancellable(&path, &bytes, deadline, TEMP_PREFIX, cancelled)?;
    if !committed {
        return Ok(SaveOutcome::CancelledBeforeCommit);
    }
    if cancelled() {
        if prior_missing
            && fs::remove_file(&path).is_ok()
            && matches!(load_file(&path), Ok(Status::Missing))
        {
            return Ok(SaveOutcome::CancelledBeforeCommit);
        }
        return Ok(SaveOutcome::CommittedDuringCancel);
    }
    match load_file(&path)? {
        Status::Acknowledged => Ok(SaveOutcome::Committed),
        Status::Missing => bail!("keyboard input notice marker missing after save"),
        Status::Invalid(reason) => {
            bail!("keyboard input notice marker failed verification after save: {reason}")
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::windows::TestRoot;

    #[test]
    fn missing_profile_fails_closed_without_creating_files() {
        let root = TestRoot::new();
        let nested = root.0.join("fresh-profile");
        let paths = Paths::isolated(nested.clone());
        assert_eq!(load(&paths), Status::Missing);
        assert!(!nested.exists());
    }

    #[test]
    fn acknowledge_persists_minimal_versioned_json_and_verifies() -> Result<()> {
        let root = TestRoot::new();
        let paths = root.paths();
        assert_eq!(load(&paths), Status::Missing);
        acknowledge(&paths)?;
        assert_eq!(load(&paths), Status::Acknowledged);
        let saved: serde_json::Value = serde_json::from_slice(&fs::read(marker_path(&paths))?)?;
        assert_eq!(
            saved,
            serde_json::json!({
                "schema_version": SCHEMA_VERSION,
                "notice_version": NOTICE_VERSION,
            })
        );
        // Re-acknowledging is idempotent.
        acknowledge(&paths)?;
        assert_eq!(load(&paths), Status::Acknowledged);
        Ok(())
    }

    #[test]
    fn corrupt_extra_fields_old_version_and_oversized_markers_fail_closed() -> Result<()> {
        let root = TestRoot::new();
        let paths = root.paths();
        let path = marker_path(&paths);
        for payload in [
            b"{".to_vec(),
            br#"{"schema_version":2,"notice_version":1}"#.to_vec(),
            br#"{"schema_version":1,"notice_version":0}"#.to_vec(),
            br#"{"schema_version":1,"notice_version":1,"extra":true}"#.to_vec(),
            vec![b' '; MAX_BYTES as usize + 1],
        ] {
            fs::write(&path, &payload)?;
            assert!(
                matches!(load(&paths), Status::Invalid(_)),
                "payload length {} should fail closed",
                payload.len()
            );
            // Read-only load never overwrites the invalid file.
            assert_eq!(fs::read(&path)?, payload);
        }
        Ok(())
    }

    #[test]
    fn directory_at_marker_path_fails_closed() -> Result<()> {
        let root = TestRoot::new();
        let paths = root.paths();
        fs::create_dir(marker_path(&paths))?;
        assert!(matches!(load(&paths), Status::Invalid(_)));
        assert!(acknowledge(&paths).is_err());
        Ok(())
    }

    #[test]
    fn existing_config_without_marker_still_requires_acknowledgement() -> Result<()> {
        let root = TestRoot::new();
        let paths = root.paths();
        let config_bytes = b"sound_pack = 'eg-oreo'\nvolume = 0.5\n";
        fs::write(paths.config_path(), config_bytes)?;
        assert_eq!(load(&paths), Status::Missing);
        acknowledge(&paths)?;
        assert_eq!(load(&paths), Status::Acknowledged);
        assert_eq!(fs::read(paths.config_path())?, config_bytes);
        Ok(())
    }

    #[test]
    fn cancelled_acknowledgement_before_commit_leaves_no_marker() -> Result<()> {
        let root = TestRoot::new();
        let paths = root.paths();
        assert_eq!(
            acknowledge_cancellable(&paths, &|| true)?,
            SaveOutcome::CancelledBeforeCommit
        );
        assert_eq!(load(&paths), Status::Missing);
        assert!(!marker_path(&paths).exists());

        // Flip cancellation on the second check (right before rename / after temp sync).
        let calls = std::cell::Cell::new(0usize);
        let cancel_at_rename = || {
            let n = calls.get();
            calls.set(n + 1);
            n >= 2
        };
        assert_eq!(
            acknowledge_cancellable(&paths, &cancel_at_rename)?,
            SaveOutcome::CancelledBeforeCommit
        );
        assert_eq!(load(&paths), Status::Missing);
        assert!(!marker_path(&paths).exists());
        Ok(())
    }
}
