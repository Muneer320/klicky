import importlib.util
import io
import subprocess
import tempfile
import urllib.error
import time
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).with_name("check-docs.py")
spec = importlib.util.spec_from_file_location("check_docs", MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Unable to load {MODULE_PATH}")
check_docs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_docs)


class _FakeResponse:
    def __init__(self, status, headers=None):
        self.status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    """Replays queued HTTP statuses or exceptions, recording methods."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.methods = []
        self.urls = []

    def open(self, request, timeout=None):
        self.methods.append(request.get_method())
        self.urls.append(request.full_url)
        outcome = self.outcomes.pop(0)
        headers = {}
        if isinstance(outcome, tuple):
            outcome, headers = outcome
        if isinstance(outcome, Exception):
            raise outcome
        if outcome >= 400:
            raise urllib.error.HTTPError(
                request.full_url, outcome, "error", headers, io.BytesIO(b"")
            )
        return _FakeResponse(outcome, headers)


class MarkdownLinkTests(unittest.TestCase):
    def setUp(self):
        self._root = check_docs.ROOT
        self._directory = tempfile.TemporaryDirectory()
        check_docs.ROOT = Path(self._directory.name)
        subprocess.run(["git", "init", "-q"], cwd=check_docs.ROOT, check=True)
        self._getaddrinfo = check_docs.socket.getaddrinfo
        check_docs.socket.getaddrinfo = lambda host, port, *a, **k: [
            (2, 1, 6, "", ("93.184.216.34", 0))
        ]

    def tearDown(self):
        check_docs.socket.getaddrinfo = self._getaddrinfo
        check_docs.ROOT = self._root
        self._directory.cleanup()

    def write(self, name, text=""):
        path = check_docs.ROOT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not text and name.endswith(".md"):
            text = "# Usage\n\n## Details\n"
        path.write_text(text, encoding="utf-8")
        subprocess.run(["git", "add", "--", name], cwd=check_docs.ROOT, check=True)
        return path

    def errors_for(self, markdown):
        self.write("README.md", markdown)
        errors = []
        check_docs.check_markdown_links(errors)
        return errors

    def test_local_query_with_and_without_fragment(self):
        self.write("guide.md")
        for suffix in ("?plain=1", "?plain=1#usage"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.errors_for(f"[Guide](guide.md{suffix})"), [])
                self.assertEqual(
                    self.errors_for(f"[Gone](missing.md{suffix})"),
                    ["broken link: README.md -> missing.md"],
                )

    def test_percent_encoded_space_resolves(self):
        self.write("guide with spaces.md")
        errors = self.errors_for("[Guide](guide%20with%20spaces.md#usage)")
        self.assertEqual(errors, [])

    def test_percent_encoded_utf8_name_resolves(self):
        self.write("über.md")
        errors = self.errors_for("[Guide](%C3%BCber.md)")
        self.assertEqual(errors, [])

    def test_literal_plus_is_not_a_space(self):
        self.write("notes+cache.md")
        self.assertEqual(self.errors_for("[Notes](notes+cache.md)"), [])
        errors = self.errors_for("[Notes](notes%20cache.md)")
        self.assertEqual(len(errors), 1)

    def test_encoded_hash_stays_in_the_filename(self):
        self.write("issue#42.md")
        self.assertEqual(self.errors_for("[Issue](issue%2342.md)"), [])
        self.assertEqual(self.errors_for("[Issue](issue%2342.md#details)"), [])

    def test_fragment_and_external_links_are_unchanged(self):
        errors = self.errors_for(
            "# Usage\n\n[Section](#usage)\n[Site](https://example.com/missing.md)"
        )
        self.assertEqual(errors, [])

    def test_protocol_relative_url_never_reaches_the_filesystem(self):
        # On Windows, resolving //host/path can access a network share.
        with patch.object(Path, "resolve") as resolve:
            self.assertEqual(self.errors_for("[Image](//example.org/image.png)"), [])
            resolve.assert_not_called()

    def test_external_urls_are_skipped_without_changing_local_paths(self):
        self.write("Guide.md")
        errors = self.errors_for(
            "[Site](HTTPS://example.org) [Page](Http://example.org/page)\n"
            "[Email](MailTo:user@example.org)\n"
            "[Guide](Guide.md) [Missing](Missing.md)"
        )
        self.assertEqual(errors, ["broken link: README.md -> Missing.md"])

    def test_angle_enclosed_path_with_spaces_resolves(self):
        self.write("guide with spaces.md")
        self.assertEqual(self.errors_for("[Guide](<guide with spaces.md>)"), [])
        self.assertEqual(self.errors_for("[Guide](<guide with spaces.md#usage>)"), [])

    def test_angle_enclosed_path_with_title_resolves(self):
        self.write("guide with spaces.md")
        errors = self.errors_for('[Guide](<guide with spaces.md#usage> "Usage")')
        self.assertEqual(errors, [])

    def test_angle_enclosed_path_with_parentheses_resolves(self):
        self.write("guide (v1).md")
        self.assertEqual(self.errors_for("[Guide](<guide (v1).md>)"), [])
        self.assertEqual(self.errors_for('[Guide](<guide (v1).md#usage> "Usage")'), [])

    def test_missing_angle_enclosed_path_is_reported_in_full(self):
        errors = self.errors_for("[Gone](<missing guide.md#usage>)")
        self.assertEqual(errors, ["broken link: README.md -> missing guide.md"])

    def test_missing_file_is_still_reported(self):
        errors = self.errors_for("[Gone](gone.md)")
        self.assertEqual(len(errors), 1)
        self.assertIn("gone.md", errors[0])

    def documentation_errors(self):
        errors = []
        check_docs.check_em_dashes(errors)
        check_docs.check_markdown_structure(errors)
        check_docs.check_markdown_links(errors)
        check_docs.check_svg(errors)
        return errors

    def test_repository_root_venv_is_excluded_from_documentation_checks(self):
        self.write(
            ".venv/Lib/site-packages/vendor/README.md",
            "Dependency \N{EM DASH} [missing](absent.md)",
        )
        self.write(".venv/Lib/site-packages/vendor/broken.svg", "<svg")
        self.assertEqual(self.documentation_errors(), [])

    def test_only_the_root_venv_is_excluded(self):
        for directory in ("src/env", "src/.venv"):
            self.write(
                f"{directory}/README.md",
                "Project \N{EM DASH} [missing](absent.md)",
            )
            self.write(f"{directory}/broken.svg", "<svg")

        errors = self.documentation_errors()
        for directory in ("src/env", "src/.venv"):
            readme_path = str(Path(directory) / "README.md")
            svg_path = str(Path(directory) / "broken.svg")
            self.assertIn(f"em dash: {readme_path}", errors)
            self.assertIn(f"broken link: {readme_path} -> absent.md", errors)
            self.assertTrue(
                any(error.startswith(f"invalid SVG: {svg_path}:") for error in errors)
            )

    def test_balanced_parenthesis_filename_resolves(self):
        self.write("guide(v2).md")
        self.assertEqual(self.errors_for("[Guide](guide(v2).md)"), [])
        self.assertEqual(self.errors_for("[Guide](guide(v2).md#usage)"), [])
        self.assertEqual(self.errors_for('[Guide](guide(v2).md#usage "Usage")'), [])

    def test_nested_and_escaped_parentheses_resolve(self):
        self.write("file(a(b(c))).md")
        self.write("guide(v2).md")
        self.assertEqual(self.errors_for("[Guide](file(a(b(c))).md)"), [])
        self.assertEqual(self.errors_for(r"[Guide](guide\(v2\).md)"), [])

    def test_missing_balanced_parenthesis_file_is_reported_in_full(self):
        errors = self.errors_for("[Gone](missing(v2).md)")
        self.assertEqual(errors, ["broken link: README.md -> missing(v2).md"])

    def test_missing_empty_and_nested_empty_pairs_are_reported(self):
        for name in ("gone().md", "gone(a()).md"):
            self.assertEqual(
                self.errors_for(f"[Gone]({name})"),
                [f"broken link: README.md -> {name}"],
            )
        self.write("gone().md")
        self.assertEqual(self.errors_for("[Gone](gone().md)"), [])

    def test_whitespace_around_destination_and_title_is_allowed(self):
        for markdown in (
            "[Gone]( gone.md )",
            "[Gone](gone.md )",
            "[Gone](<gone.md> )",
            '[Gone](gone.md "Title" )',
            '[Gone](gone.md "A \\"quoted\\" title")',
        ):
            self.assertEqual(
                self.errors_for(markdown),
                ["broken link: README.md -> gone.md"],
                markdown,
            )

    def test_unfinished_links_finish_quickly(self):
        started = time.monotonic()
        for tail in ("a" * 5000, "(" * 5000, "a(" * 3000, '"' + "a" * 5000):
            self.assertEqual(self.errors_for("[x](" + tail), [])
        self.assertLess(time.monotonic() - started, 2)

    def test_repeated_unfinished_angle_destinations_finish_quickly(self):
        started = time.monotonic()
        self.assertEqual(self.errors_for("[x](<" * 20000), [])
        self.assertLess(time.monotonic() - started, 2)
        self.write("guide.md")
        self.assertEqual(
            self.errors_for("[x](<\n" * 100 + "[Gone](<gone.md>)"),
            ["broken link: README.md -> gone.md"],
        )

    def test_link_text_inside_a_title_is_not_another_link(self):
        self.write("guide.md")
        self.assertEqual(
            self.errors_for('[Guide](guide.md "Example: [text](missing.md)")'), []
        )
        self.assertEqual(
            self.errors_for(
                '[Guide](guide.md "Example: [text](missing.md)") [Gone](gone.md)'
            ),
            ["broken link: README.md -> gone.md"],
        )

    def test_a_blank_line_ends_an_unfinished_link(self):
        self.write("guide.md")
        for markdown in (
            '[Guide](guide.md "unfinished\n\n[Gone](gone.md)\n\n")',
            '[Guide](guide.md\n \n"[Gone](gone.md)")',
            '[Guide](guide.md "unfinished\\\n\n[Gone](gone.md)\n")',
        ):
            self.assertEqual(
                self.errors_for(markdown),
                ["broken link: README.md -> gone.md"],
                markdown,
            )
        self.assertEqual(self.errors_for('[Guide](guide.md "two\nlines")'), [])

    def test_link_around_a_linked_image_label_is_checked(self):
        self.write("badge.svg")
        markdown = "[![badge](badge.svg)](guide.md)"
        self.assertEqual(
            self.errors_for(markdown), ["broken link: README.md -> guide.md"]
        )
        self.write("guide.md")
        self.assertEqual(self.errors_for(markdown), [])

    def test_nested_and_escaped_brackets_in_a_label_are_checked(self):
        for label in (
            "a [nested] label",
            "an escaped \\] label",
            "a trailing backslash \\\\",
        ):
            self.assertEqual(
                self.errors_for(f"[{label}](gone.md)"),
                ["broken link: README.md -> gone.md"],
                label,
            )

    def test_escaped_closing_bracket_label_end_is_not_a_link(self):
        self.assertEqual(self.errors_for("[not a label\\](gone.md)"), [])

    def test_stray_label_end_cannot_hide_a_link_in_its_title(self):
        self.write("guide.md")
        for before in ("see ", "[done] see ", "an open [ bracket\n\nsee "):
            self.assertEqual(
                self.errors_for(before + '](guide.md "[Gone](gone.md)")'),
                ["broken link: README.md -> gone.md"],
                before,
            )

    def test_reference_style_links_are_checked(self):
        self.write("guide.md")
        self.assertEqual(
            self.errors_for(
                "[Guide][g] and [guide][]\n\n[g]: guide.md#usage\n[guide]: guide.md\n"
            ),
            [],
        )
        errors = self.errors_for("[Guide][g]\n\n[g]: missing.md\n")
        self.assertEqual(errors, ["broken link: README.md -> missing.md"])

    def test_undefined_and_duplicate_link_references_are_reported(self):
        errors = self.errors_for("[Guide][nope]\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("undefined link reference: README.md:1 [nope]", errors[0])
        self.write("guide.md")
        errors = self.errors_for("[Guide][g]\n\n[g]: guide.md\n[G]: guide.md\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("duplicate link reference", errors[0])

    def test_html_links_and_images_are_checked(self):
        self.write("guide.md")
        self.write("assets/logo.png")
        self.assertEqual(
            self.errors_for(
                '<a href="guide.md#usage">Guide</a> '
                '<img src="assets/logo.png" srcset="assets/logo.png 1x">'
            ),
            [],
        )
        errors = self.errors_for('<a href="missing.md">Gone</a> <img src="gone.png">')
        self.assertEqual(
            errors,
            [
                "broken link: README.md -> missing.md",
                "broken link: README.md -> gone.png",
            ],
        )

    def test_anchors_must_match_headings_or_explicit_ids(self):
        self.write(
            "guide.md",
            "# Guide\n\n## Install & run!\n\n## Install & run!\n\n"
            '<a id="custom"></a>\n',
        )
        self.assertEqual(
            self.errors_for(
                "[a](guide.md#install--run) [b](guide.md#install--run-1) "
                "[c](guide.md#custom)"
            ),
            [],
        )
        errors = self.errors_for("[a](guide.md#nope) [b](#also-nope)")
        self.assertEqual(
            errors,
            [
                "broken anchor: README.md -> guide.md#nope",
                "broken anchor: README.md -> #also-nope",
            ],
        )

    def test_reference_and_html_links_in_code_are_ignored(self):
        self.assertEqual(
            self.errors_for(
                '`[Guide][g]` `<a href="missing.md">x</a>`\n\n'
                "```md\n[Guide][g]\n[g]: missing.md\n```\n"
            ),
            [],
        )

    def test_unclosed_fenced_code_block_is_reported(self):
        self.write("README.md", "# Title\n\n```python\nprint(1)\n")
        errors = []
        check_docs.check_markdown_structure(errors)
        self.assertEqual(errors, ["unclosed fenced code block: README.md:3"])

    def test_external_links_are_collected_without_fetching(self):
        self.write(
            "README.md",
            "[Site](https://example.com/docs) <https://example.org> "
            '<a href="https://example.net">net</a>',
        )
        errors = []
        external = {}
        check_docs.check_markdown_links(errors, external)
        self.assertEqual(errors, [])
        self.assertEqual(
            sorted(external),
            [
                "https://example.com/docs",
                "https://example.net",
                "https://example.org",
            ],
        )

    def test_external_url_head_success_and_get_fallback(self):
        opener = FakeOpener([200])
        self.assertIsNone(
            check_docs.check_external_url("https://example.com", opener=opener)
        )
        self.assertEqual(opener.methods, ["HEAD"])
        opener = FakeOpener([405, 200])
        self.assertIsNone(
            check_docs.check_external_url("https://example.com", opener=opener)
        )
        self.assertEqual(opener.methods, ["HEAD", "GET"])

    def test_external_url_permanent_failure_is_not_retried(self):
        opener = FakeOpener([404])
        sleeps = []
        failure = check_docs.check_external_url(
            "https://example.com/gone", opener=opener, sleep=sleeps.append
        )
        self.assertEqual(failure, "HTTP 404")
        self.assertEqual(opener.methods, ["HEAD"])
        self.assertEqual(sleeps, [])

    def test_external_url_transient_failures_are_retried(self):
        opener = FakeOpener([500, 200])
        sleeps = []
        self.assertIsNone(
            check_docs.check_external_url(
                "https://example.com", opener=opener, sleep=sleeps.append
            )
        )
        self.assertEqual(sleeps, [1])
        opener = FakeOpener(
            [urllib.error.URLError("down"), urllib.error.URLError("down"), 200]
        )
        sleeps = []
        self.assertIsNone(
            check_docs.check_external_url(
                "https://example.com", opener=opener, sleep=sleeps.append
            )
        )
        self.assertEqual(sleeps, [1, 2])

    def test_external_url_allowlist_skips_the_request(self):
        url = "https://example.com/blocked"
        with patch.dict(
            check_docs.EXTERNAL_LINK_ALLOWLIST,
            {url: "Blocks automated requests; verified manually."},
        ):
            opener = FakeOpener([])
            self.assertIsNone(check_docs.check_external_url(url, opener=opener))
            self.assertEqual(opener.methods, [])

    def test_empty_alt_reference_and_escaped_brackets(self):
        self.write("assets/logo.png")
        self.assertEqual(
            self.errors_for(
                "![][logo] \\[not a link][missing]\n\n[logo]: assets/logo.png\n"
            ),
            [],
        )

    def test_multiline_html_and_mixed_srcset_are_checked(self):
        self.write("guide.md")
        self.write("assets/logo.png")
        self.assertEqual(
            self.errors_for(
                '<a\n  href="guide.md#usage">Guide</a> '
                '<img srcset="data:image/png;base64,iVBORw0KGgo= 1x, assets/logo.png 2x">'
            ),
            [],
        )
        errors = self.errors_for('<a\n href="missing.md">Gone</a>')
        self.assertEqual(errors, ["broken link: README.md -> missing.md"])

    def test_heading_slug_collision_and_unquoted_id(self):
        self.write(
            "guide.md",
            "# Guide\n\n## Install\n\n## Install 1\n\n## Install\n\n"
            "<a id=custom></a>\n",
        )
        self.assertEqual(
            self.errors_for(
                "[a](guide.md#install) [b](guide.md#install-1) "
                "[c](guide.md#install-2) [d](guide.md#custom)"
            ),
            [],
        )

    def test_external_url_rejects_malformed_and_private_addresses(self):
        opener = FakeOpener([])
        self.assertIn(
            "invalid URL",
            check_docs.check_external_url("https://[::1", opener=opener),
        )
        self.assertEqual(
            check_docs.check_external_url(
                "http://169.254.169.254/latest/meta-data/", opener=opener
            ),
            "blocked non-public address",
        )
        self.assertEqual(opener.methods, [])

    def test_inline_examples_in_code_and_comments_are_ignored(self):
        self.assertEqual(
            self.errors_for(
                "`[example](#placeholder)` and `[x](missing.md)`\n\n"
                "```md\n[y](missing.md)\n```\n\n"
                "<!-- [z](missing.md) -->\n"
            ),
            [],
        )

    def test_data_attributes_are_not_link_attributes(self):
        self.write("assets/logo.png")
        self.assertEqual(
            self.errors_for('<img data-src="missing.png" src="assets/logo.png">'),
            [],
        )

    def test_fence_inside_html_comment_is_ignored(self):
        self.write("README.md", "<!--\n```text\n-->\n# Actual\n\n[x](#actual)\n")
        self.assertEqual(self.documentation_errors(), [])

    def test_link_after_multiline_comment_close_is_checked(self):
        self.write("guide.md")
        markdown = "<!-- start\nstill comment\n--> [Guide](guide.md)\n"
        self.assertEqual(self.errors_for(markdown), [])
        broken = "<!-- start\nstill comment\n--> [Guide](missing.md)\n"
        errors = self.errors_for(broken)
        self.assertEqual(len(errors), 1)
        self.assertIn("missing.md", errors[0])

    def test_html_img_src_and_srcset_are_both_checked(self):
        self.write("ok.png", "png")
        errors = self.errors_for('<img src="ok.png" srcset="missing.png 1x">\n')
        self.assertEqual(len(errors), 1)
        self.assertIn("missing.png", errors[0])
        errors = self.errors_for('<img src="missing.png" srcset="ok.png 1x">\n')
        self.assertEqual(len(errors), 1)
        self.assertIn("missing.png", errors[0])

    def test_html_quoted_attribute_text_is_not_a_link(self):
        self.write("guide.md")
        markdown = '<a title="href=\'missing.md\'" href="guide.md">Guide</a>\n'
        self.assertEqual(self.errors_for(markdown), [])

    def test_html_duplicate_attribute_first_wins(self):
        self.write("guide.md")
        self.assertEqual(
            self.errors_for('<a href="guide.md" href="missing.md">G</a>\n'),
            [],
        )
        errors = self.errors_for('<a href="missing.md" href="guide.md">G</a>\n')
        self.assertEqual(len(errors), 1)

    def test_renamed_target_must_be_tracked(self):
        path = self.write("guide.md")
        path.rename(check_docs.ROOT / "renamed.md")
        errors = self.errors_for("[Guide](renamed.md)\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("renamed.md", errors[0])

    def test_deleted_tracked_target_is_broken(self):
        path = self.write("guide.md")
        path.unlink()
        errors = self.errors_for("[Guide](guide.md)\n")
        self.assertEqual(len(errors), 1)

    def test_local_path_case_must_match_tracked_path(self):
        self.write("Guide.md")
        errors = self.errors_for("[Guide](guide.md)\n")
        self.assertEqual(len(errors), 1)

    def test_local_path_escaping_repository_is_broken(self):
        outside = check_docs.ROOT.parent / (check_docs.ROOT.name + "-outside.md")
        outside.write_text("# Outside\n", encoding="utf-8")
        try:
            errors = self.errors_for(f"[Outside](../{outside.name})\n")
        finally:
            outside.unlink(missing_ok=True)
        self.assertEqual(len(errors), 1)

    def test_tracked_directory_link_is_valid(self):
        self.write("docs/guide.md")
        self.assertEqual(self.errors_for("[Docs](docs/)\n"), [])

    @staticmethod
    def _resolver(mapping):
        def resolve(host, port, *args, **kwargs):
            return [(2, 1, 6, "", (ip, 0)) for ip in mapping[host]]

        return resolve

    def test_external_dns_private_address_is_blocked(self):
        opener = FakeOpener([200])
        result = check_docs.check_external_url(
            "https://example.com/",
            opener=opener,
            sleep=lambda delay: None,
            resolver=self._resolver({"example.com": ["10.0.0.1"]}),
        )
        self.assertIsNotNone(result)
        self.assertEqual(opener.urls, [])

    def test_external_dns_mixed_addresses_are_blocked(self):
        opener = FakeOpener([200])
        result = check_docs.check_external_url(
            "https://example.com/",
            opener=opener,
            sleep=lambda delay: None,
            resolver=self._resolver({"example.com": ["93.184.216.34", "192.168.1.1"]}),
        )
        self.assertIsNotNone(result)
        self.assertEqual(opener.urls, [])

    def test_external_redirect_to_private_ip_is_blocked(self):
        opener = FakeOpener(
            [(302, {"Location": "http://169.254.169.254/latest/meta-data/"})]
        )
        result = check_docs.check_external_url(
            "https://example.com/",
            opener=opener,
            sleep=lambda delay: None,
            resolver=self._resolver({"example.com": ["93.184.216.34"]}),
        )
        self.assertIsNotNone(result)
        self.assertEqual(opener.urls, ["https://example.com/"])

    def test_external_redirect_to_private_dns_is_blocked(self):
        opener = FakeOpener([(302, {"Location": "https://internal.example/"})])
        result = check_docs.check_external_url(
            "https://example.com/",
            opener=opener,
            sleep=lambda delay: None,
            resolver=self._resolver(
                {
                    "example.com": ["93.184.216.34"],
                    "internal.example": ["172.16.0.5"],
                }
            ),
        )
        self.assertIsNotNone(result)
        self.assertEqual(opener.urls, ["https://example.com/"])

    def test_external_redirect_to_public_url_is_followed(self):
        opener = FakeOpener([(302, {"Location": "https://example.com/final"}), 200])
        result = check_docs.check_external_url(
            "https://example.com/",
            opener=opener,
            sleep=lambda delay: None,
            resolver=self._resolver({"example.com": ["93.184.216.34"]}),
        )
        self.assertIsNone(result)
        self.assertEqual(
            opener.urls,
            ["https://example.com/", "https://example.com/final"],
        )

    def test_external_redirect_loop_is_reported(self):
        opener = FakeOpener([(302, {"Location": "https://example.com/loop"})] * 10)
        result = check_docs.check_external_url(
            "https://example.com/",
            opener=opener,
            sleep=lambda delay: None,
            resolver=self._resolver({"example.com": ["93.184.216.34"]}),
        )
        self.assertIsNotNone(result)
        self.assertIn("too many redirects", result)
        self.assertLessEqual(len(opener.urls), 6)


if __name__ == "__main__":
    unittest.main()
