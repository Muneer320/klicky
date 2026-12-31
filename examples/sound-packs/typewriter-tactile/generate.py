#!/usr/bin/env python3
"""Reproducibly synthesize the optional `typewriter-tactile` sound pack."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import random
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import soundfile as sf

SAMPLE_RATE = 44_100
GAP_MS = 26
SEED = 379
PEAK = 0.72
OUT_DIR = Path(__file__).resolve().parent


@contextlib.contextmanager
def output_lock(output: Path) -> Iterator[None]:
    lock_key = str(output)
    if os.name == "nt":
        lock_key = lock_key.casefold()
    lock_name = hashlib.sha256(lock_key.encode("utf-8")).hexdigest()
    lock_path = Path(tempfile.gettempdir()) / f"klicky-typewriter-{lock_name}.lock"
    with lock_path.open("a+b") as lock_file:
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


LETTERS = [f"Key{chr(code)}" for code in range(ord("A"), ord("Z") + 1)]
DIGITS = [f"Num{i}" for i in range(10)]
PUNCTUATION = [
    "Minus", "Equal", "LeftBracket", "RightBracket", "BackSlash",
    "SemiColon", "Quote", "BackQuote", "Comma", "Dot", "Slash",
]
MODIFIERS = [
    "ShiftLeft", "ShiftRight", "ControlLeft", "ControlRight", "Alt",
    "AltGr", "MetaLeft", "MetaRight", "CapsLock",
]
NUMPAD = [f"Kp{i}" for i in range(10)] + [
    "KpPlus", "KpMinus", "KpMultiply", "KpDivide", "NumLock",
]
FUNCTIONS = [f"F{i}" for i in range(1, 13)] + ["Function"]
NAVIGATION = [
    "Home", "End", "PageUp", "PageDown", "Insert",
    "UpArrow", "DownArrow", "LeftArrow", "RightArrow", "PrintScreen",
    "ScrollLock", "Pause", "Escape", "Tab",
]


def decay(t: float, seconds: float) -> float:
    return math.exp(-t / seconds) if t >= 0 else 0.0


def key_strike(
    rng: random.Random,
    duration_ms: int,
    *,
    body_hz: float,
    plate_hz: float,
    brightness: float = 1.0,
    weight: float = 1.0,
) -> list[float]:
    count = round(SAMPLE_RATE * duration_ms / 1000)
    samples = []
    for i in range(count):
        t = i / SAMPLE_RATE
        noise = rng.uniform(-1.0, 1.0)
        transient = noise * 0.50 * decay(t, 0.0028)
        shell = math.sin(2 * math.pi * body_hz * t) * 0.38 * decay(t, 0.014)
        plate = math.sin(2 * math.pi * plate_hz * t) * 0.22 * brightness * decay(t, 0.028)
        rail = math.sin(2 * math.pi * (plate_hz * 1.47) * t) * 0.11 * decay(t, 0.010)
        samples.append(weight * (transient + shell + plate + rail))
    return samples


def special_strike(kind: str, rng: random.Random) -> tuple[list[float], int]:
    if kind == "space":
        duration_ms = 114
        samples = key_strike(
            rng, duration_ms, body_hz=94, plate_hz=415, brightness=0.28, weight=1.2
        )
        return samples, duration_ms

    if kind == "return":
        duration_ms = 188
        samples = [0.0] * round(SAMPLE_RATE * duration_ms / 1000)
        for offset_ms, strength in ((0, 1.0), (43, 0.72), (82, 0.54)):
            hit = key_strike(
                rng, 30, body_hz=218, plate_hz=1180, brightness=0.52, weight=strength
            )
            start = round(SAMPLE_RATE * offset_ms / 1000)
            for i, value in enumerate(hit):
                samples[start + i] += value
        bell_start = round(SAMPLE_RATE * 0.098)
        for i in range(len(samples) - bell_start):
            bell_t = i / SAMPLE_RATE
            bell = (
                math.sin(2 * math.pi * 1760 * bell_t)
                + 0.48 * math.sin(2 * math.pi * 2637 * bell_t)
            ) * 0.17 * decay(bell_t, 0.047)
            samples[bell_start + i] += bell
        return samples, duration_ms

    duration_ms = 132
    samples = [0.0] * round(SAMPLE_RATE * duration_ms / 1000)
    for offset_ms, strength in ((0, 0.90), (25, 0.70), (49, 0.51), (71, 0.34)):
        hit = key_strike(
            rng, 24, body_hz=172, plate_hz=830, brightness=0.36, weight=strength
        )
        start = round(SAMPLE_RATE * offset_ms / 1000)
        for i, value in enumerate(hit):
            samples[start + i] += value
    return samples, duration_ms


def make_definitions(rng: random.Random) -> tuple[dict[str, list[int]], list[float]]:
    definitions: dict[str, list[int]] = {}
    audio: list[float] = [0.0] * round(SAMPLE_RATE * 0.025)
    groups = [
        (LETTERS, 54),
        (DIGITS, 54),
        (PUNCTUATION, 48),
        (MODIFIERS, 48),
        (NUMPAD, 48),
        (FUNCTIONS, 52),
        (NAVIGATION, 54),
    ]
    for keys, duration_ms in groups:
        for index, key in enumerate(keys):
            start_ms = round(len(audio) * 1000 / SAMPLE_RATE)
            if key == "Space":
                clip, duration_ms = special_strike("space", rng)
            elif key in ("Return", "KpReturn"):
                clip, duration_ms = special_strike("return", rng)
            elif key in ("Backspace", "KpDelete", "Delete"):
                clip, duration_ms = special_strike("backspace", rng)
            else:
                body = 164 + ((index * 37 + len(key) * 11) % 145)
                plate = 940 + ((index * 113 + len(key) * 79) % 1150)
                clip = key_strike(
                    rng,
                    duration_ms,
                    body_hz=body,
                    plate_hz=plate,
                    brightness=0.55 + (index % 5) * 0.10,
                    weight=0.92 + (index % 3) * 0.06,
                )
            duration_ms = round(len(clip) * 1000 / SAMPLE_RATE)
            definitions[key] = [start_ms, duration_ms]
            audio.extend(clip)
            audio.extend([0.0] * round(SAMPLE_RATE * GAP_MS / 1000))

    for key, kind in (
        ("Space", "space"),
        ("Return", "return"),
        ("KpReturn", "return"),
        ("Backspace", "backspace"),
        ("Delete", "backspace"),
        ("KpDelete", "backspace"),
    ):
        clip, duration_ms = special_strike(kind, rng)
        start_ms = round(len(audio) * 1000 / SAMPLE_RATE)
        definitions[key] = [start_ms, duration_ms]
        audio.extend(clip)
        audio.extend([0.0] * round(SAMPLE_RATE * GAP_MS / 1000))

    peak = max(abs(sample) for sample in audio)
    if peak:
        scale = PEAK / peak
        audio = [sample * scale for sample in audio]
    return definitions, audio


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args()
    output = args.out_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with output_lock(output):
        definitions, audio = make_definitions(random.Random(SEED))
        with tempfile.TemporaryDirectory(prefix=".typewriter-tactile-", dir=output) as temp_dir:
            staging = Path(temp_dir)
            staged_audio = staging / "sound.ogg"
            staged_config = staging / "config.json"
            audio_path = output / "sound.ogg"
            config_path = output / "config.json"

            sf.write(
                staged_audio,
                np.asarray(audio, dtype=np.float32),
                SAMPLE_RATE,
                format="OGG",
                subtype="VORBIS",
            )
            info = sf.info(staged_audio)
            if info.format != "OGG" or info.subtype != "VORBIS" or info.channels != 1:
                raise RuntimeError(f"Unexpected encoded audio format: {info}")

            config = {
                "defines": dict(sorted(definitions.items())),
                "name": "Typewriter Tactile",
                "key_define_type": "single",
            }
            staged_config.write_text(
                json.dumps(config, indent=2) + "\n", encoding="utf-8"
            )

            backups = {}
            for path in (audio_path, config_path):
                if path.exists():
                    backup = staging / f"previous-{path.name}"
                    shutil.copy2(path, backup)
                    backups[path] = backup

            try:
                os.replace(staged_audio, audio_path)
                os.replace(staged_config, config_path)
            except (OSError, KeyboardInterrupt):
                for path in (audio_path, config_path):
                    backup = backups.get(path)
                    if backup is not None:
                        os.replace(backup, path)
                    elif path.exists():
                        path.unlink()
                raise
    print(f"Wrote {output / 'sound.ogg'} and {output / 'config.json'}")


if __name__ == "__main__":
    main()
