#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fnmatch
import html as html_module
import ipaddress
import os
import socket
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
SKIP_PARTS = {".git", "target", "node_modules"}


# A "[", or a "]" with the "(" that makes it end a label. Targets are read where a
# label ends, so brackets inside it cannot hide the link. An odd number of
# backslashes escapes a bracket, which then opens or closes nothing.
_BRACKET = re.compile(r"(?<!\\)(?:\\\\)*(\[|\]\(?)")
_MAX_NESTING = 32
# HTML block tags can interrupt a paragraph; inline tags such as <em> cannot.
_BLOCK_HTML_TAGS = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|"
    "dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|"
    "frameset|h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|menuitem|"
    "nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|tbody|"
    "td|tfoot|th|thead|title|tr|track|ul"
)
_BLOCK_BREAK = re.compile(
    r"\n(?:[ \t]*\n| {0,3}(?:#{1,6}(?:[ \t]|$)|>|"
    r"(?:[-+*]|1[.)])[ \t]+(?=\S)|`{3,}|~{3,}|(?:-+|=+)[ \t]*$|"
    r"(?:\*[ \t]*){3,}$|(?:_[ \t]*){3,}$|(?:-[ \t]*){3,}$|"
    r"<!--|<\?|(?-i:<![A-Z])|(?-i:<!\[CDATA\[)|</?(?:script|pre|style|textarea)(?:[ \t>]|$)|"
    rf"</?(?:{_BLOCK_HTML_TAGS})(?:[ \t]|/?>|$)))",
    re.MULTILINE | re.IGNORECASE,
)


def _skip_space(text: str, i: int) -> int:
    while i < len(text) and text[i].isspace():
        i += 1
    return i


_ANGLE_STOP = re.compile(r"[>\n]")


def _scan_destination(
    text: str, i: int, angle_stop: list[int] | None = None
) -> tuple[int, int, int] | None:
    """Scan an inline link destination starting at ``i``.

    Returns destination bounds and the next index, or None when it is not one.
    A bare destination may hold balanced parentheses, and a backslash escapes the
    next character. The scan is linear, so unfinished links cannot stall it.
    ``angle_stop`` remembers where the last angle destination ended, so many
    unfinished ``<`` openers share one search instead of each rescanning the text.
    """
    if text.startswith("<", i):
        if angle_stop is None:
            angle_stop = [-1]
        if angle_stop[0] < i:
            found = _ANGLE_STOP.search(text, i + 1)
            angle_stop[0] = found.start() if found else len(text)
        j = angle_stop[0]
        if j < len(text) and text[j] == ">":
            return i + 1, j, j + 1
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
    return i, j, j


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
    angle_stop = [-1]
    position = 0
    checked = 0
    open_labels = 0
    while True:
        bracket = _BRACKET.search(text, position)
        if bracket is None:
            return
        position = bracket.end()
        # A label cannot continue into another Markdown block.
        if _BLOCK_BREAK.search(text, checked, bracket.start()):
            open_labels = 0
        checked = position
        if bracket[1] == "[":
            open_labels += 1
            continue
        labelled = open_labels > 0
        open_labels -= labelled
        if bracket[1] == "]":
            continue
        i = _skip_space(text, position)
        scanned = _scan_destination(text, i, angle_stop)
        if scanned is None:
            continue
        start, end, i = scanned
        after = _skip_space(text, i)
        if after > i:
            titled = _skip_title(text, after)
            if titled is None:
                continue
            after = _skip_space(text, titled)
        if after < len(text) and text[after] == ")":
            # A title cannot consume links in a following Markdown block.
            if _BLOCK_BREAK.search(text, bracket.end(), after):
                continue
            yield text[start:end]
            # Whatever sits inside this link, such as a quoted title, is not another
            # link. A "](" with no "[" is not a link, so keep looking inside it.
            if labelled:
                position = after + 1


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


def _check_markdown_file_links(path, text, errors, external_links=None, tracked=None):
    visible_text = "\n".join(
        _without_inline_code(line) for _n, line in _visible_lines(text)
    )
    for destination in markdown_link_destinations(visible_text):
        _check_destination(path, destination, errors, external_links, tracked)
    definitions, duplicates = reference_definitions(text)
    for label, line in duplicates:
        errors.append(
            f"duplicate link reference: {_display_path(path)}:{line} [{label}]"
        )
    for destination, _line in definitions.values():
        _check_destination(path, destination, errors, external_links, tracked)
    for number, line in _visible_lines(text):
        line = _without_inline_code(line)
        if _REFERENCE_DEF_RE.match(line):
            continue
        for match in _REFERENCE_USE_RE.finditer(line):
            label = match.group(2) or match.group(1)
            if label.startswith("^"):
                continue
            if _normalise_label(label) not in definitions:
                errors.append(
                    f"undefined link reference: "
                    f"{_display_path(path)}:{number} [{label}]"
                )
    for destination, _line in html_link_destinations(text):
        _check_destination(path, destination, errors, external_links, tracked)


def check_markdown_links(errors: list[str], external_links=None) -> None:
    """Check inline, reference-style and HTML links in Markdown files.

    Local destinations must exist, and fragments into Markdown files must
    match a heading or explicit HTML anchor in the target. External URLs
    are collected into ``external_links`` (URL to first source file) when
    given, so the caller can check them separately; they are never fetched
    here, which keeps the default run deterministic and offline.
    """
    tracked = tracked_repository_paths()
    for path in repository_files("*.md"):
        text = path.read_text(encoding="utf-8")
        _check_markdown_file_links(path, text, errors, external_links, tracked)


def check_svg(errors: list[str]) -> None:
    for path in repository_files("*.svg"):
        try:
            ET.parse(path)
        except ET.ParseError as error:
            errors.append(f"invalid SVG: {path.relative_to(ROOT)}: {error}")


# External URLs that cannot be checked automatically, mapped to the reason
# they are exempt. Keep this list short: prefer fixing the link, and only
# add an entry when the destination works for people but reliably rejects
# automated requests. Each entry must say how it was verified instead.
EXTERNAL_LINK_ALLOWLIST: dict[str, str] = {
    # Repository settings pages return 404 to unauthenticated requests;
    # they are maintainer-only links in docs/CONTRIBUTOR_AVATARS.md.
    "https://github.com/Muneer320/klicky/settings/branches": "Maintainer-only settings page (404 unauthenticated).",
    "https://github.com/Muneer320/klicky/settings/environments": "Maintainer-only settings page (404 unauthenticated).",
    "https://github.com/Muneer320/klicky/settings/rules": "Maintainer-only settings page (404 unauthenticated).",
    "https://github.com/Muneer320/klicky/settings/variables/actions": "Maintainer-only settings page (404 unauthenticated).",
}

_ANCHOR_CACHE: dict[tuple[str, int, int], set[str]] = {}
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
_REFERENCE_DEF_RE = re.compile(
    r"^\s{0,3}(?:>\s*)?\[([^\]]+)\]:\s*"
    r"(?:<([^>\s]+)>|(\S+))"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*$"
)
_REFERENCE_USE_RE = re.compile(r"(?<!\\)!?\[([^\]]*)\]\[([^\]]*)\]")
_AUTOLINK_RE = re.compile(r"<((?:https?://|mailto:)[^>\s]+)>", re.IGNORECASE)
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_INLINE_CODE_RE = re.compile(r"(`+)(.+?)\1")


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _visible_lines(text: str):
    """Yield (line number, line) outside fenced code and HTML comments.

    Text after a closing ``-->`` on the same line is visible again and is
    preserved; a fence marker inside a comment does not open a fence.
    """
    fence_char = ""
    fence_len = 0
    in_comment = False
    for number, raw in enumerate(text.splitlines(), start=1):
        if in_comment:
            if "-->" not in raw:
                continue
            raw = raw.split("-->", 1)[1]
            in_comment = False
            if not raw.strip():
                continue
        fence = _FENCE_RE.match(raw)
        if fence_char:
            marker, rest = fence.groups() if fence else ("", "")
            if (
                marker[:1] == fence_char
                and len(marker) >= fence_len
                and not rest.strip()
            ):
                fence_char = ""
            continue
        if fence and not (fence.group(1).startswith("`") and "`" in fence.group(2)):
            fence_char = fence.group(1)[0]
            fence_len = len(fence.group(1))
            continue
        line = raw
        while "<!--" in line:
            before, _, after = line.partition("<!--")
            if "-->" in after:
                line = before + after.split("-->", 1)[1]
            else:
                line = before
                in_comment = True
                break
        yield number, line


def _without_inline_code(line: str) -> str:
    return _INLINE_CODE_RE.sub("", line)


def _normalise_label(label: str) -> str:
    return " ".join(label.split()).casefold()


def reference_definitions(text: str):
    """Return ({label: (destination, line)}, [duplicate-label errors])."""
    definitions: dict[str, tuple[str, int]] = {}
    duplicates: list[tuple[str, int]] = []
    for number, line in _visible_lines(text):
        match = _REFERENCE_DEF_RE.match(_without_inline_code(line))
        if not match:
            continue
        label = _normalise_label(match.group(1))
        if label.startswith("^"):  # Footnote definition, not a link.
            continue
        destination = match.group(2) or match.group(3)
        if label in definitions:
            duplicates.append((match.group(1), number))
        else:
            definitions[label] = (destination, number)
    return definitions, duplicates


def _srcset_candidates(value: str) -> list[str]:
    candidates = []
    rest = value.strip().lstrip(",")
    while rest:
        parts = rest.split(None, 1)
        url = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ""
        if url.endswith(","):
            url = url.rstrip(",")
        elif rest:
            _descriptor, separator, remainder = rest.partition(",")
            rest = remainder.strip() if separator else ""
        if url and not url.lower().startswith("data:"):
            candidates.append(url)
        rest = rest.lstrip(",").strip()
    return candidates


class _HtmlLinkParser(HTMLParser):
    """Collect destinations with a real HTML attribute parser.

    Quoted values containing attribute-like text are not mistaken for
    attributes, every relevant attribute on a tag is collected (both
    ``src`` and ``srcset``), and a duplicated attribute keeps its first
    occurrence, as in browsers.
    """

    _ATTRIBUTES = {
        "a": ("href",),
        "link": ("href",),
        "img": ("src", "srcset"),
        "source": ("src", "srcset"),
    }

    def __init__(self, line_numbers):
        super().__init__(convert_charrefs=True)
        self.line_numbers = line_numbers
        self.destinations = []
        self.anchors = []

    def _line(self):
        index = self.getpos()[0] - 1
        return self.line_numbers[index] if index < len(self.line_numbers) else 1

    def handle_starttag(self, tag, attrs):
        first = {}
        for name, value in attrs:
            first.setdefault(name.lower(), value)
        for anchor_attr in ("id", "name"):
            if first.get(anchor_attr):
                self.anchors.append(first[anchor_attr])
        for attr in self._ATTRIBUTES.get(tag.lower(), ()):
            value = first.get(attr)
            if not value:
                continue
            if attr == "srcset":
                for candidate in _srcset_candidates(value):
                    self.destinations.append((candidate, self._line()))
            else:
                self.destinations.append((value, self._line()))

    handle_startendtag = handle_starttag


def _parse_html(text: str):
    lines = list(_visible_lines(text))
    visible = "\n".join(_without_inline_code(line) for _n, line in lines)
    parser = _HtmlLinkParser([number for number, _line in lines])
    parser.feed(visible)
    parser.close()
    return parser, visible, lines


def html_link_destinations(text: str) -> list[tuple[str, int]]:
    parser, visible, lines = _parse_html(text)
    destinations = list(parser.destinations)
    for match in _AUTOLINK_RE.finditer(visible):
        index = visible.count("\n", 0, match.start())
        line = lines[index][0] if index < len(lines) else 1
        destinations.append((match.group(1), line))
    return destinations


def github_heading_slug(heading: str) -> str:
    """Slugify a heading the way GitHub builds its anchor."""
    text = re.sub(r"\s+#*\s*$", "", heading.strip())
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"!?\[([^\]]*)\]\[[^\]]*\]", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_module.unescape(text).replace("`", "")
    slug_chars = []
    for char in text.strip().lower():
        if char.isalnum() or char in "_-":
            slug_chars.append(char)
        elif char.isspace():
            slug_chars.append("-")
    return "".join(slug_chars)


def document_anchors(path: Path) -> set[str]:
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return set()
    if key in _ANCHOR_CACHE:
        return _ANCHOR_CACHE[key]
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    previous = ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    for _number, line in _visible_lines(text):
        heading = None
        atx = re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line)
        if atx:
            heading = atx.group(1)
        elif re.match(r"^\s{0,3}(=+|-+)\s*$", line) and previous.strip():
            if not re.match(r"^\s*(?:[-*+]|\d+[.)])\s", previous):
                heading = previous.strip()
        if heading is not None:
            slug = github_heading_slug(heading)
            if slug:
                seen = counts.get(slug, 0)
                candidate = slug if seen == 0 else f"{slug}-{seen}"
                while candidate in anchors:
                    seen += 1
                    candidate = f"{slug}-{seen}"
                counts[slug] = seen + 1
                anchors.add(candidate)
        previous = line
    parser, _visible, _lines = _parse_html(text)
    anchors.update(parser.anchors)
    _ANCHOR_CACHE[key] = anchors
    return anchors


def tracked_repository_paths():
    """Return (tracked files, tracked directories) as POSIX paths.

    Local links are verified against what Git tracks, not merely what
    exists on this filesystem: a renamed or deleted target, an untracked
    file, and a case mismatch that Windows would hide are all broken
    links for readers. Returns None outside a Git work tree, where the
    caller falls back to existence plus escape checks.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-z"],
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    files = {
        entry.decode("utf-8", "surrogateescape")
        for entry in result.stdout.split(b"\0")
        if entry
    }
    directories = set()
    for name in files:
        parent = Path(name).parent
        while str(parent) != ".":
            directories.add(parent.as_posix())
            parent = parent.parent
    return files, directories


def _check_destination(path, destination, errors, external_links=None, tracked=None):
    destination = html_module.unescape(destination.strip())
    destination = re.sub(r"\\([\\`*{}\[\]()#+\-.!_>~|])", r"\1", destination)
    if not destination or destination == "#":
        return
    if destination.startswith("//"):
        if external_links is not None:
            external_links.setdefault("https:" + destination, path)
        return
    if _SCHEME_RE.match(destination):
        if destination.lower().startswith(("http://", "https://")):
            if external_links is not None:
                external_links.setdefault(destination, path)
        return
    target_part, _, fragment = destination.partition("#")
    target_part = urllib.parse.unquote(target_part.split("?", 1)[0])
    fragment = urllib.parse.unquote(fragment)
    if target_part:
        if target_part.startswith("/"):
            target = ROOT / target_part.lstrip("/")
        else:
            target = path.parent / target_part
        target = Path(os.path.normpath(target))
    else:
        target = path
    try:
        relative = target.relative_to(ROOT)
    except ValueError:
        errors.append(f"broken link: {_display_path(path)} -> {target_part}")
        return
    if tracked is None:
        tracked = tracked_repository_paths()
    if tracked is not None and str(relative) != ".":
        files, directories = tracked
        if relative.as_posix() not in files | directories:
            errors.append(f"broken link: {_display_path(path)} -> {target_part}")
            return
    if not target.exists():
        errors.append(f"broken link: {_display_path(path)} -> {target_part}")
        return
    try:
        target.resolve().relative_to(ROOT.resolve())
    except ValueError:
        errors.append(f"broken link: {_display_path(path)} -> {target_part}")
        return
    if not fragment or target.suffix.lower() not in {".md", ".markdown"}:
        return
    if re.fullmatch(r"L\d+(?:-L\d+)?", fragment):
        return
    anchor = fragment.removeprefix("user-content-")
    if anchor not in document_anchors(target):
        errors.append(f"broken anchor: {_display_path(path)} -> {destination}")


def _check_markdown_structure_file(path, text, errors) -> None:
    """Flag an unclosed fenced code block, which swallows the rest."""
    fence_char = ""
    fence_len = 0
    fence_line = 0
    in_comment = False
    for number, raw in enumerate(text.splitlines(), start=1):
        if in_comment:
            if "-->" in raw:
                in_comment = False
            continue
        if not fence_char and "<!--" in raw and "-->" not in raw.split("<!--", 1)[1]:
            in_comment = True
            continue
        fence = _FENCE_RE.match(raw)
        if not fence:
            continue
        marker, rest = fence.groups()
        if fence_char:
            if (
                marker[:1] == fence_char
                and len(marker) >= fence_len
                and not rest.strip()
            ):
                fence_char = ""
        elif not (marker.startswith("`") and "`" in rest):
            fence_char = marker[0]
            fence_len = len(marker)
            fence_line = number
    if fence_char:
        errors.append(f"unclosed fenced code block: {_display_path(path)}:{fence_line}")


def check_markdown_structure(errors: list[str]) -> None:
    for path in repository_files("*.md"):
        text = path.read_text(encoding="utf-8")
        _check_markdown_structure_file(path, text, errors)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Surface redirects to the caller instead of following them."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _validate_public_url(url: str, resolver=None):
    """Return a failure string unless every resolved address is public.

    Policy: only http/https, a host is required, literal addresses must
    be globally routable, and DNS names must resolve exclusively to
    globally routable addresses. This is checked for the initial URL and
    again for every redirect hop before that hop is requested.

    Residual limit: urllib resolves the name again when connecting, so a
    DNS answer that changes between validation and connection (rebinding
    / TOCTOU) is not fully excluded without connection pinning. The
    scheduled workflow therefore also runs with read-only permissions and
    no persisted checkout credentials, and stays non-blocking.
    """
    try:
        parsed = urllib.parse.urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as error:
        return f"invalid URL: {error}"
    if parsed.scheme not in {"http", "https"}:
        return f"blocked scheme: {parsed.scheme or '(none)'}"
    if not hostname:
        return "invalid URL: missing host"
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None:
        return None if literal.is_global else "blocked non-public address"
    if resolver is None:
        resolver = socket.getaddrinfo
    try:
        answers = resolver(
            hostname,
            port or (443 if parsed.scheme == "https" else 80),
            proto=socket.IPPROTO_TCP,
        )
    except (OSError, UnicodeError) as error:
        return f"DNS resolution failed: {error}"
    if not answers:
        return "DNS resolution failed: no addresses"
    for answer in answers:
        sockaddr = answer[4]
        try:
            address = ipaddress.ip_address(sockaddr[0])
        except (IndexError, TypeError, ValueError):
            return "DNS resolution failed: malformed answer"
        if not address.is_global:
            return "blocked non-public address"
    return None


def check_external_url(
    url, timeout=10.0, retries=2, opener=None, sleep=None, resolver=None
):
    """Return None if the URL answers, else a short failure description.

    Every hop is validated against the public-only policy in
    ``_validate_public_url`` before it is requested; redirects are
    followed manually (at most five) so a redirect to a non-public
    destination is refused rather than fetched. HEAD is tried first,
    with a GET fallback for servers that reject it. Only transient
    failures (network errors, 408/425/429 and 5xx) are retried, with a
    bounded backoff that honours Retry-After.
    """
    if url in EXTERNAL_LINK_ALLOWLIST:
        return None
    if opener is None:
        opener = urllib.request.build_opener(_NoRedirectHandler())
    if sleep is None:
        sleep = time.sleep
    failure = "no response"
    for attempt in range(retries + 1):
        retry_after = None
        transient = False
        current_url = url.split("#", 1)[0]
        method = "HEAD"
        for _hop in range(6):
            blocked = _validate_public_url(current_url, resolver=resolver)
            if blocked is not None:
                return blocked
            request = urllib.request.Request(
                current_url,
                method=method,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (compatible; KlickyDocsLinkCheck/1.0; "
                        "+https://github.com/Muneer320/klicky)"
                    ),
                    "Accept": "*/*",
                },
            )
            try:
                with opener.open(request, timeout=timeout) as response:
                    status = response.status
                    headers = response.headers or {}
            except urllib.error.HTTPError as error:
                status = error.code
                headers = error.headers or {}
                error.close()
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                failure = f"{type(error).__name__}: {error}"
                transient = True
                break
            if status < 300:
                return None
            if status in {301, 302, 303, 307, 308}:
                location = headers.get("Location")
                if not location:
                    return f"HTTP {status} without Location"
                if status == 303:
                    method = "GET"
                current_url = urllib.parse.urljoin(current_url, location)
                current_url = current_url.split("#", 1)[0]
                continue
            failure = f"HTTP {status}"
            transient = status in {408, 425, 429} or status >= 500
            retry_after = headers.get("Retry-After")
            if method == "HEAD" and status in {403, 405, 501}:
                method = "GET"
                current_url = url.split("#", 1)[0]
                continue
            break
        else:
            return "too many redirects"
        if not transient or attempt >= retries:
            return failure
        delay = min(2**attempt, 8)
        if retry_after and str(retry_after).isdigit():
            delay = min(int(retry_after), 30)
        sleep(delay)
    return failure


def check_external_links(external_links, timeout=10.0, retries=2, workers=8):
    """Check each external URL once, with bounded concurrency."""
    urls = sorted(external_links)
    if not urls:
        return []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = pool.map(
            lambda url: check_external_url(url, timeout=timeout, retries=retries),
            urls,
        )
        failures = list(results)
    return [
        f"{_display_path(external_links[url])}: external link failed: "
        f"{url} ({failure})"
        for url, failure in zip(urls, failures)
        if failure is not None
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Check documentation links and Markdown structure. The default "
            "run is offline and deterministic; --external additionally "
            "fetches external URLs and is meant for scheduled, "
            "non-blocking runs."
        )
    )
    parser.add_argument(
        "--external",
        action="store_true",
        help="also check external http(s) links over the network",
    )
    parser.add_argument(
        "--external-timeout",
        type=float,
        default=10.0,
        help="per-request timeout in seconds for --external (default: 10)",
    )
    parser.add_argument(
        "--external-retries",
        type=int,
        default=2,
        help="retries for transient external failures (default: 2)",
    )
    parser.add_argument(
        "--external-workers",
        type=int,
        default=8,
        help="concurrent external checks (default: 8)",
    )
    args = parser.parse_args(argv)
    if (
        args.external_timeout <= 0
        or args.external_retries < 0
        or args.external_workers < 1
    ):
        parser.error("external timeout/workers must be positive, retries non-negative")
    errors: list[str] = []
    external_links: dict[str, Path] = {}
    check_em_dashes(errors)
    check_markdown_structure(errors)
    check_markdown_links(errors, external_links)
    check_svg(errors)
    if args.external:
        errors.extend(
            check_external_links(
                external_links,
                timeout=args.external_timeout,
                retries=args.external_retries,
                workers=args.external_workers,
            )
        )
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    if args.external:
        print(
            "Documentation checks passed "
            f"(including {len(external_links)} external links)."
        )
    else:
        print("Documentation checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
