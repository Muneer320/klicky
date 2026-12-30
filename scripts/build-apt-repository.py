#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import html
import os
import re
import shutil
import subprocess
import tempfile
from functools import cmp_to_key
from pathlib import Path
from typing import Callable, NamedTuple
from urllib.parse import urlsplit


FINGERPRINT = re.compile(r"[0-9A-Fa-f]{40}")
PRESERVED_OUTPUTS = {".git", "CNAME"}
# Pages copied verbatim from packaging/apt.
STATIC_PAGES = ("404.html", "guide.html", "privacy.html", "sitemap.xml", "robots.txt")
# Pages whose relative asset URLs are rewritten after rendering.
SITE_PAGES = ("index.html", "changelog.html", "guide.html", "privacy.html", "404.html")
# The changelog page is rendered from CHANGELOG.md so the page cannot drift from
# the file. Only versions in the published stable list are presented as releases;
# development entries stay in their own section and no version is invented.
CHANGELOG_TEMPLATE = "packaging/apt/changelog.html"
CHANGELOG_RELEASE = re.compile(
    r"(?P<version>\d+\.\d+\.\d+)(?:\s+-\s+(?P<date>\d{4}-\d{2}-\d{2}))?"
)
CHANGELOG_DESTINATION = re.compile(
    r"(?P<url>(?:[^()\s]|\([^()\s]*\))+)\)"
)
CHANGELOG_CODE = re.compile(r"`(?P<code>[^`\n]+)`")
CHANGELOG_SCHEMES = {"http", "https"}
CHANGELOG_MARKERS = (
    "LATEST_VERSION", "RELEASE_COUNT", "TOC", "RELEASES", "UNRELEASED", "EARLIER",
)
CHANGELOG_MARKER = re.compile(
    r"\{\{(" + "|".join(CHANGELOG_MARKERS) + r")\}\}")
REPOSITORY_URL = "https://github.com/Muneer320/klicky"
RELEASES_URL = f"{REPOSITORY_URL}/releases"
COMMIT_URL = f"{REPOSITORY_URL}/commit"


def validate_fingerprint(value: str) -> str:
    value = value.strip()
    if not FINGERPRINT.fullmatch(value):
        raise ValueError(
            "fingerprint must contain exactly 40 hexadecimal characters")
    return value.upper()


def validate_public_url(value: str) -> str:
    value = value.rstrip("/")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError(
            "public repository URL must be an HTTPS URL without a query or fragment")
    return value


def collect_package_sources(
    existing_root: Path | None, incoming: list[Path]
) -> dict[str, Path]:
    packages: dict[str, Path] = {}
    if existing_root and existing_root.exists():
        for package in sorted(existing_root.rglob("*.deb")):
            packages[package.name] = package
    for package in incoming:
        packages[package.name] = package
    return packages


def render_sources(public_url: str) -> str:
    public_url = validate_public_url(public_url)
    return (
        "Types: deb\n"
        f"URIs: {public_url}\n"
        "Suites: stable\n"
        "Components: main\n"
        "Architectures: amd64\n"
        "Signed-By: /etc/apt/keyrings/klicky-archive-keyring.gpg\n"
    )


def render_distributions(fingerprint: str) -> str:
    fingerprint = validate_fingerprint(fingerprint)
    return (
        "Origin: Klicky\n"
        "Label: Klicky\n"
        "Codename: stable\n"
        "Suite: stable\n"
        "Architectures: amd64\n"
        "Components: main\n"
        "Description: Klicky stable APT repository\n"
        f"SignWith: {fingerprint}\n"
    )


def command_output(command: list[str]) -> str:
    return subprocess.check_output(command, text=True).strip()


def validate_package(path: Path) -> str:
    if not path.is_file():
        raise ValueError(f"package not found: {path}")
    package = command_output(["dpkg-deb", "--field", str(path), "Package"])
    architecture = command_output(
        ["dpkg-deb", "--field", str(path), "Architecture"]
    )
    version = command_output(["dpkg-deb", "--field", str(path), "Version"])
    if package != "klicky":
        raise ValueError(f"unexpected package name in {path}: {package}")
    if architecture != "amd64":
        raise ValueError(f"unexpected architecture in {path}: {architecture}")
    return version


def compare_packages(left: tuple[Path, str], right: tuple[Path, str]) -> int:
    left_version = left[1]
    right_version = right[1]
    if subprocess.run(
        ["dpkg", "--compare-versions", left_version, "lt", right_version]
    ).returncode == 0:
        return -1
    if subprocess.run(
        ["dpkg", "--compare-versions", left_version, "gt", right_version]
    ).returncode == 0:
        return 1
    return 0


def render_index(public_url: str, versions: list[str], fingerprint: str) -> str:
    public_url = validate_public_url(public_url)
    fingerprint = validate_fingerprint(fingerprint)
    if not versions:
        raise ValueError("at least one package version is required")

    template_path = Path(__file__).resolve(
    ).parent.parent / "packaging/apt/index.html"
    template = template_path.read_text(encoding="utf-8")
    items = "".join(
        f"<li>klicky {html.escape(version)}</li>" for version in versions
    )
    grouped_fingerprint = " ".join(
        fingerprint[index: index + 4] for index in range(0, len(fingerprint), 4)
    )
    replacements = {
        "{{PUBLIC_URL}}": html.escape(public_url, quote=True),
        "{{VERSIONS}}": items,
        "{{LATEST_VERSION}}": html.escape(versions[-1]),
        "{{FINGERPRINT}}": grouped_fingerprint,
    }
    for marker, value in replacements.items():
        template = template.replace(marker, value)
    return template


class ChangelogSection(NamedTuple):
    name: str
    entries: tuple[str, ...]


class ChangelogRelease(NamedTuple):
    version: str
    date: str | None
    sections: tuple[ChangelogSection, ...]


class Changelog(NamedTuple):
    unreleased: ChangelogRelease | None
    releases: tuple[ChangelogRelease, ...]
    skipped: tuple[str, ...]


def freeze_release(value: dict | None) -> ChangelogRelease | None:
    if value is None:
        return None
    return ChangelogRelease(
        version=value["version"],
        date=value["date"],
        sections=tuple(
            ChangelogSection(name=section["name"], entries=tuple(section["entries"]))
            for section in value["sections"]
        ),
    )


def parse_changelog(text: str) -> Changelog:
    """Read the release sections of CHANGELOG.md.

    Only ``## <version> - <date>`` headings are releases and ``## Unreleased`` is
    kept apart. Any other heading, an impossible date or a repeated version is
    reported as skipped instead of being rendered as a release.
    """
    releases: list[dict] = []
    unreleased: dict | None = None
    skipped: list[str] = []
    current: dict | None = None
    section: dict | None = None
    entry: list[str] | None = None

    def finish_entry() -> None:
        nonlocal entry
        if entry is not None and section is not None:
            section["entries"].append(" ".join(entry))
        entry = None

    for line in text.splitlines():
        if line.startswith("## "):
            finish_entry()
            section = None
            current = None
            heading = line[3:].strip()
            if heading.lower() == "unreleased":
                if unreleased is None:
                    unreleased = {"version": "", "date": None, "sections": []}
                    current = unreleased
                else:
                    skipped.append(heading)
                continue
            match = CHANGELOG_RELEASE.fullmatch(heading)
            if match is None or any(
                release["version"] == match.group("version") for release in releases
            ):
                skipped.append(heading)
                continue
            date = match.group("date")
            if date is not None:
                try:
                    datetime.date.fromisoformat(date)
                except ValueError:
                    skipped.append(heading)
                    continue
            current = {"version": match.group("version"),
                       "date": date, "sections": []}
            releases.append(current)
            continue
        if line.startswith("### "):
            finish_entry()
            section = None
            if current is None:
                continue
            name = line[4:].strip()
            if name:
                section = {"name": name, "entries": []}
                current["sections"].append(section)
            continue
        if line.startswith("- "):
            finish_entry()
            if section is not None:
                entry = [line[2:].strip()]
            continue
        if not line.strip():
            finish_entry()
            continue
        if entry is not None:
            entry.append(line.strip())
    finish_entry()
    return Changelog(
        unreleased=freeze_release(unreleased),
        releases=tuple(freeze_release(release) for release in releases),
        skipped=tuple(skipped),
    )


def upstream_version(version: str) -> str:
    """Strip the Debian revision so ``0.9.0-1`` matches the ``0.9.0`` heading."""
    match = re.fullmatch(r"(?P<upstream>\d+\.\d+\.\d+)(?:-\S+)?", version)
    return match.group("upstream") if match else version


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split(".") if part.isdigit())


def format_release_date(value: str | None) -> str:
    if value is None:
        return "Date not recorded"
    day = datetime.date.fromisoformat(value)
    return f"{day.day} {day.strftime('%B %Y')}"


def release_notes_ref(version: str) -> str:
    """Repository revision a released version's notes are read at."""
    return f"v{version}"


def working_copy_ref(source_commit: str | None) -> str:
    """Repository revision for notes read from the working copy.

    Development and earlier-history entries come from the checkout, so they
    resolve at the commit the build recorded, or at master when it recorded none.
    """
    value = (source_commit or "").strip()
    return value if re.fullmatch(r"[0-9A-Fa-f]{7,40}", value) else "master"


def split_changelog_link(text: str, position: int) -> tuple[str, str, int] | None:
    """Return ``(label, url, end)`` for the Markdown link at ``position``.

    A complete code span is one unit inside the label, so a closing bracket
    inside one does not end it. An opening bracket or a line break outside a
    code span still means this is not a link this renderer resolves, which is
    the behaviour the label pattern had before code spans were supported.
    """
    if text[position] != "[":
        return None
    index = position + 1
    while index < len(text):
        char = text[index]
        if char in "\n[":
            return None
        if char == "`":
            span = CHANGELOG_CODE.match(text, index)
            index = span.end() if span is not None else index + 1
            continue
        if char == "]" and text.startswith("](", index):
            if index == position + 1:
                return None
            destination = CHANGELOG_DESTINATION.match(text, index + 2)
            if destination is None:
                return None
            return (
                text[position + 1:index],
                destination.group("url"),
                destination.end(),
            )
        index += 1
    return None


def skip_malformed_bracket(text: str, position: int) -> int:
    """Return the index just past a bracket run that is not a link.

    The whole run stays literal, so a nested opening bracket cannot re-scan a
    later ``](`` and linkify part of a malformed label.
    """
    index = position + 1
    while index < len(text):
        char = text[index]
        if char == "\n":
            return index
        if char == "`":
            span = CHANGELOG_CODE.match(text, index)
            index = span.end() if span is not None else index + 1
            continue
        if char == "]":
            return index + 1
        index += 1
    return len(text)


def render_changelog_link(label: str, url: str, ref: str) -> str:
    """Render one Markdown link, rejecting unsafe destinations.

    The label is already escaped, and a code span inside it keeps the whole link
    clickable with a code-formatted label. ``ref`` is the revision a
    repository-relative destination resolves at, so a released note links to the
    file as it stood at its release tag.
    """
    rendered = CHANGELOG_CODE.sub(
        lambda code: f"<code>{code.group('code')}</code>", label)
    if "`" in url:
        # A code span inside a destination is not a usable URL.
        return rendered
    try:
        parsed = urlsplit(url)
    except ValueError:
        # A malformed destination such as https://[broken must not stop the
        # build; the label stays as plain text.
        return rendered
    if parsed.scheme:
        if parsed.scheme.lower() not in CHANGELOG_SCHEMES:
            return rendered
        return f'<a href="{url}" target="_blank" rel="noopener noreferrer">{rendered}</a>'
    if parsed.netloc or url.startswith("//"):
        return rendered
    if url.startswith("#"):
        return f'<a href="{url}">{rendered}</a>'
    # Relative destinations in CHANGELOG.md point at repository files, which are
    # not published with the website, so resolve them on GitHub at the revision
    # these notes were read from.
    path = url.removeprefix("./")
    revision = html.escape(ref, quote=True)
    return (
        f'<a href="{REPOSITORY_URL}/blob/{revision}/{path}" '
        f'target="_blank" rel="noopener noreferrer">{rendered}</a>'
    )


def render_changelog_inline(text: str, ref: str) -> str:
    """Escape a changelog value, then allow only http(s)/relative links and code.

    One left-to-right scan decides what each position is, so nothing is stashed
    or substituted back into the text: a link written inside backticks stays
    literal, and a code span inside a link label keeps the whole link clickable
    with a code-formatted label.
    """
    escaped = html.escape(text, quote=True)
    rendered: list[str] = []
    position = 0
    while position < len(escaped):
        code = CHANGELOG_CODE.match(escaped, position)
        if code is not None:
            rendered.append(f"<code>{code.group('code')}</code>")
            position = code.end()
            continue
        link = split_changelog_link(escaped, position)
        if link is not None:
            label, url, end = link
            rendered.append(render_changelog_link(label, url, ref))
            position = end
            continue
        if escaped[position] == "[":
            # A bracket run that is not a link stays literal as a whole.
            end = skip_malformed_bracket(escaped, position)
            rendered.append(escaped[position:end])
            position = end
            continue
        rendered.append(escaped[position])
        position += 1
    return "".join(rendered)


def render_changelog_sections(
    release: ChangelogRelease, indent: str, ref: str
) -> list[str]:
    lines: list[str] = []
    for section in release.sections:
        if not section.entries:
            # A heading with no bullets has nothing to show; an empty list would
            # only add noise to the page.
            continue
        lines.append(f"{indent}<h3>{html.escape(section.name)}</h3>")
        lines.append(f"{indent}<ul>")
        for entry in section.entries:
            lines.append(
                f"{indent}  <li>{render_changelog_inline(entry, ref)}</li>")
        lines.append(f"{indent}</ul>")
    return lines


def read_tagged_changelog(version: str, root: Path | None = None) -> str | None:
    """Read CHANGELOG.md as it stood at the release tag for ``version``.

    Returns None when the tag, the file at it, or its text cannot be read, so the
    caller can show an explicit unavailable state for that release.
    """
    root = root or Path(__file__).resolve().parent.parent
    try:
        # A missing tag is an expected outcome, so keep git's complaint out of the
        # build log; the page reports the unavailable state instead.
        # Decode as UTF-8 explicitly: the host locale must not decide whether a
        # tagged changelog decodes.
        return subprocess.check_output(
            ["git", "-C", str(root), "show", f"v{version}:CHANGELOG.md"],
            encoding="utf-8",
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        return None


def resolve_release_notes(
    version: str,
    tagged_changelog: Callable[[str], str | None],
) -> tuple[ChangelogRelease | None, str]:
    """Return the notes for one published version and where they came from.

    Released notes are read at the release tag, so the page cannot describe
    something other than what shipped. There is no working-copy fallback: a tag
    that cannot be read leaves that release in an explicit unavailable state
    rather than presenting unreleased text as shipped.
    """
    tagged_text = tagged_changelog(version)
    if tagged_text is None:
        return None, "unavailable"
    tagged = {
        release.version: release
        for release in parse_changelog(tagged_text).releases
    }
    return tagged.get(version), "tag"


def render_changelog_release(
    version: str,
    release: ChangelogRelease | None,
    *,
    ref: str,
    open_by_default: bool = False,
    release_link: bool = True,
    notes: str | None = None,
) -> str:
    """Render one stable version, which always exists in the published list."""
    anchor = html.escape(f"v{version}", quote=True)
    label = html.escape(version)
    opened = " open" if open_by_default else ""
    lines = [
        f'        <details class="release" id="{anchor}"{opened}>',
        "          <summary>",
        f'            <span class="release-version">{label}</span>',
    ]
    if release is None:
        state = ("Release notes unavailable" if notes == "unavailable"
                 else "No changelog entry recorded")
        lines.append(f'            <span class="release-date">{state}</span>')
    elif release.date is None:
        lines.append(
            '            <span class="release-date">Date not recorded</span>')
    else:
        lines.append(
            f'            <time class="release-date" datetime="{release.date}">'
            f"{format_release_date(release.date)}</time>")
    lines.append("          </summary>")
    # The release link describes the published package, so it stays whether or
    # not the tagged notes could be read.
    if release_link:
        lines.append(
            f'          <p class="release-links"><a href="{RELEASES_URL}/tag/v{label}" '
            'target="_blank" rel="noopener noreferrer">'
            f"Release v{label} on GitHub</a></p>")
    if release is None:
        if notes == "unavailable":
            lines.append(
                f'          <p class="release-note">The notes for {label} could not be '
                f"read: <code>CHANGELOG.md</code> at <code>v{label}</code> is not "
                "available in this build. Nothing from the current working copy is "
                "shown here.</p>")
        else:
            lines.append(
                f'          <p class="release-note">Version {label} was published in '
                "the stable archive, but <code>CHANGELOG.md</code> at "
                f"<code>v{label}</code> has no entry for it.</p>")
        lines.append("        </details>")
        return "\n".join(lines)
    lines.extend(render_changelog_sections(release, "          ", ref))
    lines.append("        </details>")
    return "\n".join(lines)


def render_changelog_commit(source_commit: str | None) -> str:
    if not source_commit:
        return "<span class=\"commit\">not recorded for this build</span>"
    value = source_commit.strip()
    if not re.fullmatch(r"[0-9A-Fa-f]{7,40}", value):
        return f'<span class="commit">{html.escape(value, quote=True)}</span>'
    short = html.escape(value[:7], quote=True)
    return (
        f'<a class="commit" href="{COMMIT_URL}/{html.escape(value, quote=True)}" '
        f'target="_blank" rel="noopener noreferrer">{short}</a>'
    )


def render_changelog_unreleased(
    changelog: Changelog, source_commit: str | None
) -> str:
    lines = [
        '        <section id="unreleased">',
        '          <p class="eyebrow">In development</p>',
        "          <h2>Merged, not released.</h2>",
        '          <div class="dev-note">',
        "            <p><strong>Development only.</strong> These entries come from "
        "<code>CHANGELOG.md</code> on master at commit "
        f"{render_changelog_commit(source_commit)}. They may not exist in any "
        "downloadable build, may be internal, platform-limited or feature-gated "
        "work, and they are not a release promise or a date. Nothing here is part "
        "of a released version.</p>",
        "          </div>",
    ]
    release = changelog.unreleased
    recorded = release is not None and any(
        section.entries for section in release.sections)
    if not recorded:
        # Headings without entries render nothing, so the section needs its own
        # statement rather than a blank body.
        lines.append(
            '          <p>No development entries are recorded in '
            "<code>CHANGELOG.md</code> right now.</p>")
    else:
        lines.extend(render_changelog_sections(
            release, "          ", working_copy_ref(source_commit)))
    lines.append("        </section>")
    return "\n".join(lines)


def render_changelog_earlier(releases: list[ChangelogRelease], ref: str) -> str:
    """Keep changelog history that has no published package, clearly not released."""
    if not releases:
        return ""
    lines = [
        '        <section id="earlier">',
        '          <p class="eyebrow">Earlier history</p>',
        "          <h2>Before the first package.</h2>",
        "          <p>These changelog entries predate the stable packages in this "
        "archive. They are kept as history and are not stable release entries.</p>",
    ]
    for release in releases:
        lines.append(
            render_changelog_release(
                release.version, release, ref=ref, release_link=False))
    lines.append("        </section>")
    return "\n".join(lines)


def validate_changelog_template(template: str) -> None:
    """Reject a template that cannot be substituted completely.

    Markers are replaced in one pass over the template only, so a note that
    mentions a marker stays literal text. That makes the template the one place
    where a mistyped or unsupported marker would reach the page unsubstituted.
    """
    if "{{" in CHANGELOG_MARKER.sub("", template):
        raise ValueError(
            f"{CHANGELOG_TEMPLATE} contains a template marker that is not supported")
    missing = set(CHANGELOG_MARKERS) - set(CHANGELOG_MARKER.findall(template))
    if missing:
        raise ValueError(
            f"{CHANGELOG_TEMPLATE} does not use " + ", ".join(sorted(missing)))


def render_changelog(
    versions: list[str],
    changelog_text: str,
    tagged_changelog: Callable[[str], str | None],
    source_commit: str | None = None,
    template: str | None = None,
) -> str:
    """Render packaging/apt/changelog.html from the canonical CHANGELOG.md."""
    if not versions:
        raise ValueError("at least one package version is required")
    changelog = parse_changelog(changelog_text)
    published = sorted(
        {upstream_version(version) for version in versions},
        key=version_key,
        reverse=True,
    )
    if template is None:
        template_path = (
            Path(__file__).resolve().parent.parent / CHANGELOG_TEMPLATE)
        template = template_path.read_text(encoding="utf-8")
    validate_changelog_template(template)

    blocks = []
    for index, version in enumerate(published):
        release, notes = resolve_release_notes(version, tagged_changelog)
        blocks.append(render_changelog_release(
            version, release, ref=release_notes_ref(version),
            open_by_default=index == 0, notes=notes))
    # Only versions older than the first published package are history. A newer
    # heading with no package behind it is not earlier history and is not shown.
    earliest = version_key(published[-1])
    earlier = [
        release for release in changelog.releases
        if release.version not in published
        and version_key(release.version) < earliest
    ]
    toc = [
        '        <strong>Stable releases</strong>',
        *(f'        <a href="#v{html.escape(version, quote=True)}">'
          f"{html.escape(version)}</a>" for version in published),
        "        <strong>Development</strong>",
        '        <a href="#unreleased">In development</a>',
    ]
    if earlier:
        toc.append("        <strong>History</strong>")
        toc.append('        <a href="#earlier">Earlier history</a>')
    replacements = {
        "LATEST_VERSION": html.escape(published[0]),
        "RELEASE_COUNT": str(len(published)),
        "TOC": "\n".join(toc),
        "RELEASES": "\n".join(blocks),
        "UNRELEASED": render_changelog_unreleased(changelog, source_commit),
        "EARLIER": render_changelog_earlier(
            earlier, working_copy_ref(source_commit)),
    }
    # One pass only: a marker written inside inserted notes stays literal text
    # instead of being expanded a second time.
    rendered = CHANGELOG_MARKER.sub(
        lambda match: replacements[match.group(1)], template)
    # Every marker in the template is substituted, so the page may only carry the
    # markers the inserted values themselves contain.
    inserted = sum(
        len(CHANGELOG_MARKER.findall(value)) for value in replacements.values())
    if len(CHANGELOG_MARKER.findall(rendered)) != inserted:
        raise ValueError("an unresolved template marker is left in the changelog page")
    return rendered


def detect_source_commit() -> str | None:
    root = Path(__file__).resolve().parent.parent
    try:
        return command_output(["git", "-C", str(root), "rev-parse", "HEAD"])
    except (OSError, subprocess.CalledProcessError):
        return None


def copy_site_assets(output: Path) -> None:
    root = Path(__file__).resolve().parent.parent
    shutil.copytree(root / "assets/website", output / "assets")
    shutil.copytree(root / "assets/branding", output / "assets/branding")
    shutil.copy2(root / "assets/branding/social-preview.png",
                 output / "assets/social-preview.png")
    shutil.copy2(root / "assets/branding/social-preview.jpg",
                 output / "assets/social-preview.jpg")
    for name in STATIC_PAGES:
        shutil.copy2(root / "packaging/apt" / name, output / name)
    for name in ("install.sh", "install.ps1", "uninstall.sh", "uninstall.ps1"):
        shutil.copy2(root / "scripts" / name, output / name)



# Only relative website asset URLs are rewritten; package and installer URLs
# must remain stable. Hash the final CSS bytes after versioning its font URLs.
ASSET_ATTRIBUTE = re.compile(r'(\b(?:src|href|poster)\s*=\s*["\'])(/?assets/[^"\'?#]+)(?:\?v=[0-9a-f]{64})?(["\'])')
FONT_URL = re.compile(r'(url\(["\']?)(fonts/[^)"\'?#]+)(?:\?v=[0-9a-f]{64})?(["\']?\))')


def asset_version(path: Path) -> str:
    data = path.read_bytes()
    if not data:
        raise ValueError(f"Empty website asset: {path}")
    return hashlib.sha256(data).hexdigest()


def version_site_assets(output: Path) -> None:
    def rewrite(match: re.Match, base: Path) -> str:
        prefix, name, suffix = match.groups()
        return f"{prefix}{name}?v={asset_version(base / name.lstrip('/'))}{suffix}"

    css = output / "assets/site.css"
    asset_version(css)
    css.write_text(FONT_URL.sub(
        lambda match: rewrite(match, css.parent),
        css.read_text(encoding="utf-8"),
    ), encoding="utf-8", newline="\n")
    for name in SITE_PAGES:
        page = output / name
        page.write_text(ASSET_ATTRIBUTE.sub(
            lambda match: rewrite(match, output),
            page.read_text(encoding="utf-8"),
        ), encoding="utf-8", newline="\n")


def build_repository(
    output: Path,
    existing_root: Path | None,
    incoming: list[Path],
    fingerprint: str,
    public_url: str,
    source_commit: str | None = None,
) -> None:
    fingerprint = validate_fingerprint(fingerprint)
    public_url = validate_public_url(public_url)
    sources = collect_package_sources(existing_root, incoming)
    if not sources:
        raise ValueError("no Debian packages were provided")

    packages_with_versions = [
        (path, validate_package(path)) for path in sources.values()
    ]
    packages_with_versions.sort(key=cmp_to_key(compare_packages))

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="klicky-apt-", dir=output.parent) as temp:
        temp_root = Path(temp)
        repository = temp_root / "repository"
        publish = temp_root / "publish"
        package_dir = temp_root / "packages"
        (repository / "conf").mkdir(parents=True)
        package_dir.mkdir()
        publish.mkdir()

        (repository / "conf" / "distributions").write_text(
            render_distributions(fingerprint)
        )

        for package, _ in packages_with_versions:
            staged = package_dir / package.name
            shutil.copy2(package, staged)
            subprocess.run(
                [
                    "reprepro",
                    "--keepunreferencedfiles",
                    "--basedir",
                    str(repository),
                    "includedeb",
                    "stable",
                    str(staged),
                ],
                check=True,
            )

        subprocess.run(
            ["reprepro", "--basedir", str(repository), "check", "stable"],
            check=True,
        )

        package_index = (
            repository / "dists/stable/main/binary-amd64/Packages"
        )
        package_index_gzip = package_index.with_name("Packages.gz")
        packages_output = subprocess.check_output(
            ["dpkg-scanpackages", "--multiversion",
                "--arch", "amd64", "pool", "/dev/null"],
            cwd=repository,
            text=True,
        )
        package_index.write_text(packages_output)
        package_index_gzip.write_bytes(
            gzip.compress(packages_output.encode("utf-8"), mtime=0)
        )

        release_path = repository / "dists/stable/Release"
        release_options = [
            "-o",
            "APT::FTPArchive::Release::Origin=Klicky",
            "-o",
            "APT::FTPArchive::Release::Label=Klicky",
            "-o",
            "APT::FTPArchive::Release::Codename=stable",
            "-o",
            "APT::FTPArchive::Release::Suite=stable",
            "-o",
            "APT::FTPArchive::Release::Architectures=amd64",
            "-o",
            "APT::FTPArchive::Release::Components=main",
            "-o",
            "APT::FTPArchive::Release::Description=Klicky stable APT repository",
        ]
        with release_path.open("w", encoding="utf-8", newline="\n") as release:
            subprocess.run(
                ["apt-ftparchive", *release_options, "release", "dists/stable"],
                cwd=repository,
                stdout=release,
                check=True,
            )

        passphrase = os.environ.get("APT_GPG_PASSPHRASE", "") + "\n"
        signature_args = [
            "gpg",
            "--batch",
            "--yes",
            "--pinentry-mode",
            "loopback",
            "--passphrase-fd",
            "0",
            "--local-user",
            fingerprint,
            "--digest-algo",
            "SHA256",
        ]
        for signature_path, signature_mode in (
            (repository / "dists/stable/InRelease", "--clearsign"),
            (repository / "dists/stable/Release.gpg", "--detach-sign"),
        ):
            subprocess.run(
                [
                    *signature_args,
                    "--output",
                    str(signature_path),
                    signature_mode,
                    str(release_path),
                ],
                input=passphrase,
                text=True,
                check=True,
            )

        required = [
            repository / "dists" / "stable" / "InRelease",
            repository / "dists" / "stable" / "Release",
            repository / "dists" / "stable" / "Release.gpg",
            repository / "dists" / "stable" / "main" / "binary-amd64" / "Packages",
            repository / "dists" / "stable" / "main" / "binary-amd64" / "Packages.gz",
        ]
        missing = [str(path) for path in required if not path.is_file()]
        if missing:
            raise RuntimeError(f"repository export is incomplete: {missing}")

        shutil.copytree(repository / "dists", publish / "dists")
        shutil.copytree(repository / "pool", publish / "pool")
        (publish / ".nojekyll").write_text("")
        (publish / "klicky.sources").write_text(render_sources(public_url))

        subprocess.run(
            [
                "gpg",
                "--batch",
                "--yes",
                "--output",
                str(publish / "klicky-archive-keyring.gpg"),
                "--export",
                fingerprint,
            ],
            check=True,
        )
        subprocess.run(
            [
                "gpg",
                "--batch",
                "--yes",
                "--armor",
                "--output",
                str(publish / "klicky-archive-keyring.asc"),
                "--export",
                fingerprint,
            ],
            check=True,
        )
        subprocess.run(
            [
                "gpgv",
                "--keyring",
                str(publish / "klicky-archive-keyring.gpg"),
                str(publish / "dists" / "stable" / "InRelease"),
            ],
            check=True,
        )

        versions = [version for _, version in packages_with_versions]
        (publish / "index.html").write_text(
            render_index(public_url, versions, fingerprint), encoding="utf-8")
        changelog_text = (Path(__file__).resolve().parent.parent /
                          "CHANGELOG.md").read_text(encoding="utf-8")
        (publish / "changelog.html").write_text(
            render_changelog(
                versions,
                changelog_text,
                tagged_changelog=read_tagged_changelog,
                source_commit=source_commit,
            ),
            encoding="utf-8",
            newline="\n",
        )
        copy_site_assets(publish)
        version_site_assets(publish)

        output.mkdir(parents=True, exist_ok=True)
        for path in output.iterdir():
            if path.name in PRESERVED_OUTPUTS:
                continue
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        for path in publish.iterdir():
            shutil.move(str(path), output / path.name)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build the signed Klicky APT repository")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--existing-root", type=Path)
    parser.add_argument("--fingerprint", required=True)
    parser.add_argument("--public-url", required=True)
    parser.add_argument(
        "--source-commit",
        help="Commit the changelog was read at; defaults to git HEAD",
    )
    parser.add_argument("deb", type=Path, nargs="+")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    build_repository(
        output=args.output,
        existing_root=args.existing_root,
        incoming=args.deb,
        fingerprint=args.fingerprint,
        public_url=args.public_url,
        source_commit=args.source_commit or detect_source_commit(),
    )


if __name__ == "__main__":
    main()
