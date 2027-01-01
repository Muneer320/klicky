"""Focused tests for the optional sound-pack authoring tool."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import build_sound_pack


class SliceTableTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="klicky-slice-tests-")
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.table = self.root / "slices.csv"

    def read(self, rows):
        self.table.write_text("key,start_ms,duration_ms\n" + rows, encoding="utf-8-sig")
        return build_sound_pack.read_slices(self.table, 100)

    def test_explicit_ranges_include_the_exact_end_of_the_audio(self):
        self.assertEqual(self.read("KeyA,0,15\nSpace,15,85\n"), {"KeyA": [0, 15], "Space": [15, 85]})

    def test_keypad_uses_names_emitted_by_klicky(self):
        self.assertEqual(self.read("KpReturn,0,40\nKpDelete,40,60\n"),
                         {"KpReturn": [0, 40], "KpDelete": [40, 60]})
        for key in ("KpEnter", "KpDecimal", "KpNumLock"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "unknown key"):
                self.read(f"{key},0,40\n")

    def test_invalid_rows_are_rejected(self):
        for rows, reason in (
            ("", "at least one slice"),
            ("NotAKey,0,10\n", "unknown key"),
            ("Space,0,10\nSpace,10,10\n", "duplicate key"),
            ("KeyA,-1,10\n", "whole, nonnegative"),
            ("KeyA,0,0\n", "nonempty range"),
            ("KeyA,99,2\n", "within the audio"),
        ):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, reason):
                self.read(rows)

    def test_destination_is_reserved_and_failed_copy_is_cleaned_up(self):
        staging = self.root / "staging"
        staging.mkdir()
        (staging / "sound.ogg").write_bytes(b"audio bytes")
        (staging / "config.json").write_text("{}", encoding="utf-8")
        destination = self.root / "pack"

        destination.mkdir()
        with self.assertRaises(FileExistsError):
            build_sound_pack.publish_pack(staging, destination)
        self.assertEqual(list(destination.iterdir()), [])
        destination.rmdir()

        with patch.object(build_sound_pack.shutil, "copyfileobj", side_effect=OSError("copy failed")):
            with self.assertRaisesRegex(OSError, "copy failed"):
                build_sound_pack.publish_pack(staging, destination)
        self.assertFalse(destination.exists())
        self.assertEqual((staging / "sound.ogg").read_bytes(), b"audio bytes")


class AudioMetadataTests(unittest.TestCase):
    def test_valid_vorbis_metadata_uses_fraction_arithmetic(self):
        with patch.object(
            build_sound_pack,
            "run_check",
            return_value='{"streams":[{"codec_name":"vorbis","duration_ts":"48000","time_base":"1/48000"}]}',
        ):
            self.assertEqual(
                build_sound_pack.audio_length_ms(Path("audio.ogg"), "ffprobe"),
                1000,
            )

    def test_integer_duration_from_real_ffprobe_is_accepted(self):
        with patch.object(
            build_sound_pack,
            "run_check",
            return_value='{"streams":[{"codec_name":"vorbis","duration_ts":500,"time_base":"1/1000"}]}',
        ):
            self.assertEqual(
                build_sound_pack.audio_length_ms(Path("audio.ogg"), "ffprobe"),
                500,
            )

    def test_malformed_metadata_is_rejected(self):
        invalid_metadata = (
            "not json",
            "[]",
            "null",
            "{}",
            '{"streams":null}',
            '{"streams":"invalid"}',
            '{"streams":[null]}',
            '{"streams":[[]]}',
            '{"streams":[{}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":"bad","time_base":"1/48000"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":"48000","time_base":"0/1"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":"100"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":"100","time_base":null}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":"100","time_base":123}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":"100","time_base":"invalid"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":"100","time_base":"1/0"}]}',
            '{"streams":[{"codec_name":"vorbis","time_base":"1/1000"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":null,"time_base":"1/1000"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":1e999,"time_base":"1/1000"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":"100","time_base":"1/1000"},{"codec_name":"vorbis","duration_ts":"100","time_base":"1/1000"}]}',
            '{"streams":[{"codec_name":"opus","duration_ts":"100","time_base":"1/1000"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":"0","time_base":"1/1000"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":1.5,"time_base":"1/1000"}]}',
            '{"streams":[{"codec_name":"vorbis","duration_ts":true,"time_base":"1/1000"}]}',
        )

        for metadata in invalid_metadata:
            with self.subTest(metadata=metadata):
                with patch.object(
                    build_sound_pack, "run_check", return_value=metadata
                ):
                    with self.assertRaises(ValueError):
                        build_sound_pack.audio_length_ms(
                            Path("audio.ogg"), "ffprobe"
                        )


class BuildPackMetadataTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="klicky-build-tests-")
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)

        self.audio = self.root / "input.ogg"
        self.audio.write_bytes(b"synthetic audio")

        self.table = self.root / "slices.csv"
        self.table.write_text(
            "key,start_ms,duration_ms\nKeyA,0,100\n",
            encoding="utf-8",
        )

        self.destination = self.root / "sound-pack"

    def test_malformed_ffprobe_metadata_does_not_publish_destination(self):
        with patch.object(
            build_sound_pack,
            "run_check",
            return_value='{"streams":null}',
        ) as run_check:
            with self.assertRaisesRegex(ValueError, "Vorbis audio stream"):
                build_sound_pack.build_pack(
                    self.audio,
                    self.table,
                    self.destination,
                    "klicky",
                    "ffprobe",
                )

        self.assertFalse(self.destination.exists())
        self.assertEqual(run_check.call_count, 1)
        self.assertEqual(list(self.root.glob(".klicky-pack-*")), [])

    def test_cli_reports_malformed_metadata_without_traceback(self):
        class TestStream(io.StringIO):
            def reconfigure(self, **kwargs):
                pass

        stdout = TestStream()
        stderr = TestStream()

        with (
            patch.object(
                build_sound_pack.sys,
                "argv",
                [
                    "build_sound_pack.py",
                    str(self.audio),
                    str(self.table),
                    str(self.destination),
                ],
            ),
            patch.object(build_sound_pack.sys, "stdout", stdout),
            patch.object(build_sound_pack.sys, "stderr", stderr),
            patch.object(
                build_sound_pack,
                "run_check",
                return_value='{"streams":null}',
            ),
            self.assertRaises(SystemExit) as error,
        ):
            build_sound_pack.main()

        self.assertEqual(error.exception.code, 1)
        self.assertIn("Could not create sound pack:", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())
        self.assertFalse(self.destination.exists())
        self.assertEqual(stdout.getvalue(), "")
