"""Exercise the real QML controller without starting an audio/input engine."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent


class ControllerTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("quickshell"), "requires the Omarchy Quickshell runtime")
    def test_update_checks_are_explicit_and_independent_of_playback(self):
        with tempfile.TemporaryDirectory(prefix="klicky-update-qml-") as directory:
            root = Path(directory)
            controller = root / "controller"
            controller.mkdir()
            for name in ("Controller.qml", "Audio.js", "Update.js", "update-terminal.py"):
                shutil.copy2(ROOT / "packaging/omarchy-bar" / name, controller / name)
            shutil.copy2(ROOT / "scripts/fixtures/omarchy-update.qml", root / "shell.qml")
            cli = root / "fixture-cli"
            cli.write_text(f"#!{sys.executable}\n" + (ROOT / "scripts/fixtures/omarchy-cli.py").read_text())
            cli.chmod(0o700)
            state = json.dumps(dict(schema_version=1, running=True, process_exists=True,
                                    paused=True, autostart=True, volume=0.1,
                                    sound_pack="eg-oreo", packs=["eg-oreo"]))
            (root / "state.json").write_text(state)
            modes = ["current", "offline", "oversize", "stalled", "available", "older",
                     "invalid", "oversize_stderr", "current"]
            (root / "update-modes.json").write_text(json.dumps(modes))
            runtime = root / "runtime"
            runtime.mkdir(mode=0o700)
            env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime), QT_QPA_PLATFORM="offscreen",
                       KLICKY_TEST_CLI=str(cli), KLICKY_TEST_FIXTURE_DIR=str(root))
            result = subprocess.run(
                ["quickshell", "--no-color", "-p", str(root / "shell.qml")],
                env=env, text=True, capture_output=True, timeout=45,
            )
            output = result.stdout + result.stderr
            self.assertIn("KLICKY-UPDATE-PASS", output, output)
            for failure in ("KLICKY-UPDATE-FAIL", "TypeError", "ReferenceError"):
                self.assertNotIn(failure, output, output)
            updates = [json.loads(line) for line in (root / "updates.jsonl").read_text().splitlines()]
            self.assertEqual(updates, [["update", "--check", "--json"]] * len(modes))
            self.assertFalse((root / "actions.jsonl").exists())
            self.assertEqual((root / "state.json").read_text(), state)

    @unittest.skipUnless(shutil.which("quickshell"), "requires the Omarchy Quickshell runtime")
    def test_open_audio_choices_keep_keyboard_selection_during_refresh(self):
        source = (ROOT / "packaging/omarchy-bar/ControlsPanel.qml").read_text()
        update = source.split("  function updateAudioOptions() {", 1)[1].split("\n  }", 1)[0]
        with tempfile.TemporaryDirectory(prefix="klicky-qml-output-") as directory:
            root = Path(directory)
            shutil.copy2(ROOT / "packaging/omarchy-bar/Audio.js", root / "Audio.js")
            fixture = r'''import QtQuick
import Quickshell
import "Audio.js" as Audio
Item {
  property var audioOptions: []
  property string defaultAudioLabel: "Follow default"
  property var engine: QtObject {
    property var audioState: ({requested: {mode: "system_default"}, can_select: true})
    property var audioList: ({devices: [{backend: "pulse_audio", id: "a", name: "A"}, {backend: "pulse_audio", id: "b", name: "B"}]})
  }
  QtObject { id: audioSelect; property bool popupOpen: false }
  function updateAudioOptions() { __UPDATE__
  }
  Component.onCompleted: Qt.callLater(function() {
    updateAudioOptions()
    audioSelect.popupOpen = true
    const before = audioOptions
    const highlightedRow = 2
    engine.audioList = {devices: [engine.audioList.devices[1]]}
    updateAudioOptions()
    if (audioOptions !== before || audioOptions[highlightedRow].value !== "device:b") {
      console.error("KLICKY-TEST-FAIL: keyboard choice shifted during refresh"); Qt.quit(); return
    }
    const command = Audio.command(audioOptions[highlightedRow].value, engine.audioState, engine.audioList)
    if (!command || command[command.length - 1] !== "b") {
      console.error("KLICKY-TEST-FAIL: changed device identity"); Qt.quit(); return
    }
    audioSelect.popupOpen = false
    updateAudioOptions()
    if (audioOptions.length !== 2 || audioOptions[1].value !== "device:b") {
      console.error("KLICKY-TEST-FAIL: did not apply latest devices after closing"); Qt.quit(); return
    }
    console.log("KLICKY-TEST-PASS"); Qt.quit()
  })
}
'''
            (root / "shell.qml").write_text(fixture.replace("__UPDATE__", update))
            runtime = root / "runtime"
            runtime.mkdir(mode=0o700)
            env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime), QT_QPA_PLATFORMTHEME="", QT_STYLE_OVERRIDE="Fusion", QT_QPA_PLATFORM="offscreen")
            result = subprocess.run(["quickshell", "--no-color", "-p", str(root / "shell.qml")], env=env, text=True, capture_output=True, timeout=10)
            output = result.stdout + result.stderr
            self.assertIn("KLICKY-TEST-PASS", output, output)
            self.assertNotIn("KLICKY-TEST-FAIL", output, output)

    @unittest.skipUnless(shutil.which("quickshell"), "requires the Omarchy Quickshell runtime")
    def test_polling_actions_and_failures_preserve_confirmed_state(self):
        with tempfile.TemporaryDirectory(prefix="klicky-qml-") as directory:
            root = Path(directory)
            (root / "controller").mkdir()
            for name in ("Controller.qml", "Audio.js", "Update.js", "VolumeDraft.qml", "update-terminal.py"):
                shutil.copy2(ROOT / "packaging/omarchy-bar" / name, root / "controller" / name)
            shutil.copy2(ROOT / "scripts/fixtures/omarchy-controller.qml", root / "shell.qml")
            cli = root / "fixture-cli"
            cli.write_text(f"#!{sys.executable}\n" + (ROOT / "scripts/fixtures/omarchy-cli.py").read_text())
            cli.chmod(0o700)
            (root / "state.json").write_text(json.dumps(dict(schema_version=1, running=True, process_exists=True, paused=False, autostart=True, volume=0.1, sound_pack="eg-oreo", packs=["eg-oreo", "eg-crystal-purple"])))
            runtime = root / "runtime"
            runtime.mkdir(mode=0o700)
            env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime), QT_QPA_PLATFORMTHEME="", QT_STYLE_OVERRIDE="Fusion", QT_QPA_PLATFORM="offscreen", KLICKY_TEST_CLI=str(cli), KLICKY_TEST_FIXTURE_DIR=str(root))
            result = subprocess.run(["quickshell", "--no-color", "-p", str(root / "shell.qml")], env=env, text=True, capture_output=True, timeout=25)
            output = result.stdout + result.stderr
            self.assertIn("KLICKY-TEST-PASS", output, output)
            self.assertNotIn("KLICKY-TEST-FAIL", output, output)
            self.assertNotIn("TypeError", output, output)
            self.assertNotIn("ReferenceError", output, output)
            actions = [json.loads(line) for line in (root / "actions.jsonl").read_text().splitlines()]
            self.assertEqual(actions, [["volume", "0.2"], ["volume", "0.25"], ["switch", "--", "eg-crystal-purple"], ["volume", "0.3"]])

    def test_interactive_update_handoff_is_safe_and_tracks_the_command(self):
        helper = ROOT / "packaging/omarchy-bar/update-terminal.py"
        with tempfile.TemporaryDirectory(prefix="klicky-update-handoff-") as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            runtime = root / "runtime"
            runtime.mkdir(mode=0o700)
            odd_dir = root / "Klicky space ü;$(not-a-command)"
            odd_dir.mkdir()
            cli = odd_dir / "klicky executable"
            log = root / "cli-args.json"
            cli.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys, time\n"
                "with open(os.environ['KLICKY_HANDOFF_LOG'], 'w', encoding='utf-8') as stream:\n"
                "    json.dump(sys.argv[1:], stream)\n"
                "time.sleep(float(os.environ.get('KLICKY_HANDOFF_SLEEP', '0')))\n"
                "raise SystemExit(int(os.environ.get('KLICKY_HANDOFF_EXIT', '0')))\n"
            )
            cli.chmod(0o700)
            launcher = bin_dir / "xdg-terminal-exec"
            launcher.write_text(
                f"#!{sys.executable}\n"
                "import os, subprocess, sys\n"
                "args = sys.argv[1:]\n"
                "if not args: raise SystemExit(64)\n"
                "subprocess.Popen(args, env=os.environ.copy(), start_new_session=True)\n"
            )
            launcher.chmod(0o700)
            env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                       XDG_RUNTIME_DIR=str(runtime), KLICKY_HANDOFF_LOG=str(log),
                       KLICKY_HANDOFF_SLEEP="0.35")
            started = time.monotonic()
            result = subprocess.run([sys.executable, str(helper), "--launch", str(cli)],
                                    env=env, text=True, capture_output=True, timeout=10)
            elapsed = time.monotonic() - started
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertGreaterEqual(elapsed, 0.30, "handoff followed the detached launcher, not the updater")
            self.assertEqual(json.loads(log.read_text(encoding="utf-8")), ["update"])

            # A non-zero updater result is reported by the parent handoff.
            env["KLICKY_HANDOFF_EXIT"] = "23"
            failed = subprocess.run([sys.executable, str(helper), "--launch", str(cli)],
                                     env=env, text=True, capture_output=True, timeout=10)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("status 23", failed.stderr)
            env["KLICKY_HANDOFF_EXIT"] = "130"
            cancelled = subprocess.run([sys.executable, str(helper), "--launch", str(cli)],
                                       env=env, text=True, capture_output=True, timeout=10)
            self.assertNotEqual(cancelled.returncode, 0)
            self.assertIn("status 130", cancelled.stderr)

            # The fallback is used only when xdg-terminal-exec is absent.
            launcher.rename(bin_dir / "xdg-terminal-exec.disabled")
            env["PATH"] = str(bin_dir)
            fallback = bin_dir / "x-terminal-emulator"
            fallback.write_text(
                f"#!{sys.executable}\n"
                "import os, subprocess, sys\n"
                "args = sys.argv[1:]\n"
                "if not args or args[0] != '-e': raise SystemExit(64)\n"
                "subprocess.Popen(args[1:], env=os.environ.copy(), start_new_session=True)\n"
            )
            fallback.chmod(0o700)
            broken_xdg = bin_dir / "xdg-terminal-exec"
            broken_xdg.write_text(f"#!{sys.executable}\nraise SystemExit(19)\n")
            broken_xdg.chmod(0o700)
            failed_launcher = subprocess.run([sys.executable, str(helper), "--launch", str(cli)],
                                             env=env, text=True, capture_output=True, timeout=5)
            self.assertNotEqual(failed_launcher.returncode, 0)
            self.assertIn("launcher exited with status 19", failed_launcher.stderr)
            broken_xdg.unlink()

            env["KLICKY_HANDOFF_EXIT"] = "0"
            ok = subprocess.run([sys.executable, str(helper), "--launch", str(cli)],
                                env=env, text=True, capture_output=True, timeout=10)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            relative_cli = str(cli.relative_to(root))
            relative = subprocess.run([sys.executable, str(helper), "--launch", relative_cli],
                                      cwd=root, env=env, text=True, capture_output=True, timeout=10)
            self.assertEqual(relative.returncode, 0, relative.stderr)

            missing = subprocess.run([sys.executable, str(helper), "--launch", str(root / "missing-cli")],
                                     env=env, text=True, capture_output=True, timeout=5)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("Cannot access Klicky executable", missing.stderr)

            # No arbitrary terminal is selected when both supported launchers are absent.
            fallback.rename(bin_dir / "x-terminal-emulator.disabled")
            env["PATH"] = str(bin_dir)
            no_terminal = subprocess.run([sys.executable, str(helper), "--launch", str(cli)],
                                         env=env, text=True, capture_output=True, timeout=5)
            self.assertNotEqual(no_terminal.returncode, 0)
            self.assertIn("No supported terminal launcher", no_terminal.stderr)

    def test_interactive_update_handoff_rejects_a_second_lock(self):
        helper = ROOT / "packaging/omarchy-bar/update-terminal.py"
        spec = importlib.util.spec_from_file_location("klicky_update_terminal", helper)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory(prefix="klicky-update-lock-") as directory:
            previous = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = directory
            try:
                first = module.acquire_lock()
                try:
                    with self.assertRaisesRegex(RuntimeError, "already open"):
                        module.acquire_lock()
                finally:
                    os.close(first)
            finally:
                if previous is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = previous


    def test_interactive_update_lock_survives_panel_supervisor_exit(self):
        helper = ROOT / "packaging/omarchy-bar/update-terminal.py"
        with tempfile.TemporaryDirectory(prefix="klicky-update-orphan-") as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            runtime = root / "runtime"
            runtime.mkdir(mode=0o700)
            cli = root / "klicky"
            log = root / "started.json"
            cli.write_text(
                f"#!{sys.executable}\n"
                "import json, os, time\n"
                "with open(os.environ['KLICKY_ORPHAN_LOG'], 'w') as stream: json.dump(os.getpid(), stream)\n"
                "time.sleep(1.5)\n"
            )
            cli.chmod(0o700)
            launcher = bin_dir / "xdg-terminal-exec"
            launcher.write_text(
                f"#!{sys.executable}\n"
                "import os, subprocess, sys\n"
                "subprocess.Popen(sys.argv[1:], env=os.environ.copy(), start_new_session=True)\n"
            )
            launcher.chmod(0o700)
            env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                       XDG_RUNTIME_DIR=str(runtime), KLICKY_ORPHAN_LOG=str(log))
            supervisor = subprocess.Popen(
                [sys.executable, str(helper), "--launch", str(cli)],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + 5
            while not log.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(log.exists(), "terminal updater did not start")
            supervisor.terminate()
            supervisor.wait(timeout=5)

            duplicate = subprocess.run(
                [sys.executable, str(helper), "--launch", str(cli)],
                env=env, text=True, capture_output=True, timeout=5,
            )
            self.assertNotEqual(duplicate.returncode, 0)
            self.assertIn("already open", duplicate.stderr)

            retry_deadline = time.monotonic() + 5
            retry = None
            while time.monotonic() < retry_deadline:
                retry = subprocess.run(
                    [sys.executable, str(helper), "--launch", str(cli)],
                    env=env, text=True, capture_output=True, timeout=8,
                )
                if retry.returncode == 0 or "already open" not in retry.stderr:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(retry, "retry was not attempted")
            self.assertEqual(retry.returncode, 0, retry.stderr)

    def test_interactive_updater_finishes_signal_cleanup_before_reporting(self):
        helper = ROOT / "packaging/omarchy-bar/update-terminal.py"
        with tempfile.TemporaryDirectory(prefix="klicky-update-signal-") as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            runtime = root / "runtime"
            runtime.mkdir(mode=0o700)
            cli = root / "klicky"
            process_info = root / "process.json"
            cleanup = root / "cleanup.txt"
            cli.write_text(
                f"#!{sys.executable}\n"
                "import json, os, signal, time\n"
                "def cleanup_handler(_signum, _frame):\n"
                "    open(os.environ['KLICKY_CLEANUP_FILE'], 'w').write('started')\n"
                "    time.sleep(0.6)\n"
                "    open(os.environ['KLICKY_CLEANUP_FILE'], 'w').write('finished')\n"
                "    raise SystemExit(130)\n"
                "signal.signal(signal.SIGINT, cleanup_handler)\n"
                "with open(os.environ['KLICKY_PROCESS_INFO'], 'w') as stream: json.dump({'pid': os.getpid(), 'pgid': os.getpgrp()}, stream)\n"
                "while True: time.sleep(1)\n"
            )
            cli.chmod(0o700)
            launcher = bin_dir / "xdg-terminal-exec"
            launcher.write_text(
                f"#!{sys.executable}\n"
                "import os, subprocess, sys\n"
                "subprocess.Popen(sys.argv[1:], env=os.environ.copy(), start_new_session=True)\n"
            )
            launcher.chmod(0o700)
            env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                       XDG_RUNTIME_DIR=str(runtime), KLICKY_PROCESS_INFO=str(process_info),
                       KLICKY_CLEANUP_FILE=str(cleanup))
            supervisor = subprocess.Popen(
                [sys.executable, str(helper), "--launch", str(cli)],
                env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            deadline = time.monotonic() + 5
            process = None
            while process is None and time.monotonic() < deadline:
                try:
                    process = json.loads(process_info.read_text())
                except (OSError, json.JSONDecodeError):
                    time.sleep(0.02)
            self.assertIsNotNone(process, "interactive updater did not publish valid process info")
            os.killpg(process["pgid"], signal.SIGINT)
            _stdout, stderr = supervisor.communicate(timeout=8)
            self.assertNotEqual(supervisor.returncode, 0)
            self.assertIn("status 130", stderr)
            self.assertEqual(cleanup.read_text(), "finished")


if __name__ == "__main__":
    unittest.main()
