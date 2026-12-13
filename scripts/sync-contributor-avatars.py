#!/usr/bin/env python3
"""Synchronize contributor avatars from the credited GitHub profiles."""
import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
PROFILE = re.compile(r"^\| \[([^\]]+)\]\(https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))\) \|")


def profiles(credits):
    section = credits.split("## People behind Klicky\n", 1)[1].split("\n## ", 1)[0]
    names = []
    seen = set()
    for line in section.splitlines():
        match = PROFILE.match(line)
        if not match:
            continue
        name = match[2]
        if name.lower() in seen:
            raise ValueError(f"Duplicate contributor profile: {name}")
        seen.add(name.lower())
        names.append(name)
    if not names:
        raise ValueError("No credited GitHub profiles found")
    return names


def avatar(name, website=False):
    size = 56 if website else 48
    extra = ' loading="lazy" referrerpolicy="no-referrer"' if website else ""
    title = f' title="{name}"'
    img = f'<img src="https://github.com/{name}.png?size=96" width="{size}" height="{size}"{extra} alt="{name}"'
    if website:
        return f'          <li><a href="https://github.com/{name}"{title}>{img} /></a></li>'
    return f'<a href="https://github.com/{name}">{img}{title}></a>'


def replace_block(text, start, end, lines):
    if text.count(start) != 1:
        raise ValueError(f"Expected exactly one block: {start}")
    before, rest = text.split(start, 1)
    _, after = rest.split(end, 1)
    return before + start + "\n" + "\n".join(lines) + "\n" + end + after


def render(readme, website, names):
    rows = [avatar(name) + ("<br>" if (i + 1) % 5 == 0 and i + 1 < len(names) else "")
            for i, name in enumerate(names)]
    return (
        replace_block(readme, '<p align="center">\n<!-- contributor-avatars -->',
                      '<!-- /contributor-avatars -->\n</p>', rows),
        replace_block(website, '        <ul class="contributor-faces" aria-label="Contributor profiles">',
                      '        </ul>', [avatar(name, True) for name in names]),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    paths = [ROOT / "README.md", ROOT / "packaging/apt/index.html"]
    original = [p.read_text(encoding="utf-8") for p in paths]
    updated = render(*original, profiles((ROOT / "CONTRIBUTORS.md").read_text(encoding="utf-8")))
    changed = [p for p, old, new in zip(paths, original, updated) if old != new]
    if args.check and changed:
        parser.exit(1, "Contributor avatars need synchronization\n")
    if not args.check:
        for p, old, new in zip(paths, original, updated):
            if old != new:
                p.write_text(new, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
