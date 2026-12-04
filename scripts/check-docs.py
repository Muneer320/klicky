#!/usr/bin/env python3
from __future__ import annotations

import fnmatch
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
SKIP_PARTS = {".git", "target", "node_modules"}


_LINK_OPEN = re.compile(r"\[[^\]]*\]\(")
_MAX_NESTING = 32


def _skip_space(text: str, i: int) -> int:
    while i < len(text) and text[i].isspace():
        i += 1
    return i


def _scan_destination(text: str, i: int) -> tuple[str, int] | None:
    """Scan an inline link destination starting at ``i``.

    Returns the destination and the index after it, or None when it is not one.
    A bare destination may hold balanced parentheses, and a backslash escapes the
    next character. The scan is linear, so unfinished links cannot stall it.
    """
    if text.startswith("<", i):
        j = i + 1
        while j < len(text) and text[j] not in ">\n":
            j += 1
        if j < len(text) and text[j] == ">":
            return text[i + 1 : j], j + 1
        return None
    depth = 0
    j = i
    while j < len(text):
        char = text[j]
        if char == "\\" and j + 1 < len(text):
            j += 2
            continue
        if char.isspace():
            break
        if char == "(":
            depth += 1
            if depth > _MAX_NESTING:
                return None
        elif char == ")":
            if depth == 0:
                break
            depth -= 1
        j += 1
    if depth != 0 or j == i:
        return None
    return text[i:j], j


def _skip_title(text: str, i: int) -> int | None:
    """Return the index after an optional quoted or parenthesised title at ``i``."""
    if i >= len(text) or text[i] not in "\"'(":
        return i
    closer = ")" if text[i] == "(" else text[i]
    j = i + 1
    while j < len(text):
        if text[j] == "\\":
            j += 2
            continue
        if text[j] == closer:
            return j + 1
        if text[j] == "(" and closer == ")":
            return None
        j += 1
    return None


def markdown_link_destinations(text: str):
    """Yield the destination of every inline link in ``text``."""
    for opening in _LINK_OPEN.finditer(text):
        i = _skip_space(text, opening.end())
        scanned = _scan_destination(text, i)
        if scanned is None:
            continue
        destination, i = scanned
        after = _skip_space(text, i)
        if after > i:
            titled = _skip_title(text, after)
            if titled is None:
                continue
            after = _skip_space(text, titled)
        if after < len(text) and text[after] == ")":
            yield destination


def repository_files(pattern: str):
    for folder, directories, filenames in os.walk(ROOT):
        current = Path(folder)
        directories[:] = sorted(
            name
            for name in directories
            if name not in SKIP_PARTS and not (current == ROOT and name == ".venv")
        )
        for name in sorted(filenames):
            if name != "AGENTS.md" and fnmatch.fnmatch(name, pattern):
                yield Path(folder) / name


def check_em_dashes(errors: list[str]) -> None:
    for path in repository_files("*"):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if chr(0x2014) in text:
            errors.append(f"em dash: {path.relative_to(ROOT)}")


def check_markdown_links(errors: list[str]) -> None:
    for path in repository_files("*.md"):
        text = path.read_text(encoding="utf-8")
        for target in markdown_link_destinations(text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target = target.split("#", 1)[0]
            target = target.replace(r"\(", "(").replace(r"\)", ")")
            if target and not (path.parent / unquote(target)).resolve().exists():
                errors.append(f"broken link: {path.relative_to(ROOT)} -> {target}")


def check_svg(errors: list[str]) -> None:
    for path in repository_files("*.svg"):
        try:
            ET.parse(path)
        except ET.ParseError as error:
            errors.append(f"invalid SVG: {path.relative_to(ROOT)}: {error}")


def main() -> int:
    errors: list[str] = []
    check_em_dashes(errors)
    check_markdown_links(errors)
    check_svg(errors)

    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1

    print("Documentation checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
