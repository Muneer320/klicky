//! Resolve physical key overrides against one immutable, already prepared pack.

use super::SoundPack;
use std::collections::{HashMap, HashSet};
use std::sync::Arc;

// Platform-neutral names from the sound pack guide and tools/build_sound_pack.py.
#[rustfmt::skip]
const KEYS: &[&str] = &[
    "Alt", "AltGr", "BackQuote", "BackSlash", "Backspace", "CapsLock", "Comma", "ControlLeft",
    "ControlRight", "Delete", "Dot", "DownArrow", "End", "Equal", "Escape", "F1", "F10", "F11",
    "F12", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "Function", "Home", "Insert", "KeyA",
    "KeyB", "KeyC", "KeyD", "KeyE", "KeyF", "KeyG", "KeyH", "KeyI", "KeyJ", "KeyK", "KeyL",
    "KeyM", "KeyN", "KeyO", "KeyP", "KeyQ", "KeyR", "KeyS", "KeyT", "KeyU", "KeyV", "KeyW",
    "KeyX", "KeyY", "KeyZ", "Kp0", "Kp1", "Kp2", "Kp3", "Kp4", "Kp5", "Kp6", "Kp7", "Kp8", "Kp9",
    "KpDelete", "KpDivide", "KpMinus", "KpMultiply", "KpPlus", "KpReturn", "LeftArrow",
    "LeftBracket", "MetaLeft", "MetaRight", "Minus", "Num0", "Num1", "Num2", "Num3", "Num4",
    "Num5", "Num6", "Num7", "Num8", "Num9", "NumLock", "PageDown", "PageUp", "Pause",
    "PrintScreen", "Quote", "Return", "RightArrow", "RightBracket", "ScrollLock", "SemiColon",
    "ShiftLeft", "ShiftRight", "Slash", "Space", "Tab", "UpArrow",
];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Source<'a> {
    Silent,
    Base,
    Clip(&'a str),
    CrossPack(&'a str),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Request<'a> {
    pub mode: &'a str,
    pub entries: Option<&'a [(&'a str, Source<'a>)]>,
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum Error<'a> {
    InvalidMode(&'a str),
    InvalidShape,
    EmptySelection,
    TooManyEntries(usize),
    UnknownKey(usize, &'a str),
    DuplicateKey(usize, &'a str),
    UnsupportedSource(usize, &'a str),
    MissingClip(usize, &'a str),
}

pub(crate) type Mapping = HashMap<String, Arc<Vec<i16>>>;

/// Build a separate candidate. No lookup can observe a previous override.
pub(crate) fn resolve<'a>(base: &SoundPack, request: Request<'a>) -> Result<Mapping, Error<'a>> {
    let entries = match (request.mode, request.entries) {
        ("clear", None) => return Ok(base.samples.clone()),
        ("selected", Some([])) => return Err(Error::EmptySelection),
        ("selected" | "fallback", Some(entries)) => entries,
        ("selected" | "fallback" | "clear", _) => return Err(Error::InvalidShape),
        (mode, _) => return Err(Error::InvalidMode(mode)),
    };
    if entries.len() > KEYS.len() {
        return Err(Error::TooManyEntries(entries.len()));
    }

    let mut seen = HashSet::with_capacity(entries.len());
    let mut resolved = if request.mode == "fallback" {
        base.samples.clone()
    } else {
        Mapping::with_capacity(entries.len())
    };
    for (index, &(target, source)) in entries.iter().enumerate() {
        if KEYS.binary_search(&target).is_err() {
            return Err(Error::UnknownKey(index, target));
        }
        if !seen.insert(target) {
            return Err(Error::DuplicateKey(index, target));
        }
        let id = match source {
            Source::Silent => {
                resolved.remove(target);
                continue;
            }
            Source::Base => target,
            Source::Clip(id) => id,
            Source::CrossPack(id) => return Err(Error::UnsupportedSource(index, id)),
        };
        let clip = base
            .samples
            .get(id)
            .filter(|clip| !clip.is_empty())
            .ok_or(Error::MissingClip(index, id))?;
        resolved.insert(target.to_owned(), Arc::clone(clip));
    }
    Ok(resolved)
}

#[cfg(test)]
mod tests {
    use super::{Error::*, Source::*, *};

    fn pack() -> SoundPack {
        SoundPack {
            samples: [("Return", vec![1]), ("Space", vec![2]), ("Tab", vec![])]
                .into_iter()
                .map(|(key, pcm)| (key.to_owned(), Arc::new(pcm)))
                .collect(),
            channels: 1,
            sample_rate: 44100,
        }
    }

    fn selected<'a>(entries: &'a [(&'a str, Source<'a>)]) -> Request<'a> {
        Request {
            mode: "selected",
            entries: Some(entries),
        }
    }

    #[test]
    fn mode_and_shape_precede_entries() {
        let base = pack();
        for (mode, entries, error) in [
            ("other", None, InvalidMode("other")),
            ("clear", Some([].as_slice()), InvalidShape),
            ("clear", Some([("Bogus", Silent)].as_slice()), InvalidShape),
            ("fallback", None, InvalidShape),
            ("selected", None, InvalidShape),
            ("selected", Some([].as_slice()), EmptySelection),
        ] {
            assert_eq!(resolve(&base, Request { mode, entries }), Err(error));
        }
        for (mode, entries) in [("clear", None), ("fallback", Some([].as_slice()))] {
            let result = resolve(&base, Request { mode, entries }).unwrap();
            assert_eq!(result, base.samples);
            assert!(Arc::ptr_eq(&result["Space"], &base.samples["Space"]));
        }
    }

    #[test]
    fn count_is_bounded_before_target_validation() {
        let mut entries: Vec<_> = KEYS.iter().map(|&id| (id, Silent)).collect();
        assert_eq!(entries.len(), 104);
        assert!(resolve(&pack(), selected(&entries)).unwrap().is_empty());
        entries.push(("invalid", Silent));
        assert_eq!(
            resolve(&pack(), selected(&entries)),
            Err(TooManyEntries(105))
        );
    }

    #[test]
    fn first_error_in_request_order_wins() {
        let base = pack();
        let foreign = CrossPack("user/felt/Space");
        for (entry, error) in [
            (("return", foreign), UnknownKey(1, "return")),
            (("Return", foreign), DuplicateKey(1, "Return")),
            (("Space", foreign), UnsupportedSource(1, "user/felt/Space")),
            (("KpReturn", Base), MissingClip(1, "KpReturn")),
            (("Space", Clip("KpReturn")), MissingClip(1, "KpReturn")),
            (("Space", Clip("Tab")), MissingClip(1, "Tab")),
            (("Tab", Base), MissingClip(1, "Tab")),
        ] {
            let entries = [("Return", Silent), entry, ("Bogus", Silent)];
            assert_eq!(resolve(&base, selected(&entries)), Err(error));
        }
    }

    #[test]
    fn selected_shares_original_audio_and_silences_omissions() {
        let base = pack();
        let mapping = resolve(
            &base,
            selected(&[("Return", Clip("Space")), ("KpReturn", Clip("Space"))]),
        )
        .unwrap();
        assert_eq!(mapping.len(), 2);
        for target in ["Return", "KpReturn"] {
            assert!(Arc::ptr_eq(&mapping[target], &base.samples["Space"]));
        }
    }

    #[test]
    fn fallback_reads_original_clips_even_after_silencing_the_source() {
        let base = pack();
        let entries = [("Space", Silent), ("KpReturn", Clip("Space"))];
        let mapping = resolve(
            &base,
            Request {
                mode: "fallback",
                entries: Some(&entries),
            },
        )
        .unwrap();
        assert!(!mapping.contains_key("Space"));
        assert!(Arc::ptr_eq(&mapping["KpReturn"], &base.samples["Space"]));
        assert!(Arc::ptr_eq(&mapping["Return"], &base.samples["Return"]));
        assert!(!base.samples.contains_key("KpReturn"));
    }

    #[test]
    fn replacement_is_committed_only_after_full_resolution() {
        let request = selected(&[("Return", Base), ("KpReturn", Clip("Space"))]);
        let prepare = |base: SoundPack, request| {
            let mapping = resolve(&base, request)?;
            Ok::<_, Error>((base, request, mapping))
        };
        let mut active = prepare(pack(), request).unwrap();
        let old = active.0.samples.clone();
        let mut replacement = pack();
        replacement.samples.remove("Space");
        let result = prepare(replacement, active.1).map(|candidate| active = candidate);
        assert_eq!(result, Err(MissingClip(1, "Space")));
        assert_eq!(active.1, request);
        for (target, id) in [("Return", "Return"), ("KpReturn", "Space")] {
            assert!(Arc::ptr_eq(&old[id], &active.0.samples[id]));
            assert!(Arc::ptr_eq(&old[id], &active.2[target]));
        }
    }
}
