#!/usr/bin/env python3
"""Select checks from NUL-delimited changed paths; unknown inputs keep full coverage."""
import argparse
import json
import sys

LANGUAGES = {
    "actions": ("ubuntu-latest", "none"),
    "javascript-typescript": ("ubuntu-latest", "none"),
    "python": ("ubuntu-latest", "none"),
    "rust": ("ubuntu-latest", "none"),
    "swift": ("macos-15", "manual"),
}
CHECKS = ("native", "packages", "tray", "omarchy", "powershell", "macos_lifecycle")
WINDOWS_SCRIPTS = {
    "build-windows-portable.ps1", "build-windows-installer.ps1",
    "test-windows-installer-path.ps1", "windows-license-files.ps1",
    "windows-portable-payload.ps1", "build-windows-msix.ps1",
}


def select_checks(paths):
    paths = list(paths)
    checks = dict.fromkeys(CHECKS, False)
    languages = set()
    if not paths:
        checks = dict.fromkeys(CHECKS, True)
        languages.update(LANGUAGES)
    for path in paths:
        if path.startswith(".github/") or path in {"scripts/ci-scope.py", "scripts/test_ci_scope.py"}:
            checks = dict.fromkeys(CHECKS, True)
            languages.update(LANGUAGES)
        elif path in {"LICENSE", "ACKNOWLEDGEMENTS.md"} or path.startswith("sounds/"):
            checks = dict.fromkeys(CHECKS, True)
        elif path.endswith(".md"):
            continue
        elif path.startswith(("assets/website/", "packaging/apt/")):
            checks["packages"] = True
            if path.endswith((".js", ".ts", ".html")):
                languages.add("javascript-typescript")
        elif path.startswith(("packaging/waybar/", "packaging/i3blocks/", "packaging/polybar/")) or path in {
            "scripts/test_waybar_module.py", "scripts/test_i3blocks_module.py", "scripts/test_polybar_module.py",
        }:
            if path.endswith(".py"):
                languages.add("python")
        elif path.startswith("packaging/linux-tray/") or path == "scripts/install-linux-tray.py":
            checks["tray"] = True
            languages.add("python" if path.endswith(".py") else "rust")
        elif path.startswith("packaging/omarchy-bar/") or path in {
            "scripts/export-omarchy-plugin.py", "scripts/test_omarchy_controller.py",
        }:
            checks["omarchy"] = True
            if path.endswith(".py"):
                languages.add("python")
            elif path.endswith(".qml"):
                languages.add("javascript-typescript")
        elif path.startswith(("src/windows/", "packaging/windows/")) or path.removeprefix("scripts/") in WINDOWS_SCRIPTS:
            checks["powershell"] = True
            if path.endswith(".rs"):
                languages.add("rust")
        elif path.startswith("tools/windows-qualification/"):
            if path.endswith(".py"):
                languages.add("python")
            elif path.endswith((".rs", ".toml", ".lock")):
                languages.add("rust")
            elif path.endswith(".ps1"):
                checks["powershell"] = True
        else:
            # Shared engine/protocol, installers, build inputs and unfamiliar paths
            # can affect every consumer. Prefer extra work to a missing platform.
            checks = dict.fromkeys(CHECKS, True)
            if path.endswith(".swift"):
                languages.add("swift")
            elif path.endswith(".py"):
                languages.add("python")
            elif path.endswith((".rs", ".toml", ".lock")):
                languages.add("rust")
            else:
                languages.update(LANGUAGES)
    matrix = [{"language": language, "os": os_name, "build-mode": mode}
              for language, (os_name, mode) in LANGUAGES.items() if language in languages]
    return checks, matrix


def scope(paths):
    """Keep the existing two-output interface for callers selecting core builds."""
    checks, _ = select_checks(paths)
    return {name: checks[name] for name in ("native", "packages")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    paths = [] if args.full else [p.decode("utf-8", errors="surrogateescape")
                                 for p in sys.stdin.buffer.read().split(b"\0") if p]
    selected, matrix = select_checks(paths)
    for name, enabled in selected.items():
        print(f"{name}={str(enabled).lower()}")
    print("codeql=" + json.dumps(matrix, separators=(",", ":")))
