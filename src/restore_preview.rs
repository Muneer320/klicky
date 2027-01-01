//! Read-only portable restore planning. See docs/RESTORE_PREVIEW.md.
use caseless::Caseless;
use serde::{
    de::{self, MapAccess, SeqAccess, Visitor},
    Deserialize, Deserializer,
};
use std::{collections::BTreeMap, fmt, marker::PhantomData};
use unicode_normalization::UnicodeNormalization;

const KIB: u64 = 1024;
const MIB: u64 = KIB * KIB;
const MAX_PACKS: usize = 64;

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Bundled,
    User,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct PackRef {
    pub kind: Kind,
    pub id: String,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FileKind {
    Regular,
    Link,
    Directory,
    Special,
}

#[derive(Clone, Copy, Debug)]
pub struct Entry<'a> {
    pub path: &'a str,
    pub bytes: u64,
    pub kind: FileKind,
}

#[derive(Clone, Copy, Debug)]
pub enum Decision<'a> {
    Skip,
    Rename(&'a str),
    Replace,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Action {
    Skip,
    Create(String),
    Replace,
}

#[derive(Debug, PartialEq)]
pub struct Plan {
    /// Original user pack IDs mapped to the requested action.
    pub actions: BTreeMap<String, Action>,
    /// None preserves the current selection, including on skip.
    pub selection: Option<PackRef>,
    pub volume: Option<f64>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    Manifest,
    InventoryLimit,
    Inventory,
    Budget,
    Payload,
    UnsafeName,
    DuplicatePack,
    Conflict,
    Uncertain,
    InvalidDecision,
    Unresolved,
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Manifest => "invalid, unsupported or oversized restore manifest",
            Self::InventoryLimit => "restore inventory exceeds 257 entries",
            Self::Inventory => "invalid or unexpected restore inventory entry",
            Self::Budget => "declared restore size exceeds 256 MiB",
            Self::Payload => "pack files are missing, oversized or inconsistent with the manifest",
            Self::UnsafeName => "pack name is not a safe portable component",
            Self::DuplicatePack => "duplicate pack reference in the manifest",
            Self::Conflict => "pack destination conflicts with an existing or planned name",
            Self::Uncertain => "destination name equivalence could not be established",
            Self::InvalidDecision => "restore decision has no matching user pack target",
            Self::Unresolved => "selected or bundled pack could not be resolved",
        })
    }
}

impl std::error::Error for Error {}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    version: u32,
    #[serde(deserialize_with = "packs")]
    packs: Vec<Object<Pack>>,
    #[serde(default, deserialize_with = "present")]
    selection: Option<Object<PackRef>>,
    #[serde(default, deserialize_with = "present")]
    volume: Option<f64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Pack {
    #[serde(rename = "ref")]
    reference: Object<PackRef>,
    #[serde(default, deserialize_with = "present")]
    files: Option<Object<Files>>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Files {
    config: u64,
    audio: u64,
    #[serde(default, deserialize_with = "present")]
    license: Option<u64>,
    #[serde(default, deserialize_with = "present")]
    provenance: Option<u64>,
}

// Omission preserves a setting. Explicit null is not a setting.
fn present<'de, D: Deserializer<'de>, T: Deserialize<'de>>(d: D) -> Result<Option<T>, D::Error> {
    T::deserialize(d).map(Some)
}

// Derived structs also accept positional arrays. Require named fields at every level.
struct Object<T>(T);
impl<'de, T: Deserialize<'de>> Deserialize<'de> for Object<T> {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct Map<T>(PhantomData<T>);
        impl<'de, T: Deserialize<'de>> Visitor<'de> for Map<T> {
            type Value = Object<T>;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("an object")
            }
            fn visit_map<A: MapAccess<'de>>(self, map: A) -> Result<Self::Value, A::Error> {
                T::deserialize(de::value::MapAccessDeserializer::new(map)).map(Object)
            }
        }
        d.deserialize_map(Map(PhantomData))
    }
}

fn packs<'de, D: Deserializer<'de>>(d: D) -> Result<Vec<Object<Pack>>, D::Error> {
    struct Packs;
    impl<'de> Visitor<'de> for Packs {
        type Value = Vec<Object<Pack>>;
        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("at most 64 packs")
        }
        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
            let mut out = Vec::new();
            while out.len() < MAX_PACKS {
                let Some(pack) = seq.next_element()? else {
                    return Ok(out);
                };
                out.push(pack);
            }
            if seq.next_element::<de::IgnoredAny>()?.is_some() {
                return Err(de::Error::custom("too many packs"));
            }
            Ok(out)
        }
    }
    d.deserialize_seq(Packs)
}

fn fold(id: &str) -> impl Iterator<Item = char> + '_ {
    id.nfc().default_case_fold().nfc()
}

fn key(id: &str) -> Result<String, Error> {
    if id.is_empty()
        || id.len() > 255
        || id.ends_with([' ', '.'])
        || id.contains(['/', '\\', ':', '*', '?', '"', '<', '>', '|'])
        || id.chars().any(char::is_control)
    {
        return Err(Error::UnsafeName);
    }
    let folded: String = fold(id).collect();
    let stem = folded.split('.').next().unwrap().trim_end_matches(' ');
    let device = stem
        .strip_prefix("com")
        .or_else(|| stem.strip_prefix("lpt"));
    if matches!(stem, "con" | "prn" | "aux" | "nul" | "conin$" | "conout$")
        || matches!(
            device,
            Some("1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "¹" | "²" | "³")
        )
    {
        return Err(Error::UnsafeName);
    }
    Ok(folded)
}

fn inventory<'a>(
    entries: &[Entry<'a>],
    manifest_len: u64,
) -> Result<BTreeMap<&'a str, u64>, Error> {
    if entries.len() > 1 + 4 * MAX_PACKS {
        return Err(Error::InventoryLimit);
    }
    let mut remaining = 256 * MIB;
    let mut paths = BTreeMap::new();
    for entry in entries {
        if entry.kind != FileKind::Regular
            || entry.path.len() > 512
            || paths.insert(entry.path, entry.bytes).is_some()
        {
            return Err(Error::Inventory);
        }
        remaining = remaining.checked_sub(entry.bytes).ok_or(Error::Budget)?;
    }
    if paths.remove("manifest.json") != Some(manifest_len) {
        return Err(Error::Inventory);
    }
    Ok(paths)
}

fn payload(paths: &mut BTreeMap<&str, u64>, pack: &Pack) -> Result<(), Error> {
    let id = &pack.reference.0.id;
    let files = match (pack.reference.0.kind, &pack.files) {
        (Kind::Bundled, None) => return Ok(()),
        (Kind::User, Some(Object(files))) => files,
        _ => return Err(Error::Payload),
    };
    for (name, size, limit) in [
        ("config.json", Some(files.config), MIB),
        ("sound.ogg", Some(files.audio), 32 * MIB),
        ("LICENSE.txt", files.license, 64 * KIB),
        ("PROVENANCE.txt", files.provenance, 64 * KIB),
    ] {
        if let Some(bytes) = size {
            if bytes > limit || paths.remove(format!("packs/{id}/{name}").as_str()) != Some(bytes) {
                return Err(Error::Payload);
            }
        }
    }
    Ok(())
}

/// Existing user entries must be confirmed user-owned. Supply all occupied names.
/// The destination comparator checks additional aliases, returning None if uncertain.
pub fn preview(
    bytes: &[u8],
    entries: &[Entry<'_>],
    existing: &[PackRef],
    decisions: &BTreeMap<&str, Decision<'_>>,
    aliases: impl Fn(&str, &str) -> Option<bool>,
) -> Result<Plan, Error> {
    if bytes.len() > 64 * 1024 {
        return Err(Error::Manifest);
    }
    if decisions.len() > MAX_PACKS {
        return Err(Error::InvalidDecision);
    }
    let mut paths = inventory(entries, bytes.len() as u64)?;
    let Object(manifest) =
        serde_json::from_slice::<Object<Manifest>>(bytes).map_err(|_| Error::Manifest)?;
    if manifest.version != 1 || manifest.volume.is_some_and(|v| !(0.0..=1.0).contains(&v)) {
        return Err(Error::Manifest);
    }
    let mut plan = Plan {
        actions: BTreeMap::new(),
        selection: None,
        volume: manifest.volume,
    };
    let mut seen = Vec::new();
    let mut targets: Vec<(Kind, &str, String)> = Vec::new();
    for Object(pack) in &manifest.packs {
        let source = &pack.reference.0;
        key(&source.id)?;
        if seen.contains(&source) {
            return Err(Error::DuplicatePack);
        }
        seen.push(source);
        payload(&mut paths, pack)?;
    }
    if !paths.is_empty() {
        return Err(Error::Inventory);
    }
    if let Some(Object(selected)) = &manifest.selection {
        if !seen.contains(&selected) {
            return Err(Error::Unresolved);
        }
    }
    for source in seen {
        let id = source.id.as_str();
        let selected = manifest.selection.as_ref().is_some_and(|s| &s.0 == source);
        let decision = if source.kind == Kind::User {
            decisions.get(id)
        } else {
            None
        };
        if matches!(decision, Some(Decision::Skip)) {
            plan.actions.insert(id.to_owned(), Action::Skip);
            continue;
        }
        let target = match decision {
            Some(Decision::Rename(name)) => *name,
            _ => id,
        };
        let folded = key(target)?;
        let collides = |kind: Kind, name: &str, same_key: bool| {
            // Exact user overrides live in a separate root from bundled packs.
            if kind != source.kind && name == target {
                Ok(false)
            } else if same_key {
                Ok(true)
            } else {
                aliases(target, name).ok_or(Error::Uncertain)
            }
        };
        let mut exact = false;
        for current in existing {
            if collides(
                current.kind,
                &current.id,
                fold(&current.id).eq(folded.chars()),
            )? {
                if exact || current != source || target != id {
                    return Err(Error::Conflict);
                }
                exact = true;
            }
        }
        for (kind, name, other) in &targets {
            if collides(*kind, name, folded == *other)? {
                return Err(Error::Conflict);
            }
        }
        targets.push((source.kind, target, folded));
        if source.kind == Kind::Bundled {
            if !exact {
                return Err(Error::Unresolved);
            }
        } else {
            let action = match (decision, exact) {
                (Some(Decision::Replace), true) => Action::Replace,
                (Some(Decision::Replace), false) => return Err(Error::InvalidDecision),
                (_, true) => return Err(Error::Conflict),
                (_, false) => Action::Create(target.to_owned()),
            };
            plan.actions.insert(id.to_owned(), action);
        }
        if selected {
            plan.selection = Some(PackRef {
                kind: source.kind,
                id: target.to_owned(),
            })
        }
    }
    if decisions.keys().any(|id| !plan.actions.contains_key(*id)) {
        return Err(Error::InvalidDecision);
    }
    Ok(plan)
}
