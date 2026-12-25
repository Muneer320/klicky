//! Pure in-memory per-key sound override resolver over a prepared [`SoundPack`].
//!
//! Validates requests without disk access, decoding, mutation, or PCM copies.
//! Resolved clip entries reuse immutable [`Arc<Vec<i16>>`] buffers from the base
//! pack so callers can swap packs transactionally only after resolution succeeds.

use std::collections::{HashMap, HashSet};
use std::fmt;
use std::sync::Arc;

use super::SoundPack;

/// Case-sensitive canonical physical key identifiers shared by Windows and Unix listeners.
pub const SUPPORTED_PHYSICAL_KEYS: &[&str] = &[
    "Escape",
    "Num1",
    "Num2",
    "Num3",
    "Num4",
    "Num5",
    "Num6",
    "Num7",
    "Num8",
    "Num9",
    "Num0",
    "Minus",
    "Equal",
    "Backspace",
    "Tab",
    "KeyQ",
    "KeyW",
    "KeyE",
    "KeyR",
    "KeyT",
    "KeyY",
    "KeyU",
    "KeyI",
    "KeyO",
    "KeyP",
    "LeftBracket",
    "RightBracket",
    "Return",
    "ControlLeft",
    "KeyA",
    "KeyS",
    "KeyD",
    "KeyF",
    "KeyG",
    "KeyH",
    "KeyJ",
    "KeyK",
    "KeyL",
    "SemiColon",
    "Quote",
    "BackQuote",
    "ShiftLeft",
    "BackSlash",
    "KeyZ",
    "KeyX",
    "KeyC",
    "KeyV",
    "KeyB",
    "KeyN",
    "KeyM",
    "Comma",
    "Dot",
    "Slash",
    "ShiftRight",
    "KpMultiply",
    "Alt",
    "Space",
    "CapsLock",
    "F1",
    "F2",
    "F3",
    "F4",
    "F5",
    "F6",
    "F7",
    "F8",
    "F9",
    "F10",
    "F11",
    "F12",
    "NumLock",
    "ScrollLock",
    "Kp7",
    "Kp8",
    "Kp9",
    "KpMinus",
    "Kp4",
    "Kp5",
    "Kp6",
    "KpPlus",
    "Kp1",
    "Kp2",
    "Kp3",
    "Kp0",
    "KpDelete",
    "KpReturn",
    "ControlRight",
    "KpDivide",
    "PrintScreen",
    "AltGr",
    "Home",
    "UpArrow",
    "PageUp",
    "LeftArrow",
    "RightArrow",
    "End",
    "DownArrow",
    "PageDown",
    "Insert",
    "Delete",
    "Pause",
    "MetaLeft",
    "MetaRight",
    "Function",
];

/// Override mode controlling how omitted keys behave.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OverrideMode {
    /// Remove all overrides and keep the prepared base pack as-is.
    Clear,
    /// Silence every key not explicitly listed; empty entries are invalid.
    Selected,
    /// Preserve base clips for omitted keys; empty entries are valid.
    Fallback,
}

/// Source scope for a clip referenced by an override entry.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OverrideSource {
    /// Silence the target key.
    Silent,
    /// Reuse the original prepared clip for the target key from the base pack.
    OriginalTarget,
    /// Reuse the original prepared clip for another key in the same base pack.
    SameBaseKey { key: String },
    /// Explicitly names another pack (rejected: cross-pack overrides are out of scope).
    ExternalPack { pack: String, key: String },
}

/// One ordered override entry targeting a single physical key identifier.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OverrideEntry {
    pub target_key: String,
    pub source: OverrideSource,
}

/// Pure in-memory override request over a prepared base pack.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OverrideRequest {
    pub mode: OverrideMode,
    /// Must be `None` for [`OverrideMode::Clear`] (even `Some(vec![])` is invalid)
    /// and `Some(...)` for [`OverrideMode::Selected`] and [`OverrideMode::Fallback`].
    pub entries: Option<Vec<OverrideEntry>>,
}

/// Resolved per-key mapping reusing immutable PCM buffers from the base pack.
#[derive(Debug, Clone)]
pub struct ResolvedKeySounds {
    pub mode: OverrideMode,
    pub samples: HashMap<String, Option<Arc<Vec<i16>>>>,
}

/// Deterministic validation error carrying entry index and offending identity where applicable.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OverrideError {
    ClearWithEntries,
    MissingEntries {
        mode: OverrideMode,
    },
    EmptySelected,
    TooManyEntries {
        count: usize,
        max: usize,
    },
    UnknownTarget {
        index: usize,
        target: String,
    },
    DuplicateTarget {
        index: usize,
        target: String,
    },
    UnsupportedSourceScope {
        index: usize,
        target: String,
        pack: String,
        key: String,
    },
    UnsupportedSourceKey {
        index: usize,
        target: String,
        source_key: String,
    },
    MissingClip {
        index: usize,
        target: String,
        source_key: String,
    },
    EmptyClip {
        index: usize,
        target: String,
        source_key: String,
    },
}

impl fmt::Display for OverrideError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::ClearWithEntries => {
                write!(
                    f,
                    "clear override request must not include an entries field"
                )
            }
            Self::MissingEntries { mode } => {
                write!(f, "{mode:?} override request requires an entries field")
            }
            Self::EmptySelected => {
                write!(f, "selected override mode requires at least one entry")
            }
            Self::TooManyEntries { count, max } => {
                write!(f, "override entry count {count} exceeds maximum {max}")
            }
            Self::UnknownTarget { index, target } => {
                write!(f, "entry {index}: unknown physical target key '{target}'")
            }
            Self::DuplicateTarget { index, target } => {
                write!(f, "entry {index}: duplicate target key '{target}'")
            }
            Self::UnsupportedSourceScope {
                index,
                target,
                pack,
                key,
            } => write!(
                f,
                "entry {index} ({target}): unsupported cross-pack source '{pack}:{key}'"
            ),
            Self::UnsupportedSourceKey {
                index,
                target,
                source_key,
            } => write!(
                f,
                "entry {index} ({target}): unsupported source key '{source_key}'"
            ),
            Self::MissingClip {
                index,
                target,
                source_key,
            } => write!(
                f,
                "entry {index} ({target}): source clip '{source_key}' not found in base pack"
            ),
            Self::EmptyClip {
                index,
                target,
                source_key,
            } => write!(
                f,
                "entry {index} ({target}): source clip '{source_key}' is empty"
            ),
        }
    }
}

impl std::error::Error for OverrideError {}

fn is_supported_key(key: &str) -> bool {
    SUPPORTED_PHYSICAL_KEYS.contains(&key)
}

fn require_non_empty_clip(
    base: &SoundPack,
    index: usize,
    target: &str,
    source_key: &str,
) -> Result<Arc<Vec<i16>>, OverrideError> {
    let Some(buffer) = base.samples.get(source_key) else {
        return Err(OverrideError::MissingClip {
            index,
            target: target.to_string(),
            source_key: source_key.to_string(),
        });
    };
    if buffer.is_empty() {
        return Err(OverrideError::EmptyClip {
            index,
            target: target.to_string(),
            source_key: source_key.to_string(),
        });
    }
    Ok(Arc::clone(buffer))
}

/// Resolve an [`OverrideRequest`] against an already-prepared [`SoundPack`].
///
/// Validation order:
/// 1. Mode and request shape (`Clear` forbids `entries`; other modes require it; `Selected` forbids empty).
/// 2. Entry count bound (`<= SUPPORTED_PHYSICAL_KEYS.len()` before allocating result maps).
/// 3. Per entry in request order: target identity, duplicate target, source scope, clip existence and non-emptiness.
///
/// Never returns a partial mapping and never copies PCM data.
pub fn resolve_overrides(
    base: &SoundPack,
    request: &OverrideRequest,
) -> Result<ResolvedKeySounds, OverrideError> {
    let max_keys = SUPPORTED_PHYSICAL_KEYS.len();

    let entries = match (request.mode, request.entries.as_deref()) {
        (OverrideMode::Clear, Some(_)) => return Err(OverrideError::ClearWithEntries),
        (OverrideMode::Clear, None) => {
            let mut samples = HashMap::with_capacity(base.samples.len());
            for (key, buffer) in &base.samples {
                samples.insert(key.clone(), Some(Arc::clone(buffer)));
            }
            return Ok(ResolvedKeySounds {
                mode: OverrideMode::Clear,
                samples,
            });
        }
        (mode, None) => return Err(OverrideError::MissingEntries { mode }),
        (OverrideMode::Selected, Some(list)) if list.is_empty() => {
            return Err(OverrideError::EmptySelected);
        }
        (_, Some(list)) => list,
    };

    if entries.len() > max_keys {
        return Err(OverrideError::TooManyEntries {
            count: entries.len(),
            max: max_keys,
        });
    }

    // Validate every entry in request order before allocating the resolved mapping.
    let mut seen_targets = HashSet::with_capacity(entries.len());
    let mut resolved_entries: Vec<(&str, Option<Arc<Vec<i16>>>)> =
        Vec::with_capacity(entries.len());

    for (index, entry) in entries.iter().enumerate() {
        let target = entry.target_key.as_str();
        if !is_supported_key(target) {
            return Err(OverrideError::UnknownTarget {
                index,
                target: target.to_string(),
            });
        }
        if !seen_targets.insert(target) {
            return Err(OverrideError::DuplicateTarget {
                index,
                target: target.to_string(),
            });
        }

        let clip = match &entry.source {
            OverrideSource::Silent => None,
            OverrideSource::OriginalTarget => {
                Some(require_non_empty_clip(base, index, target, target)?)
            }
            OverrideSource::SameBaseKey { key } => {
                if !is_supported_key(key) {
                    return Err(OverrideError::UnsupportedSourceKey {
                        index,
                        target: target.to_string(),
                        source_key: key.clone(),
                    });
                }
                Some(require_non_empty_clip(base, index, target, key)?)
            }
            OverrideSource::ExternalPack { pack, key } => {
                return Err(OverrideError::UnsupportedSourceScope {
                    index,
                    target: target.to_string(),
                    pack: pack.clone(),
                    key: key.clone(),
                });
            }
        };

        resolved_entries.push((target, clip));
    }

    let mut samples = match request.mode {
        OverrideMode::Fallback => {
            let mut map = HashMap::with_capacity(base.samples.len().max(resolved_entries.len()));
            for (key, buffer) in &base.samples {
                map.insert(key.clone(), Some(Arc::clone(buffer)));
            }
            map
        }
        OverrideMode::Selected => {
            let mut map = HashMap::with_capacity(max_keys);
            for &key in SUPPORTED_PHYSICAL_KEYS {
                map.insert(key.to_string(), None);
            }
            map
        }
        OverrideMode::Clear => unreachable!("handled above"),
    };

    for (target, clip) in resolved_entries {
        samples.insert(target.to_string(), clip);
    }

    Ok(ResolvedKeySounds {
        mode: request.mode,
        samples,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pack_with(entries: &[(&str, Vec<i16>)]) -> SoundPack {
        let mut samples = HashMap::new();
        for (key, pcm) in entries {
            samples.insert((*key).to_string(), Arc::new(pcm.clone()));
        }
        SoundPack {
            samples,
            channels: 1,
            sample_rate: 48_000,
        }
    }

    fn base_pack() -> SoundPack {
        pack_with(&[
            ("KeyA", vec![1, 2, 3]),
            ("KeyB", vec![4, 5, 6]),
            ("Return", vec![10, 11]),
            ("KpReturn", vec![20, 21]),
        ])
    }

    fn assert_matches_base(resolved: &ResolvedKeySounds, base: &SoundPack) {
        let actual_keys: HashSet<&str> = resolved.samples.keys().map(String::as_str).collect();
        let expected_keys: HashSet<&str> = base.samples.keys().map(String::as_str).collect();
        assert_eq!(actual_keys, expected_keys);
        for (key, expected) in &base.samples {
            let actual = resolved
                .samples
                .get(key)
                .and_then(Option::as_ref)
                .expect("base key must resolve to its clip");
            assert!(Arc::ptr_eq(actual, expected), "buffer mismatch for {key}");
        }
    }

    #[test]
    fn clear_preserves_base_buffers_and_rejects_entries() {
        let base = base_pack();
        let ok = resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Clear,
                entries: None,
            },
        )
        .expect("clear without entries succeeds");
        assert_matches_base(&ok, &base);

        let err = resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Clear,
                entries: Some(vec![]),
            },
        )
        .unwrap_err();
        assert_eq!(err, OverrideError::ClearWithEntries);
    }

    #[test]
    fn missing_and_empty_entries_shape_rules() {
        let base = base_pack();
        assert_eq!(
            resolve_overrides(
                &base,
                &OverrideRequest {
                    mode: OverrideMode::Selected,
                    entries: None,
                },
            )
            .unwrap_err(),
            OverrideError::MissingEntries {
                mode: OverrideMode::Selected
            }
        );
        assert_eq!(
            resolve_overrides(
                &base,
                &OverrideRequest {
                    mode: OverrideMode::Fallback,
                    entries: None,
                },
            )
            .unwrap_err(),
            OverrideError::MissingEntries {
                mode: OverrideMode::Fallback
            }
        );
        assert_eq!(
            resolve_overrides(
                &base,
                &OverrideRequest {
                    mode: OverrideMode::Selected,
                    entries: Some(vec![]),
                },
            )
            .unwrap_err(),
            OverrideError::EmptySelected
        );

        let fallback = resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Fallback,
                entries: Some(vec![]),
            },
        )
        .expect("empty fallback is valid");
        assert_matches_base(&fallback, &base);
    }

    #[test]
    fn selected_silences_omitted_and_allows_all_silent() {
        let base = base_pack();
        let resolved = resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Selected,
                entries: Some(vec![OverrideEntry {
                    target_key: "KeyA".into(),
                    source: OverrideSource::Silent,
                }]),
            },
        )
        .expect("all-silent selected is valid");
        let actual_keys: HashSet<&str> = resolved.samples.keys().map(String::as_str).collect();
        let expected_keys: HashSet<&str> = SUPPORTED_PHYSICAL_KEYS.iter().copied().collect();
        assert_eq!(actual_keys, expected_keys);
        assert!(resolved.samples.values().all(Option::is_none));
    }

    #[test]
    fn exact_max_count_passes_and_one_over_fails() {
        let base = base_pack();
        let exact: Vec<OverrideEntry> = SUPPORTED_PHYSICAL_KEYS
            .iter()
            .map(|key| OverrideEntry {
                target_key: (*key).to_string(),
                source: OverrideSource::Silent,
            })
            .collect();
        assert!(resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Fallback,
                entries: Some(exact.clone()),
            },
        )
        .is_ok());

        let mut over = exact;
        over.push(OverrideEntry {
            target_key: "KeyA".into(),
            source: OverrideSource::Silent,
        });
        assert_eq!(
            resolve_overrides(
                &base,
                &OverrideRequest {
                    mode: OverrideMode::Fallback,
                    entries: Some(over),
                },
            )
            .unwrap_err(),
            OverrideError::TooManyEntries {
                count: SUPPORTED_PHYSICAL_KEYS.len() + 1,
                max: SUPPORTED_PHYSICAL_KEYS.len(),
            }
        );
    }

    #[test]
    fn case_sensitive_ids_and_distinct_return_keys() {
        let base = base_pack();
        assert_eq!(
            resolve_overrides(
                &base,
                &OverrideRequest {
                    mode: OverrideMode::Fallback,
                    entries: Some(vec![OverrideEntry {
                        target_key: "return".into(),
                        source: OverrideSource::Silent,
                    }]),
                },
            )
            .unwrap_err(),
            OverrideError::UnknownTarget {
                index: 0,
                target: "return".into(),
            }
        );

        let resolved = resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Fallback,
                entries: Some(vec![
                    OverrideEntry {
                        target_key: "Return".into(),
                        source: OverrideSource::SameBaseKey {
                            key: "KpReturn".into(),
                        },
                    },
                    OverrideEntry {
                        target_key: "KpReturn".into(),
                        source: OverrideSource::Silent,
                    },
                ]),
            },
        )
        .expect("Return and KpReturn are distinct and do not chain");
        // Return must resolve to base KpReturn, not through KpReturn's Silent override.
        assert!(Arc::ptr_eq(
            resolved.samples.get("Return").unwrap().as_ref().unwrap(),
            base.samples.get("KpReturn").unwrap()
        ));
        assert!(resolved.samples.get("KpReturn").unwrap().is_none());
        assert!(Arc::ptr_eq(
            resolved.samples.get("KeyA").unwrap().as_ref().unwrap(),
            base.samples.get("KeyA").unwrap()
        ));
        assert!(Arc::ptr_eq(
            resolved.samples.get("KeyB").unwrap().as_ref().unwrap(),
            base.samples.get("KeyB").unwrap()
        ));
    }

    #[test]
    fn deterministic_validation_order_and_source_errors() {
        let base = pack_with(&[("KeyA", vec![1, 2]), ("KeyB", vec![])]);

        // Entry 0 duplicate appears at index 1 before entry 2's unsupported scope.
        let dup = resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Fallback,
                entries: Some(vec![
                    OverrideEntry {
                        target_key: "KeyA".into(),
                        source: OverrideSource::OriginalTarget,
                    },
                    OverrideEntry {
                        target_key: "KeyA".into(),
                        source: OverrideSource::Silent,
                    },
                    OverrideEntry {
                        target_key: "KeyB".into(),
                        source: OverrideSource::ExternalPack {
                            pack: "other".into(),
                            key: "KeyA".into(),
                        },
                    },
                ]),
            },
        )
        .unwrap_err();
        assert_eq!(
            dup,
            OverrideError::DuplicateTarget {
                index: 1,
                target: "KeyA".into(),
            }
        );

        let external = resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Fallback,
                entries: Some(vec![OverrideEntry {
                    target_key: "KeyA".into(),
                    source: OverrideSource::ExternalPack {
                        pack: "other".into(),
                        key: "KeyA".into(),
                    },
                }]),
            },
        )
        .unwrap_err();
        assert_eq!(
            external,
            OverrideError::UnsupportedSourceScope {
                index: 0,
                target: "KeyA".into(),
                pack: "other".into(),
                key: "KeyA".into(),
            }
        );

        let base_with_noncanonical =
            pack_with(&[("KeyA", vec![1, 2]), ("noncanonical", vec![3, 4])]);
        let unsupported_src = resolve_overrides(
            &base_with_noncanonical,
            &OverrideRequest {
                mode: OverrideMode::Fallback,
                entries: Some(vec![OverrideEntry {
                    target_key: "KeyA".into(),
                    source: OverrideSource::SameBaseKey {
                        key: "noncanonical".into(),
                    },
                }]),
            },
        )
        .unwrap_err();
        assert_eq!(
            unsupported_src,
            OverrideError::UnsupportedSourceKey {
                index: 0,
                target: "KeyA".into(),
                source_key: "noncanonical".into(),
            }
        );

        let missing = resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Fallback,
                entries: Some(vec![OverrideEntry {
                    target_key: "KeyA".into(),
                    source: OverrideSource::SameBaseKey { key: "KeyZ".into() },
                }]),
            },
        )
        .unwrap_err();
        assert_eq!(
            missing,
            OverrideError::MissingClip {
                index: 0,
                target: "KeyA".into(),
                source_key: "KeyZ".into(),
            }
        );

        let empty_clip = resolve_overrides(
            &base,
            &OverrideRequest {
                mode: OverrideMode::Fallback,
                entries: Some(vec![OverrideEntry {
                    target_key: "KeyA".into(),
                    source: OverrideSource::SameBaseKey { key: "KeyB".into() },
                }]),
            },
        )
        .unwrap_err();
        assert_eq!(
            empty_clip,
            OverrideError::EmptyClip {
                index: 0,
                target: "KeyA".into(),
                source_key: "KeyB".into(),
            }
        );
    }

    #[test]
    fn failed_replacement_base_leaves_prior_state_and_buffers_unchanged() {
        let initial_base = base_pack();
        let request = OverrideRequest {
            mode: OverrideMode::Selected,
            entries: Some(vec![OverrideEntry {
                target_key: "KeyA".into(),
                source: OverrideSource::SameBaseKey { key: "KeyB".into() },
            }]),
        };
        let active = resolve_overrides(&initial_base, &request).expect("initial resolve succeeds");
        let replacement_base = pack_with(&[("KeyA", vec![9, 9])]);

        let failed = resolve_overrides(&replacement_base, &request);
        assert_eq!(
            failed.unwrap_err(),
            OverrideError::MissingClip {
                index: 0,
                target: "KeyA".into(),
                source_key: "KeyB".into(),
            }
        );
        // Prior resolved mapping and Arc buffer remain untouched.
        assert!(Arc::ptr_eq(
            active.samples.get("KeyA").unwrap().as_ref().unwrap(),
            initial_base.samples.get("KeyB").unwrap()
        ));
    }
}
