# Read-only restore preview

Use `unicode-normalization` for NFC and `caseless` for full default Unicode
case folding. Both operate on iterators. Lowercasing alone misses expansions
such as ß to ss. Normalize before and after folding, retaining the original
spelling for identity and display. These comparisons cannot model every
filesystem. The destination must also supply its alias rules and reject
uncertain equivalence.

## Proposed v1 contract

`klicky::restore_preview::preview` takes JSON bytes, a slice of `Entry`
records, existing typed names, user decisions keyed by exact source ID and
a destination alias comparator. It returns a complete `Plan` or one `Error`.
The plan lists actions by sorted source ID. The caller supplies a complete
trusted snapshot. Only mark a destination
as `User` after confirming ownership. Return `Some(true)` for additional aliases,
`Some(false)` for known distinct names and `None` for uncertainty.

```json
{
  "version": 1,
  "packs": [
    {"ref": {"kind": "bundled", "id": "eg-oreo"}},
    {"ref": {"kind": "user", "id": "Felt"}, "files": {"config": 340, "audio": 42000}}
  ],
  "selection": {"kind": "user", "id": "Felt"},
  "volume": 0.5
}
```

The inventory includes `manifest.json` and exactly the declared regular files
under `packs/<id>/`. Sizes are expanded bytes. Required user files are
`config.json` (up to 1 MiB) and `sound.ogg` (up to 32 MiB). Optional `license` and
`provenance` sizes describe `LICENSE.txt` and `PROVENANCE.txt` (up to 64 KiB each).
Bundled packs require an exact installed reference and carry no files.
A user pack can overlay a bundled pack of the same spelling without replacing
it. Existing local names need not be portable, but still participate in folded
name and destination alias checks.
Limits include 64 KiB of manifest, 64 packs, 257 entries and 256 MiB total
including metadata. IDs are single portable components up to 255 UTF-8 bytes.

Omit selection or volume to keep its destination value. Selection must match
a listed reference exactly. Skip preserves selection, rename redirects only
the matching user reference and replace requires an exact user target.
Even skipped payloads must match the inventory. No files are opened or
activated. A future reader must independently measure expansion, validate
contents and recheck destination ownership and aliases before writes.
