import importlib.util
import os
import re
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("build-apt-repository.py")
CHANGELOG_FIXTURES = Path(__file__).with_name("fixtures") / "changelog"
REPOSITORY_ROOT = MODULE_PATH.parent.parent
spec = importlib.util.spec_from_file_location("apt_repository", MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Unable to load {MODULE_PATH}")
apt_repository = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apt_repository)


class AptRepositoryTests(unittest.TestCase):
    def test_fingerprint_is_normalized(self):
        value = "0123456789abcdef0123456789abcdef01234567"
        self.assertEqual(
            apt_repository.validate_fingerprint(value), value.upper())

    def test_invalid_fingerprint_is_rejected(self):
        for value in ("short", "g" * 40, "0" * 39, "0" * 41):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    apt_repository.validate_fingerprint(value)

    def test_repository_url_requires_https(self):
        self.assertEqual(
            apt_repository.validate_public_url("https://example.com/klicky/"),
            "https://example.com/klicky",
        )
        with self.assertRaises(ValueError):
            apt_repository.validate_public_url("http://example.com/klicky")

    def test_incoming_package_overrides_existing_package(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / "existing" / "pool" / "main" / "k" / "klicky"
            incoming = root / "incoming"
            existing.mkdir(parents=True)
            incoming.mkdir()
            old = existing / "klicky_0.3.0-1_amd64.deb"
            new = incoming / old.name
            old.write_bytes(b"old")
            new.write_bytes(b"new")

            packages = apt_repository.collect_package_sources(
                root / "existing", [new])

            self.assertEqual(packages, {old.name: new})

    def test_incoming_package_preserves_other_existing_versions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / "existing" / "pool" / "main" / "k" / "klicky"
            incoming = root / "incoming"
            existing.mkdir(parents=True)
            incoming.mkdir()
            old = existing / "klicky_0.2.0-1_amd64.deb"
            new = incoming / "klicky_0.3.0-1_amd64.deb"
            old.write_bytes(b"old")
            new.write_bytes(b"new")

            packages = apt_repository.collect_package_sources(
                root / "existing", [new])

            self.assertEqual(packages, {old.name: old, new.name: new})

    def test_deb822_source_uses_repository_keyring(self):
        source = apt_repository.render_sources(
            "https://muneer320.github.io/klicky")
        self.assertIn("Types: deb", source)
        self.assertIn("Suites: stable", source)
        self.assertIn("Components: main", source)
        self.assertIn("Architectures: amd64", source)
        self.assertIn(
            "Signed-By: /etc/apt/keyrings/klicky-archive-keyring.gpg", source
        )

    def test_repository_index_is_static_accessible_and_complete(self):
        page = apt_repository.render_index(
            "https://muneer320.github.io/klicky",
            ["0.3.0-1"],
            "DBB67AE478D2FFCEC6637B559899E554D3580D8F",
        )

        self.assertIn("Signed Linux archive &amp; package history", page)
        self.assertIn("0.3.0-1", page)
        self.assertIn("sudo apt install klicky", page)
        self.assertIn(
            "DBB6 7AE4 78D2 FFCE C663 7B55 9899 E554 D358 0D8F", page)
        css = (MODULE_PATH.parent.parent / "assets/website/site.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"prefers-color-scheme:\s*dark")
        self.assertIn('href="#main"', page)
        self.assertIn('<script src="assets/site.js" defer></script>', page)
        self.assertNotIn("https://fonts.", page)

    def test_product_page_preserves_navigation_packs_and_archive_paths(self):
        class Elements(HTMLParser):
            def __init__(self):
                super().__init__()
                self.ids = []
                self.links = []

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if "id" in attrs:
                    self.ids.append(attrs["id"])
                if tag == "a":
                    self.links.append(attrs["href"])

        page = apt_repository.render_index(
            "https://example.com/klicky", ["0.3.0-1"], "A" * 40
        )
        elements = Elements()
        elements.feed(page)
        self.assertEqual(len(elements.ids), len(set(elements.ids)))
        for link in elements.links:
            if link.startswith("#"):
                self.assertIn(link[1:], elements.ids)
            elif not link.startswith("https://") and not link.startswith(("guide.html", "assets/audio/")):
                self.assertIn(link, {
                    "klicky.sources", "klicky-archive-keyring.gpg",
                    "klicky-archive-keyring.asc", "dists/stable/InRelease",
                    "./", "install.sh", "install.ps1", "privacy.html",
                    "assets/demo/klicky-demo.mp4", "changelog.html",
                })
        for pack in (MODULE_PATH.parent.parent / "sounds").iterdir():
            if pack.is_dir():
                self.assertIn(pack.name, page)
        self.assertNotIn("{{", page)
        self.assertIn("not a live typing or latency demonstration", " ".join(page.split()))
        css = (MODULE_PATH.parent.parent / "assets/website/site.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"prefers-reduced-motion:\s*reduce")
        self.assertIn("The character is imaginary.", " ".join(page.split()))

    def test_index_escapes_dynamic_archive_metadata(self):
        page = apt_repository.render_index(
            "https://example.com/klicky", [
                '<img src=x onerror="bad">'], "A" * 40
        )
        self.assertNotIn('<img src=x onerror="bad">', page)
        self.assertIn("&lt;img", page)


class ChangelogPageTests(unittest.TestCase):
    """The changelog page is rendered from CHANGELOG.md, never hand written."""

    def render(self, fixture, versions=("1.2.0-1", "1.1.0-1", "1.0.0-1"), **kwargs):
        text = (CHANGELOG_FIXTURES / fixture).read_text(encoding="utf-8")
        # Fixture text stands in for the release tag's changelog.
        kwargs.setdefault("tagged_changelog", lambda version: text)
        return apt_repository.render_changelog(list(versions), text, **kwargs)

    def test_parser_reads_every_release_and_its_sections(self):
        text = (CHANGELOG_FIXTURES / "multiple-releases.md").read_text(
            encoding="utf-8")
        changelog = apt_repository.parse_changelog(text)

        self.assertEqual(
            [release.version for release in changelog.releases],
            ["1.2.0", "1.1.0", "1.0.0"],
        )
        self.assertEqual(
            [release.date for release in changelog.releases],
            ["2026-02-01", "2026-01-15", "2026-01-01"],
        )
        self.assertEqual(
            [section.name for section in changelog.releases[0].sections],
            ["Added", "Fixed"],
        )
        self.assertEqual(
            len(changelog.releases[0].sections[0].entries), 2)
        self.assertEqual(changelog.skipped, ())

    def test_unreleased_stays_out_of_the_release_list(self):
        changelog = apt_repository.parse_changelog(
            (CHANGELOG_FIXTURES / "multiple-releases.md").read_text(encoding="utf-8"))

        self.assertEqual(changelog.unreleased.version, "")
        self.assertEqual(
            [section.name for section in changelog.unreleased.sections], ["Added"])
        self.assertNotIn("", [release.version for release in changelog.releases])

    def test_missing_date_is_shown_as_missing(self):
        page = self.render("missing-date.md", versions=("2.0.0-1",))

        self.assertIn("Date not recorded", page)
        self.assertNotIn("<time", page)
        self.assertIn('id="v2.0.0"', page)

    def test_malformed_headings_are_skipped(self):
        text = (CHANGELOG_FIXTURES / "malformed-heading.md").read_text(
            encoding="utf-8")
        changelog = apt_repository.parse_changelog(text)

        self.assertEqual(
            [release.version for release in changelog.releases], ["3.0.2"])
        self.assertEqual(
            changelog.skipped,
            ("v3.0.0 - 2026-03-01", "3.0.1 - 2026-02-30", "Release notes"),
        )
        page = self.render("malformed-heading.md", versions=("3.0.2-1",))
        self.assertNotIn("prefixed version", page)
        self.assertNotIn("impossible date", page)
        self.assertNotIn("prose heading", page)
        self.assertIn("still a release", page)

    def test_changelog_values_are_escaped(self):
        page = self.render("special-characters.md", versions=("4.0.0-1",))

        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("&quot;quotes&quot;", page)
        self.assertIn("&amp;", page)
        self.assertIn("<code>klicky switch &lt;pack&gt;</code>", page)
        self.assertIn(
            'href="https://github.com/example/repo/pull/4?tab=files&amp;diff=split"',
            page,
        )

    def test_unsafe_destinations_are_rendered_as_text(self):
        text = ("## 1.0.0 - 2026-01-01\n\n### Fixed\n\n"
                "- [danger](javascript:alert(1)) and [other](//example.com/x).\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)

        self.assertNotIn("javascript:", page)
        self.assertNotIn('href="//example.com/x"', page)
        self.assertIn("danger", page)

    def test_repository_relative_links_point_at_the_release_tag(self):
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- See [the skill](.agents/skills/verify-klicky/SKILL.md).\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)

        # A released note must show the file as it stood at its release tag, not
        # whatever master says today.
        self.assertIn(
            "https://github.com/Muneer320/klicky/blob/v1.0.0/.agents/skills/"
            "verify-klicky/SKILL.md",
            page,
        )
        self.assertNotIn("blob/master/.agents", page)

    def test_development_relative_links_use_the_recorded_commit(self):
        commit = "0123456789abcdef0123456789abcdef01234567"
        text = ("## Unreleased\n\n### Added\n\n"
                "- See [the skill](.agents/skills/verify-klicky/SKILL.md).\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: None,
            source_commit=commit)
        development = page.split('id="unreleased"', 1)[1]

        self.assertIn(
            "https://github.com/Muneer320/klicky/blob/0123456789abcdef0123456789"
            "abcdef01234567/.agents/skills/verify-klicky/SKILL.md",
            development,
        )

    def test_development_relative_links_fall_back_to_master(self):
        text = ("## Unreleased\n\n### Added\n\n"
                "- See [the skill](.agents/skills/verify-klicky/SKILL.md).\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: None)
        development = page.split('id="unreleased"', 1)[1]

        self.assertIn("blob/master/.agents/skills/verify-klicky/SKILL.md",
                      development)

    def test_link_label_keeps_its_code_span(self):
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- See [`klicky status`](https://example.com/help) for details.\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)

        self.assertIn(
            '<a href="https://example.com/help" target="_blank" '
            'rel="noopener noreferrer"><code>klicky status</code></a>',
            page,
        )

    def test_code_spans_and_links_keep_their_order(self):
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- Run `klicky status`, see [`klicky status`]"
                "(https://example.com/help), then `klicky switch`.\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)
        release = page.split('id="v1.0.0"', 1)[1].split("</details>", 1)[0]

        self.assertEqual(release.count("<code>klicky status</code>"), 2)
        self.assertLess(release.index("<code>klicky status</code>"),
                        release.index('<a href="https://example.com/help"'))
        self.assertLess(release.index('<a href="https://example.com/help"'),
                        release.index("<code>klicky switch</code>"))

    def test_note_text_is_never_used_as_a_placeholder(self):
        # The renderer must not reserve any text of its own: the earlier version
        # stashed code spans as NUL-number-NUL, so a note containing that text
        # came back as a code span.
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- A note with \x001\x00 and \x000\x00 and `real code`.\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)
        release = page.split('id="v1.0.0"', 1)[1].split("</details>", 1)[0]

        self.assertIn("\x001\x00 and \x000\x00", release)
        self.assertIn("<code>real code</code>", release)
        self.assertNotIn("<code>1</code>", release)
        self.assertNotIn("<code>0</code>", release)

    def test_link_label_keeps_a_bracketed_code_span(self):
        # A closing bracket inside a code span must not end the link label.
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- See [`items[0]`](docs/CLI.md) and `plain`.\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)
        release = page.split('id="v1.0.0"', 1)[1].split("</details>", 1)[0]

        self.assertIn(
            '<a href="https://github.com/Muneer320/klicky/blob/v1.0.0/docs/CLI.md" '
            'target="_blank" rel="noopener noreferrer"><code>items[0]</code></a>',
            release,
        )
        self.assertNotIn("](docs/CLI.md)", release)
        self.assertIn("<code>plain</code>", release)

    def test_malformed_nested_label_is_not_partially_linkified(self):
        # A nested opening bracket makes the label malformed; the whole bracket
        # run must stay literal instead of a later "](" linkifying part of it.
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- See [items[0](https://example.com) then [ok](https://example.org).\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)
        release = page.split('id="v1.0.0"', 1)[1].split("</details>", 1)[0]

        self.assertIn("[items[0](https://example.com)", release)
        self.assertNotIn('href="https://example.com"', release)
        self.assertIn('href="https://example.org"', release)

    def test_link_label_mixes_code_spans_and_text(self):
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- Run [`--dry-run` first](https://example.com/cli) if needed.\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)

        self.assertIn(
            '<a href="https://example.com/cli" target="_blank" '
            'rel="noopener noreferrer"><code>--dry-run</code> first</a>',
            page,
        )

    def test_only_published_versions_are_releases(self):
        text = (CHANGELOG_FIXTURES / "multiple-releases.md").read_text(
            encoding="utf-8")
        page = apt_repository.render_changelog(
            ["1.2.0-1", "1.1.0-1"], text, tagged_changelog=lambda version: text)
        releases, earlier = page.split('id="earlier"', 1)

        self.assertIn('id="v1.2.0"', releases)
        self.assertIn('id="v1.1.0"', releases)
        # 1.0.0 is older than the first published package, so it is history only.
        self.assertNotIn('id="v1.0.0"', releases)
        self.assertIn('id="v1.0.0"', earlier)
        self.assertEqual(page.count('class="release"'), 3)
        self.assertIn("releases/tag/v1.2.0", releases)
        self.assertNotIn("releases/tag/v1.0.0", page)

    def test_published_version_without_an_entry_is_reported(self):
        page = self.render("multiple-releases.md", versions=("1.3.0-1", "1.2.0-1"))

        self.assertIn("No changelog entry recorded", page)
        self.assertIn("has no entry for it", page)
        self.assertIn('id="v1.3.0"', page)

    def test_development_section_is_separate_and_commit_labelled(self):
        commit = "0123456789abcdef0123456789abcdef01234567"
        page = self.render("multiple-releases.md", source_commit=commit)
        development = page.split('id="unreleased"', 1)[1].split("</section>", 1)[0]

        self.assertIn("Development only", development)
        self.assertIn(f"commit/0123456789abcdef", development)
        self.assertIn("not a release promise", development)
        self.assertIn("Development entry for the next release", development)
        self.assertNotIn("Second release addition", development)

    def test_missing_source_commit_is_stated_not_invented(self):
        page = self.render("multiple-releases.md", source_commit=None)

        self.assertIn("not recorded for this build", page)
        self.assertNotIn("commit/", page.split('id="unreleased"', 1)[1])

    def test_links_are_relative_so_both_base_paths_work(self):
        page = self.render("multiple-releases.md")

        hrefs = re.findall(r'(?:href|src)="([^"]+)"', page)
        self.assertIn("assets/site.css", hrefs)
        self.assertIn("assets/branding/klicky.svg", hrefs)
        self.assertIn("guide.html", hrefs)
        for href in hrefs:
            if href.startswith(("https://", "#")):
                continue
            self.assertFalse(href.startswith("/"), href)
            self.assertFalse(href.startswith("//"), href)

    def test_page_has_no_template_markers_and_unique_anchors(self):
        page = self.render("multiple-releases.md")

        self.assertNotIn("{{", page)
        ids = re.findall(r'id="([^"]+)"', page)
        self.assertEqual(len(ids), len(set(ids)))

    def test_empty_categories_are_parsed_but_not_rendered(self):
        text = (CHANGELOG_FIXTURES / "empty-category.md").read_text(
            encoding="utf-8")
        changelog = apt_repository.parse_changelog(text)

        self.assertEqual(
            [section.name for section in changelog.releases[0].sections],
            ["Added", "Removed", "Fixed"],
        )
        self.assertEqual(changelog.releases[0].sections[1].entries, ())
        page = self.render("empty-category.md", versions=("6.0.0-1",))
        self.assertIn("<h3>Added</h3>", page)
        self.assertIn("<h3>Fixed</h3>", page)
        self.assertNotIn("<h3>Removed</h3>", page)
        self.assertNotIn("<ul>\n          </ul>", page)
        # The Unreleased section holds only an empty heading, so it says so
        # instead of rendering a blank development body.
        development = page.split('id="unreleased"', 1)[1].split("</section>", 1)[0]
        self.assertIn("No development entries are recorded", development)
        self.assertNotIn("<h3>", development)

    def test_newer_master_work_never_becomes_a_release(self):
        # The fixture has a parsed 0.10.0 release heading for a qualified Edge
        # candidate that no stable package was built from, plus Unreleased work
        # merged after it. Neither may appear as stable history.
        commit = "fedcba9876543210fedcba9876543210fedcba98"
        page = self.render(
            "newer-master-than-edge.md", versions=("0.9.0-1",), source_commit=commit)
        stable = page.split('id="unreleased"', 1)[0]
        development = page.split('id="unreleased"', 1)[1]

        self.assertEqual(stable.count('class="release"'), 1)
        self.assertIn('id="v0.9.0"', stable)
        self.assertNotIn("Development work merged", stable)
        # A newer heading with no published package is neither a release nor
        # earlier history, so it must not appear anywhere on the page.
        self.assertNotIn('id="v0.10.0"', page)
        self.assertNotIn("qualified Edge candidate entry", page)
        self.assertNotIn("releases/tag/v0.10.0", page)
        self.assertIn("Development work merged", development)
        self.assertIn("fedcba9", development)

    def test_release_notes_come_from_the_release_tag(self):
        # A published section edited after its tag must not describe the release.
        tagged = "## 1.2.0 - 2026-02-01\n\n### Fixed\n\n- Tagged text that shipped.\n"
        page = apt_repository.render_changelog(
            ["1.2.0-1"],
            (CHANGELOG_FIXTURES / "multiple-releases.md").read_text(encoding="utf-8"),
            tagged_changelog=lambda version: tagged if version == "1.2.0" else None,
        )
        stable = page.split('id="unreleased"', 1)[0]

        self.assertIn("Tagged text that shipped", stable)
        self.assertNotIn("Second release addition", page)
        self.assertNotIn("could not be read", stable)

    def test_unreadable_tag_shows_an_unavailable_state(self):
        page = apt_repository.render_changelog(
            ["1.2.0-1"],
            (CHANGELOG_FIXTURES / "multiple-releases.md").read_text(encoding="utf-8"),
            tagged_changelog=lambda version: None,
        )
        stable = page.split('id="unreleased"', 1)[0]

        self.assertIn("Release notes unavailable", stable)
        self.assertIn("Nothing from the current working copy is shown here", stable)
        # The package exists even when its notes do not, so the release link stays.
        self.assertIn("releases/tag/v1.2.0", stable)
        self.assertNotIn("Second release addition", page)

    def test_literal_markers_in_notes_are_not_expanded(self):
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- A note that mentions {{UNRELEASED}} and {{EARLIER}} literally.\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)

        self.assertIn("{{UNRELEASED}} and {{EARLIER}} literally", page)
        self.assertEqual(page.count('id="unreleased"'), 1)
        self.assertNotIn('id="earlier"', page)

    def test_malformed_link_destination_stays_text(self):
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- See [broken](https://[invalid) and [fine](https://example.com/).\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)

        self.assertIn("broken", page)
        self.assertNotIn('href="https://[invalid"', page)
        self.assertIn('href="https://example.com/"', page)

    def test_link_inside_code_stays_literal(self):
        text = ("## 1.0.0 - 2026-01-01\n\n### Added\n\n"
                "- Run `[x](https://example.com)` as written.\n")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)

        self.assertIn("<code>[x](https://example.com)</code>", page)

    def test_newer_unmatched_version_is_not_earlier_history(self):
        text = (CHANGELOG_FIXTURES / "multiple-releases.md").read_text(encoding="utf-8")
        page = apt_repository.render_changelog(
            ["1.0.0-1"], text, tagged_changelog=lambda version: text)

        # 1.1.0 and 1.2.0 are newer than the only published package.
        self.assertNotIn('id="earlier"', page)
        self.assertNotIn('id="v1.2.0"', page)

    def test_commit_link_keeps_the_commit_style(self):
        page = self.render("multiple-releases.md",
                           source_commit="0123456789abcdef0123456789abcdef01234567")

        self.assertIn('class="commit" href="https://github.com/Muneer320/klicky/'
                      'commit/0123456789abcdef0123456789abcdef01234567"', page)

    def test_tag_without_the_section_reports_no_entry(self):
        # A readable tag whose changelog has no section for the release must not
        # borrow the working copy's notes.
        older = "## 1.1.0 - 2026-01-15\n\n### Changed\n\n- Older entry.\n"
        page = apt_repository.render_changelog(
            ["1.2.0-1"],
            (CHANGELOG_FIXTURES / "multiple-releases.md").read_text(encoding="utf-8"),
            tagged_changelog=lambda version: older,
        )
        stable = page.split('id="unreleased"', 1)[0]

        self.assertIn("No changelog entry recorded", stable)
        self.assertIn("at <code>v1.2.0</code> has no entry", stable)
        self.assertIn("releases/tag/v1.2.0", stable)
        self.assertNotIn("Second release addition", page)

    def test_missing_release_tag_is_reported_as_missing(self):
        self.assertIsNone(apt_repository.read_tagged_changelog("99.99.99"))

    def test_tag_with_undecodable_text_falls_back(self):
        # A latin-1 changelog at the tag must not abort the site build.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "CHANGELOG.md").write_bytes(
                b"# Changelog\n\n## 1.0.0 - 2026-01-01\n\n- caf\xe9 text.\n")
            environment = {
                **os.environ,
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.invalid",
            }
            for command in (
                ["git", "init", "-q"],
                ["git", "add", "CHANGELOG.md"],
                ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add"],
                ["git", "-c", "tag.gpgsign=false", "tag", "v1.0.0"],
            ):
                subprocess.run(command, cwd=root, env=environment, check=True,
                               capture_output=True)

            self.assertIsNone(
                apt_repository.read_tagged_changelog("1.0.0", root=root))

    def test_empty_version_list_is_rejected(self):
        text = (CHANGELOG_FIXTURES / "multiple-releases.md").read_text(
            encoding="utf-8")
        with self.assertRaises(ValueError):
            apt_repository.render_changelog(
                [], text, tagged_changelog=lambda version: text)

    def test_repository_changelog_renders_the_published_history(self):
        versions = ["0.3.0-1", "0.4.0-1", "0.5.0-1", "0.6.0-1", "0.6.1-1",
                    "0.7.0-1", "0.8.0-1", "0.9.0-1"]
        text = (REPOSITORY_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        page = apt_repository.render_changelog(
            versions, text, tagged_changelog=lambda version: text)
        changelog = apt_repository.parse_changelog(text)
        published = {apt_repository.upstream_version(version) for version in versions}
        earliest = min(published, key=apt_repository.version_key)
        # The same rule the renderer applies: a heading newer than the first
        # published package is neither a release nor earlier history.
        earlier = [release for release in changelog.releases
                   if release.version not in published
                   and apt_repository.version_key(release.version)
                   < apt_repository.version_key(earliest)]

        # Substitution is checked structurally, not by scanning for "{{": a note
        # may legitimately mention a marker as text, and the builder rejects an
        # unsupported or missing template marker on its own.
        intro = page.split('class="intro"', 1)[1].split("</p>", 1)[0]
        latest = max((version.split("-")[0] for version in versions),
                     key=apt_repository.version_key)
        self.assertIn(f"latest stable release is {latest}", intro)
        self.assertIn(f"page lists {len(versions)} of them", intro)
        for version in versions:
            upstream = version.split("-")[0]
            self.assertIn(f'id="v{upstream}"', page)
            self.assertIn(f'<a href="#v{upstream}">{upstream}</a>', page)
        self.assertEqual(page.count('class="release"'),
                         len(versions) + len(earlier))
        self.assertIn('id="unreleased"', page)
        self.assertIn('<a href="#unreleased">In development</a>', page)

    def test_repository_changelog_allows_literal_marker_text(self):
        # The real changelog plus a note that mentions a marker: the page keeps
        # the note as text and still substitutes every template marker.
        versions = ["0.9.0-1"]
        text = (REPOSITORY_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        tagged = ("## 0.9.0 - 2026-12-09\n\n### Added\n\n"
                  "- A released note that mentions {{EARLIER}} literally.\n")
        page = apt_repository.render_changelog(
            versions, text, tagged_changelog=lambda version: tagged)

        self.assertIn("mentions {{EARLIER}} literally", page)
        self.assertEqual(page.count('id="unreleased"'), 1)
        self.assertIn("latest stable release is 0.9.0", page)

    def test_unknown_template_marker_is_rejected(self):
        text = (CHANGELOG_FIXTURES / "multiple-releases.md").read_text(
            encoding="utf-8")
        template = (REPOSITORY_ROOT / apt_repository.CHANGELOG_TEMPLATE).read_text(
            encoding="utf-8")

        with self.assertRaises(ValueError):
            apt_repository.render_changelog(
                ["1.2.0-1"], text, tagged_changelog=lambda version: text,
                template=template.replace("{{TOC}}", "{{TOCS}}"))
        with self.assertRaises(ValueError):
            apt_repository.render_changelog(
                ["1.2.0-1"], text, tagged_changelog=lambda version: text,
                template=template.replace("{{EARLIER}}", ""))
        # The real template renders, so the check rejects only broken templates.
        self.assertIn(
            'id="v1.2.0"',
            apt_repository.render_changelog(
                ["1.2.0-1"], text, tagged_changelog=lambda version: text,
                template=template),
        )


if __name__ == "__main__":
    unittest.main()
