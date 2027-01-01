use klicky::restore_preview::*;
use serde_json::{json, Value};
use std::collections::BTreeMap;

fn user(id: &str) -> Value {
    json!({"ref":{"kind":"user","id":id},"files":{"config":1,"audio":2}})
}

fn reference(kind: Kind, id: &str) -> PackRef {
    PackRef {
        kind,
        id: id.into(),
    }
}

fn check(body: &str) -> Result<Plan, Error> {
    preview(
        body.as_bytes(),
        &[Entry {
            path: "manifest.json",
            bytes: body.len() as u64,
            kind: FileKind::Regular,
        }],
        &[],
        &BTreeMap::new(),
        |_, _| Some(false),
    )
}

fn run(
    doc: Value,
    existing: &[PackRef],
    choices: &[(&str, Decision)],
    aliases: impl Fn(&str, &str) -> Option<bool>,
) -> Result<Plan, Error> {
    let mut files = Vec::new();
    for pack in doc["packs"].as_array().unwrap() {
        let id = pack["ref"]["id"].as_str().unwrap();
        for (field, name) in [
            ("config", "config.json"),
            ("audio", "sound.ogg"),
            ("license", "LICENSE.txt"),
            ("provenance", "PROVENANCE.txt"),
        ] {
            if let Some(bytes) = pack["files"][field].as_u64() {
                files.push((format!("packs/{id}/{name}"), bytes))
            }
        }
    }
    let mut bytes = serde_json::to_vec(&doc).unwrap();
    bytes.resize(65536, b' ');
    files.push(("manifest.json".into(), bytes.len() as u64));
    let entries: Vec<_> = files
        .iter()
        .map(|(path, bytes)| Entry {
            path,
            bytes: *bytes,
            kind: FileKind::Regular,
        })
        .collect();
    let decisions = choices.iter().map(|(id, d)| (*id, *d)).collect();
    preview(&bytes, &entries, existing, &decisions, aliases)
}

fn distinct(_: &str, _: &str) -> Option<bool> {
    Some(false)
}

#[test]
fn strict_manifest() {
    let mut body = r#"{"version":1,"packs":[]}"#.to_owned();
    body.push_str(&" ".repeat(65536 - body.len()));
    let plan = check(&body).unwrap();
    assert_eq!((plan.volume, plan.selection), (None, None));
    assert_eq!(check(&(body + " ")), Err(Error::Manifest));
    for extra in [
        r#""volume":null"#,
        r#""volume":1.01"#,
        r#""volume":-1"#,
        r#""volume":1e999"#,
        r#""version":1"#,
        r#""output":"local""#,
        r#""selection":["user","x"]"#,
        r#""selection":{"id":"x","id":"y","kind":"user"}"#,
    ] {
        assert_eq!(
            check(&format!(r#"{{"version":1,"packs":[],{extra}}}"#)),
            Err(Error::Manifest)
        );
    }
}

#[test]
fn inventory_is_exact() {
    let body = br#"{"version":1,"packs":[]}"#;
    let entry = Entry {
        path: "manifest.json",
        bytes: body.len() as u64,
        kind: FileKind::Regular,
    };
    let validate = |entries: &[Entry]| preview(body, entries, &[], &BTreeMap::new(), distinct);
    for kind in [FileKind::Link, FileKind::Directory, FileKind::Special] {
        assert_eq!(validate(&[Entry { kind, ..entry }]), Err(Error::Inventory));
    }
    assert_eq!(validate(&[]), Err(Error::Inventory));
    assert_eq!(validate(&[entry, entry]), Err(Error::Inventory));
    assert_eq!(
        validate(&[
            entry,
            Entry {
                path: "../extra",
                ..entry
            }
        ]),
        Err(Error::Inventory)
    );
    assert_eq!(
        validate(&[Entry { bytes: 0, ..entry }]),
        Err(Error::Inventory)
    );
    assert_eq!(
        validate(&[Entry {
            bytes: u64::MAX,
            ..entry
        }]),
        Err(Error::Budget)
    );
    assert_eq!(
        validate(&[Entry { bytes: 0, ..entry }; 258]),
        Err(Error::InventoryLimit)
    );
    let body = br#"{
        "version": 1,
        "packs": [{"ref":{"kind":"user","id":"x"},"files":{"config":1,"audio":2}}]
    }"#;
    let manifest = Entry {
        bytes: body.len() as u64,
        ..entry
    };
    let config = Entry {
        path: "packs/x/config.json",
        bytes: 1,
        ..entry
    };
    let audio = Entry {
        path: "packs/x/sound.ogg",
        bytes: 3,
        ..entry
    };
    for entries in [vec![manifest, config], vec![manifest, config, audio]] {
        assert_eq!(
            preview(body, &entries, &[], &BTreeMap::new(), distinct),
            Err(Error::Payload)
        );
    }
}

#[test]
fn inclusive_limits() {
    let mut packs = Vec::new();
    for i in 0..64 {
        let mut p = user(&i.to_string());
        p["files"] = json!({"config":0,"audio":0,"license":0,"provenance":0});
        packs.push(p);
    }
    let validate = |p: &[Value]| run(json!({"version":1,"packs":p}), &[], &[], distinct);
    assert_eq!(validate(&packs).unwrap().actions.len(), 64);
    for p in packs.iter_mut().take(8) {
        p["files"]["audio"] = json!(32 << 20)
    }
    packs[7]["files"]["audio"] = json!((32 << 20) - 65536);
    validate(&packs).unwrap();
    packs[8]["files"]["config"] = json!(1);
    assert_eq!(validate(&packs), Err(Error::Budget));
    for (field, max) in [
        ("audio", 32 << 20),
        ("config", 1 << 20),
        ("license", 65536),
        ("provenance", 65536),
    ] {
        let mut p = user("x");
        p["files"][field] = json!(max);
        validate(&[p.clone()]).unwrap();
        p["files"][field] = json!(max + 1);
        assert_eq!(validate(&[p]), Err(Error::Payload));
    }
    let bundles = vec![json!({"ref":{"kind":"bundled","id":"x"}}); 65];
    assert_eq!(validate(&bundles), Err(Error::Manifest));
}

#[test]
fn names_and_aliases() {
    let pair = |a: &str, b: &str| json!({"version":1,"packs":[user(a),user(b)]});
    for (a, b) in [
        ("Straße", "STRASSE"),
        ("café", "cafe\u{301}"),
        ("Felt", "felt"),
    ] {
        assert_eq!(run(pair(a, b), &[], &[], distinct), Err(Error::Conflict));
    }
    for id in [
        "..",
        "/x",
        "a\\b",
        "C:x",
        "AUX.txt",
        "com¹.log",
        "Lpt9",
        "a.",
        "a ",
        "con .txt",
        "",
    ] {
        assert_eq!(
            run(pair("ok", id), &[], &[], distinct),
            Err(Error::UnsafeName)
        );
        assert_eq!(
            run(
                pair("ok", "x"),
                &[],
                &[("x", Decision::Rename(id))],
                distinct
            ),
            Err(Error::UnsafeName)
        );
    }
    assert_eq!(
        run(pair("a", "b"), &[], &[], |_, _| None),
        Err(Error::Uncertain)
    );
    assert_eq!(
        run(pair("a", "b"), &[], &[], |_, _| Some(true)),
        Err(Error::Conflict)
    );
    assert_eq!(
        run(
            pair("a", "b"),
            &[],
            &[("a", Decision::Rename("B"))],
            distinct
        ),
        Err(Error::Conflict)
    );
}

#[test]
fn preview_errors_propagate_with_a_message() {
    fn parse() -> anyhow::Result<Plan> {
        Ok(check("{}")?)
    }
    let error = parse().unwrap_err();
    assert_eq!(error.downcast_ref::<Error>(), Some(&Error::Manifest));
    assert!(error.to_string().contains("manifest"));
}

#[test]
fn overlays_keep_user_ownership_and_typed_selection() {
    let mut doc = json!({"version":1,"packs":[user("x")]});
    let installed = [reference(Kind::Bundled, "x"), reference(Kind::User, "x")];
    assert_eq!(
        run(doc.clone(), &installed[..1], &[], distinct)
            .unwrap()
            .actions["x"],
        Action::Create("x".into())
    );
    assert_eq!(
        run(doc.clone(), &installed, &[], distinct),
        Err(Error::Conflict)
    );
    assert_eq!(
        run(
            doc.clone(),
            &installed,
            &[("x", Decision::Replace)],
            distinct
        )
        .unwrap()
        .actions["x"],
        Action::Replace
    );
    let bundled = json!({"kind":"bundled","id":"x"});
    doc["selection"] = bundled.clone();
    for packs in [
        json!([user("x"),{"ref":bundled}]),
        json!([{"ref":bundled},user("x")]),
    ] {
        doc["packs"] = packs;
        assert_eq!(
            run(doc.clone(), &installed[..1], &[], distinct)
                .unwrap()
                .selection
                .as_ref(),
            Some(&installed[0])
        );
    }
}

#[test]
fn existing_local_names_still_obey_alias_checks() {
    let doc = json!({"version":1,"packs":[user("felt")]});
    let local = [reference(Kind::User, "aux.txt")];
    run(doc.clone(), &local, &[], distinct).unwrap();
    assert_eq!(
        run(doc.clone(), &local, &[], |_, _| None),
        Err(Error::Uncertain)
    );
    assert_eq!(
        run(doc.clone(), &local, &[], |_, _| Some(true)),
        Err(Error::Conflict)
    );
    assert_eq!(
        run(doc, &[reference(Kind::User, "FELT")], &[], distinct),
        Err(Error::Conflict)
    );
}

#[test]
fn typed_conflicts() {
    let existing = [reference(Kind::User, "x")];
    let mut doc =
        json!({"version":1,"packs":[user("x")],"selection":{"kind":"user","id":"x"},"volume":0});
    let plan = |d| run(doc.clone(), &existing, &[("x", d)], distinct);
    assert_eq!(
        run(doc.clone(), &existing, &[], distinct),
        Err(Error::Conflict)
    );
    assert_eq!(
        plan(Decision::Replace).unwrap().actions["x"],
        Action::Replace
    );
    let skip = plan(Decision::Skip).unwrap();
    assert_eq!((skip.volume, skip.selection), (Some(0.0), None));
    assert_eq!(
        plan(Decision::Rename("Y")).unwrap().selection,
        Some(reference(Kind::User, "Y"))
    );
    let bundle = [reference(Kind::Bundled, "x")];
    assert_eq!(
        run(doc.clone(), &bundle, &[("x", Decision::Replace)], distinct),
        Err(Error::InvalidDecision)
    );
    doc["selection"]["kind"] = json!("bundled");
    assert_eq!(
        run(doc.clone(), &bundle, &[], distinct),
        Err(Error::Unresolved)
    );
    let bundled = json!({"ref":{"kind":"bundled","id":"x"}});
    doc["packs"] = json!([user("x"), bundled]);
    assert_eq!(
        run(
            doc.clone(),
            &bundle,
            &[("x", Decision::Rename("Y"))],
            distinct
        )
        .unwrap()
        .selection
        .as_ref(),
        Some(&bundle[0])
    );
    doc["packs"] = json!([bundled, bundled]);
    assert_eq!(
        run(doc.clone(), &bundle, &[], distinct),
        Err(Error::DuplicatePack)
    );
    doc["packs"][0]["files"] = json!({"config":0,"audio":0});
    assert_eq!(run(doc, &bundle, &[], distinct), Err(Error::Payload));
}
