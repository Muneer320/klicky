#!/usr/bin/env python3
"""Drives packaging/completions/klicky.bash through Readline in an isolated Bash.

PATH is an empty directory, so completion cannot run Klicky or any other program.
Set KLICKY_TEST_BASH to check another Bash binary. The tests then fail instead of
skipping if they cannot run.
"""
from __future__ import annotations

import os
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

try:
    import pty
except ImportError:  # Windows
    pty = None

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "packaging/completions/klicky.bash"
BASH = os.environ.get("KLICKY_TEST_BASH") or shutil.which("bash")
INSERT_COMPLETIONS = "\x1b*"
LEFT = "\x1b[D"
BACKEND = "core-audio" if sys.platform == "darwin" else "pulse-audio"
ROOT_COMMANDS = ("quiet paths audio update start stop list validate-pack switch volume "
                 "status pause resume service help").split()


# Every name starts with a unique letter. The command substitutions only create a file.
LITERAL_NAMES = ("a$(>ran)", "b`>ran`", "c$HOME", 'd"quote', "e'quote", "f\\slash",
                 "g;semi&amp", "h*star?", "i!bang", "j {brace}", "k#~", "l\u2003space")


@unittest.skipUnless(os.environ.get("KLICKY_TEST_BASH") or (pty and BASH),
                     "needs Bash and a pseudo-terminal")
class BashCompletionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        cls.log = base / "log"
        cls.home = base / "home"
        cls.work = base / "work"
        for directory in ("empty", "home/tilde-pack", "work/pack one", "work/päck",
                          "work/-dash", "work/a:b/child", "work/nested/inner", "work/audio"):
            (base / directory).mkdir(parents=True)
        for name in LITERAL_NAMES:
            (cls.work / "literal" / name).mkdir(parents=True)
        (cls.work / "pack-file").touch()

        master, slave = pty.openpty()
        cls.addClassCleanup(os.close, master)
        cls.master = master
        cls.shell = subprocess.Popen(
            [BASH, "--noprofile", "--norc", "-i"],
            stdin=slave, stdout=slave, stderr=slave, cwd=cls.work, start_new_session=True,
            env={"PATH": str(base / "empty"), "HOME": str(cls.home), "TERM": "dumb",
                 "LC_ALL": "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8",
                 "INPUTRC": "/dev/null"},
        )
        os.close(slave)
        cls.addClassCleanup(cls.shell.wait)
        cls.addClassCleanup(cls.shell.kill)
        # RUN is added after completion, so a call without it came from completion.
        log = shlex.quote(str(cls.log))
        cls.send("klicky() { printf '%s\\0' \"${RUN-early}\" \"$#\" \"$@\" >>" + log + "; }\n")
        cls.send(f"command_not_found_handle() {{ printf 'early\\0' >>{log}; }}\n")
        cls.send(f"set -u; source {shlex.quote(str(SCRIPT))}\n")

    @classmethod
    def send(cls, text):
        os.write(cls.master, text.encode())

    def arguments(self, line, keys=INSERT_COMPLETIONS):
        """Return the arguments Bash would run after completing the end of line."""
        self.log.write_bytes(b"")
        self.send(f"klicky {line}{keys}\x01RUN=1 \n")
        output = b""
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            # Drain the terminal so that Bash never blocks on its own output.
            if select.select([self.master], [], [], 0.01)[0]:
                output += os.read(self.master, 65536)
            fields = self.log.read_bytes().split(b"\0")
            self.assertNotEqual(fields[0], b"early", "completion ran a command")
            if len(fields) > 2 and len(fields) == int(fields[1]) + 3:
                return [field.decode() for field in fields[2:-1]]
        self.send("\x03")
        self.fail(f"no single result for {line!r}: {output.decode(errors='replace')}")

    def check(self, line, *expected):
        """Expect these suggestions for the last word of line, in any order."""
        kept = line.split(" ")[:-1]
        typed = line.split(" ")[-1]
        with self.subTest(line=line):
            result = self.arguments(line)
            self.assertEqual(result[:len(kept)], kept)
            unchanged = [typed] if typed else []
            self.assertCountEqual(result[len(kept):], expected or unchanged)

    def test_syntax(self):
        subprocess.run([BASH, "-n", SCRIPT], check=True)

    def test_command_tree(self):
        self.check("", *ROOT_COMMANDS)
        self.check("help ", *ROOT_COMMANDS)
        self.check("val", "validate-pack")
        self.check("au", "audio")  # A directory has the same name.
        quiet = ("status", "toggle-pause", "snooze", "cancel-snooze", "help")
        audio = ("status", "outputs", "select", "follow-default", "retry", "help")
        service = ("autostart", "enable", "disable", "start", "stop", "status", "help")
        for group, commands in (("quiet", quiet), ("audio", audio), ("service", service),
                                ("service autostart", ("enable", "disable", "help"))):
            self.check(f"{group} ", *commands)
            self.check(f"help {group} ", *commands)
        self.check("service help autostart ", "enable", "disable", "help")

    def test_no_suggestions(self):
        for line in ("list ", "switch ", "switch pa", "volume ", "quiet snooze ", "unknown ",
                     "status extra ", "help status ", "help help ", "help validate-pack ",
                     "-- ", "-- st", "--help ", "status --help ", "help --", "status -- --"):
            self.check(line)

    def test_options_depend_on_the_command(self):
        self.check("-", "-h", "--help", "-V", "--version")
        self.check("audio -", "-h", "--help")
        self.check("list --", "--help")
        self.check("switch --l", "--live-only")
        self.check("switch Felt --l", "--live-only")
        self.check("switch --live-only --l")
        self.check("switch -- --l")
        self.check("paths ", "--json")
        self.check("status ", "--json")
        self.check("start ", "--benchmark")
        self.check("status --json ")
        self.check("validate-pack --", "--bounded", "--help")
        self.check("validate-pack nested ", "--bounded")
        self.check("validate-pack --bounded nested ")
        self.check("validate-pack nested --b", "--bounded")
        self.check("validate-pack --bounded --", "--help")
        self.check("validate-pack -- --b")

    def test_update_never_mixes_json_and_yes(self):
        self.check("update ", "--check", "--yes")
        self.check("update --check ", "--json", "--yes")
        self.check("update --check --json ")
        self.check("update --yes ", "--check")
        self.check("update --check --yes ")
        self.check("update --json ", "--check")
        self.check("update --check --yes --j")
        for quoted in ('"--json"', "'--json'", "--js\\on", '--"json"'):
            line = f"update --check {quoted} --y"
            with self.subTest(line=line):
                self.assertEqual(self.arguments(line), ["update", "--check", "--json", "--y"])

    def test_options_after_the_cursor(self):
        for line, back, expected in (
            ("update --check --j --yes", 6, "update --check --j --yes"),
            ("update --check --y --json", 7, "update --check --y --json"),
            ("update --check --yes", 5, "update --check --yes"),
            ("update --ch --check", 8, "update --ch --check"),
            ("update --ch --yes", 6, "update --check --yes"),
            ("audio select --b --id --backend", 15, "audio select --backend --id --backend"),
            ("validate-pack nes --bounded", 10, "validate-pack nested/ --bounded"),
            ("validate-pack nes nested", 7, "validate-pack nes nested"),
            ("validate-pack p\u00e4 --bounded", 10, "validate-pack p\u00e4ck/ --bounded"),
            ("switch \u00e4 -", 0, "switch \u00e4 -"),
        ):
            with self.subTest(line=line):
                self.assertEqual(self.arguments(line, LEFT * back + "\t"), expected.split(" "))

    def test_changed_word_breaks(self):
        self.send("saved=$COMP_WORDBREAKS; COMP_WORDBREAKS=${COMP_WORDBREAKS//[=:]}\n")
        try:
            self.check("audio select --backend=", f"--backend={BACKEND}")
            self.check("audio select --backend=" + BACKEND[:3], f"--backend={BACKEND}")
            self.check("audio select --id a:b=--id --b", "--backend")
            self.check("validate-pack a:", "a:b/")
            self.check("validate-pack a:b/", "a:b/child/")
        finally:
            self.send("COMP_WORDBREAKS=$saved\n")

    def test_audio_select_keeps_ids_opaque(self):
        self.check("audio select ", "--backend", "--id")
        self.check("audio select --backend ", BACKEND)
        self.check("audio select --id ")
        self.check("audio select --id --")
        for value in ("--id", "--backend", "--", "alsa:usb=1:--id", "'--help'", "'a b'"):
            line = f"audio select --id {value} --b"
            with self.subTest(line=line):
                self.assertEqual(self.arguments(line)[-1], "--backend")
        self.check("audio select --id -- --backend ", BACKEND)
        self.check("audio select --id=x --", "--backend", "--help")
        self.check(f"audio select --backend {BACKEND} ", "--id")
        self.check(f"audio select --backend={BACKEND} ", "--id")
        self.check("audio select --backend=", f"--backend={BACKEND}")
        self.check("audio select --backend=" + BACKEND[:3], f"--backend={BACKEND}")
        self.check("audio select -- ")

    def test_validate_pack_suggests_only_directories(self):
        paths = ("pack one/", "p\u00e4ck/", "a:b/", "nested/", "audio/", "literal/")
        for line, expected in (
            # Klicky would read -dash as an option before `--`.
            ("validate-pack ", (*paths, "./-dash/", "--bounded")),
            ("validate-pack --bounded ", (*paths, "./-dash/")),
            ("validate-pack -- ", (*paths, "-dash/")),
        ):
            with self.subTest(line=line):
                found = self.arguments(line)[len(line.split()):]
                self.assertCountEqual(found, expected)
        for typed, expected in (
            ("pack", "pack one/"), ("pack\\ o", "pack one/"), ("'pack o", "pack one/"),
            ('"pack o', "pack one/"), ("pa'ck o", "pack one/"), ("p\u00e4", "p\u00e4ck/"),
            ("nested/", "nested/inner/"), ("./pack", "./pack one/"), ("-- -d", "-dash/"),
            ("a:", "a:b/"), ("a:b/", "a:b/child/"), ("a\\:b/", "a:b/child/"),
            ("'a:b/", "a:b/child/"), ("~/ti", f"{self.home}/tilde-pack/"),
            ("literal/l\u2003s", "literal/l\u2003space/"), ("..", "../"),
            ("nested/..", "nested/../"),
        ):
            with self.subTest(typed=typed):
                self.assertEqual(self.arguments(f"validate-pack {typed}", "\t")[-1], expected)
        self.check("validate-pack .", "./", "../")
        self.check("validate-pack nested pa")
        self.check("validate-pack --bounded nested pa")
        self.check("validate-pack pack-")

    def test_directory_names_stay_literal_in_every_quote(self):
        for name in LITERAL_NAMES:
            for quote in ("", "'", '"'):
                typed = f"{quote}literal/{name[0]}"
                with self.subTest(typed=typed, name=name):
                    self.assertEqual(self.arguments(f"validate-pack {typed}", "\t"),
                                     ["validate-pack", f"literal/{name}/"])
        # Typed expansions are never evaluated.
        for typed in ("$(>ran)", "`>ran`", '"$(>ran)', "$HOME/ti"):
            with self.subTest(typed=typed):
                # Clear the line instead of running it.
                self.assertEqual(self.arguments(f"validate-pack {typed}", "\t\x15klicky done"), ["done"])
                self.assertFalse((self.work / "ran").exists())
        self.assertEqual([path for path in self.work.rglob("ran")], [])


if __name__ == "__main__":
    unittest.main()
