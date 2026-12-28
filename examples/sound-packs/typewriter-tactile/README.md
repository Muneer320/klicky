# Typewriter Tactile (optional example sound pack)

`typewriter-tactile` is an original, synthesized typewriter-inspired sound pack
for Klicky. It is an optional community example, not part of the bundled packs or
installers.

## Sound palette

The short ordinary-key clips combine a soft broadband strike, a low mechanical
body and a lightly tuned metal-plate ring. The synth varies the resonances across
keys without using any sampled typewriter, keyboard or commercial audio.

| Key group | Character | Duration |
| --- | --- | --- |
| Letters, digits, punctuation, modifiers, numpad and function keys | Dry, varied mechanical clack | 48-54 ms |
| `Space` | Deeper, cushioned platen thock | 114 ms |
| `Return` / `KpReturn` | Three carriage-like clacks with a short bell-like ring | 188 ms |
| `Backspace` / `Delete` / `KpDelete` | Four quick ratcheting clacks | 132 ms |
| Navigation and utility keys | Light, compact clacks | 48-54 ms |

These are synthesized cues, not recordings or a claim to reproduce a particular
typewriter model.

## Regenerate

Requires Python 3, NumPy and SoundFile with a Vorbis-enabled libsndfile:

From the repository root, run:

```text
python -m pip install numpy soundfile
python examples/sound-packs/typewriter-tactile/generate.py
```

Synthesis and the slice map are deterministic. OGG bytes are not guaranteed to
match across encodes; libsndfile versions and encoder options can affect them.

## Validate and install

From the repository root, validate the example with the current-source CLI on
Linux and macOS, or Klicky v0.9.0 or later on Windows:

```text
klicky validate-pack examples/sound-packs/typewriter-tactile
```

To try it, copy this directory (or its `config.json` and `sound.ogg`) into your
user sound directory under the name `typewriter-tactile`, then run
`klicky switch typewriter-tactile`. See the [sound-pack guide](../../../docs/SOUND_PACKS.md)
for platform paths and removal instructions.

## Credits and license

The audio is synthesized by `generate.py` and encoded as Vorbis OGG. No
third-party recordings or audio samples are included. The audio, slice map and
synthesis script are dedicated to the public domain under [CC0 1.0](LICENSE.md);
the Klicky application itself remains under its separate MIT license.
