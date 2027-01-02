#!/usr/bin/env python3
"""Offline unit tests for scripts/docs_drift_audit.py and workflow policy."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import docs_drift_audit as audit  # noqa: E402


class FakeAuditClient(audit.GitHubAuditClient):
    """Deterministic offline test double with zero network access."""

    def __init__(
        self,
        *,
        archived: bool = False,
        baseline_state: str = "open",
        open_issues_pages: list[list[dict]] | None = None,
        releases_pages: list[list[dict]] | None = None,
        fail_on: str | None = None,
    ) -> None:
        super().__init__(repo="Muneer320/klicky", token="")
        self.archived = archived
        self.baseline_state = baseline_state
        self.open_issues_pages = open_issues_pages if open_issues_pages is not None else [[]]
        self.releases_pages = (
            releases_pages
            if releases_pages is not None
            else [[{"tag_name": "v0.9.0", "prerelease": False}]]
        )
        self.fail_on = fail_on
        self.created_issues: list[dict] = []
        self.closed_issues: list[int] = []
        self.calls: list[str] = []

    def _request_json(
        self,
        url: str,
        *,
        method: str = "GET",
        payload: dict | None = None,
    ) -> tuple[object, str | None]:
        self.calls.append(f"{method} {url}")
        if self.fail_on == "repo" and url.endswith("/repos/Muneer320/klicky"):
            raise audit.AuditError("Simulated repo metadata failure")
        if self.fail_on == "issues" and "/issues?" in url:
            raise audit.AuditError("Simulated issues pagination failure")
        if self.fail_on == "baseline" and url.endswith("/issues/219"):
            raise audit.AuditError("Simulated baseline issue lookup failure")
        if self.fail_on == "releases" and "/releases?" in url:
            raise audit.AuditError("Simulated releases failure")
        if self.fail_on == "create" and method == "POST":
            raise audit.AuditError("Simulated issue creation failure")

        if url.endswith("/repos/Muneer320/klicky"):
            return {"default_branch": "master", "archived": self.archived, "disabled": False}, None
        if url.endswith("/issues/219"):
            return {"number": 219, "state": self.baseline_state}, None
        if "/git/ref/tags/" in url:
            return {"object": {"type": "commit", "sha": "1111112222223333"}}, None
        if "/releases?" in url:
            query_tokens = url.rsplit("?", 1)[-1].split("&")
            page_idx = 0
            for token in query_tokens:
                if token.startswith("page="):
                    page_idx = max(0, int(token.split("=", 1)[1]) - 1)
            page_items = (
                self.releases_pages[page_idx]
                if page_idx < len(self.releases_pages)
                else []
            )
            next_link = (
                f'<https://api.github.com/repos/Muneer320/klicky/releases?per_page=100&page={page_idx + 2}>; rel="next"'
                if page_idx + 1 < len(self.releases_pages)
                else None
            )
            return page_items, next_link
        if "/issues?" in url and method == "GET":
            query_tokens = url.rsplit("?", 1)[-1].split("&")
            page_idx = 0
            for token in query_tokens:
                if token.startswith("page="):
                    page_idx = max(0, int(token.split("=", 1)[1]) - 1)
            page_items = (
                self.open_issues_pages[page_idx]
                if page_idx < len(self.open_issues_pages)
                else []
            )
            next_link = (
                f'<https://api.github.com/repos/Muneer320/klicky/issues?state=open&per_page=100&page={page_idx + 2}>; rel="next"'
                if page_idx + 1 < len(self.open_issues_pages)
                else None
            )
            return page_items, next_link
        if method == "POST" and url.endswith("/issues"):
            assert payload is not None
            created = {
                "number": 901,
                "title": payload["title"],
                "body": payload["body"],
                "labels": payload["labels"],
                "user": {"login": "github-actions[bot]"},
            }
            self.created_issues.append(created)
            self.open_issues_pages[0].append(created)
            return created, None
        if method == "PATCH" and "/issues/" in url:
            num = int(url.rsplit("/", 1)[-1])
            self.closed_issues.append(num)
            return {"number": num, "state": "closed"}, None
        raise AssertionError(f"Unexpected URL in FakeAuditClient: {method} {url}")


class DocsDriftAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        env_patcher = patch.dict(os.environ, {}, clear=True)
        env_patcher.start()
        self.addCleanup(env_patcher.stop)

    def test_surface_table_renders_each_surface_on_its_own_markdown_row(self) -> None:
        ctx = audit.AuditContext(
            repo="Muneer320/klicky",
            default_branch="master",
            reviewed_revision="abcdef1234567890",
            latest_stable_tag="v0.9.0",
            latest_stable_sha="1111112222223333",
            audit_date="2026-12-30",
            pre_baseline=True,
        )
        body = audit.build_audit_body(ctx, repo_root=Path(__file__).resolve().parent.parent)
        table_rows = [
            line
            for line in body.splitlines()
            if line.startswith("| `") and line.endswith(" |")
        ]
        self.assertEqual(len(table_rows), len(audit.REVIEWED_SURFACES))
        for rel_path, _ in audit.REVIEWED_SURFACES:
            self.assertTrue(any(row.startswith(f"| `{rel_path}` |") for row in table_rows))

    def test_unknown_release_tag_avoids_false_divergence_and_unperformed_claims(self) -> None:
        client = FakeAuditClient(releases_pages=[[]])
        code, msg = audit.run_audit(
            client,
            publish=True,
            pre_baseline_override=None,
            audit_date="2026-12-30",
            reviewed_revision="abcdef1234567890",
            expected_sha="abcdef1234567890",
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(client.created_issues), 1)
        body = str(client.created_issues[0]["body"])
        self.assertIn("Release tag or target commit is unknown", body)
        self.assertNotIn("Diverges from", body)
        self.assertNotIn("Differs from", body)
        self.assertNotIn("v0.9.0", body)
        self.assertIn("- [ ] **Shipped release claims (release tag unknown):**", body)

    def test_checkout_head_sha_is_used_and_mismatch_aborts_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_proc = unittest.mock.Mock(stdout="deadbeef1234567890abcdef\n")
            with patch("subprocess.run", return_value=fake_proc):
                sha = audit.resolve_checkout_head_sha(
                    Path(tmp),
                    expected_sha="deadbeef1234567890abcdef",
                )
                self.assertEqual(sha, "deadbeef1234567890abcdef")

                with self.assertRaises(audit.AuditError):
                    audit.resolve_checkout_head_sha(
                        Path(tmp),
                        expected_sha="999999999999999999999999",
                    )

        client = FakeAuditClient()
        with self.assertRaises(audit.AuditError):
            audit.run_audit(
                client,
                publish=True,
                pre_baseline_override=None,
                audit_date="2026-12-30",
                reviewed_revision="deadbeef1234",
                expected_sha="111111111111",
            )
        self.assertEqual(client.created_issues, [])

    def test_deduplicates_renamed_and_unlabeled_issue_across_pages(self) -> None:
        client = FakeAuditClient(
            open_issues_pages=[
                [
                    {
                        "number": 10,
                        "title": "Unrelated bug",
                        "body": "No marker",
                        "user": {"login": "contributor"},
                    }
                ],
                [
                    {
                        "number": 412,
                        "title": "Renamed: Monthly release alignment review",
                        "body": f"Header\n{audit.AUDIT_MARKER}\nChecklist",
                        "user": {"login": "github-actions[bot]"},
                    }
                ],
            ]
        )
        code, msg = audit.run_audit(
            client,
            publish=True,
            pre_baseline_override=None,
            audit_date="2026-12-30",
            reviewed_revision="abcdef1234567890",
        )
        self.assertEqual(code, 0)
        self.assertIn("#412", msg)
        self.assertEqual(client.created_issues, [])

    def test_ignores_untrusted_forged_marker_issue(self) -> None:
        client = FakeAuditClient(
            open_issues_pages=[
                [
                    {
                        "number": 77,
                        "title": "Forged marker issue",
                        "body": f"Spoofed\n{audit.AUDIT_MARKER}\n",
                        "user": {"login": "random-external-user"},
                    }
                ]
            ]
        )
        code, msg = audit.run_audit(
            client,
            publish=True,
            pre_baseline_override=None,
            audit_date="2026-12-30",
            reviewed_revision="abcdef1234567890",
        )
        self.assertEqual(code, 0)
        self.assertIn("Created audit issue #901", msg)
        self.assertEqual(len(client.created_issues), 1)

    def test_paginates_releases_past_prereleases_to_find_stable_tag(self) -> None:
        client = FakeAuditClient(
            releases_pages=[
                [{"tag_name": "v1.0.0-rc.1", "prerelease": True, "draft": False}],
                [{"tag_name": "v0.9.0", "prerelease": False, "draft": False}],
            ]
        )
        code, msg = audit.run_audit(
            client,
            publish=False,
            pre_baseline_override=None,
            audit_date="2026-12-30",
            reviewed_revision="abcdef1234567890",
        )
        self.assertEqual(code, 0)
        self.assertIn("`v0.9.0`", msg)
        self.assertNotIn("`unknown` (`unknown`)", msg)

    def test_derives_post_baseline_mode_when_issue_219_is_closed(self) -> None:
        client = FakeAuditClient(baseline_state="closed")
        code, msg = audit.run_audit(
            client,
            publish=True,
            pre_baseline_override=None,
            audit_date="2026-12-30",
            reviewed_revision="abcdef1234567890",
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(client.created_issues), 1)
        created = client.created_issues[0]
        self.assertFalse(str(created["title"]).startswith("[Pre-baseline]"))
        self.assertIn("Post-baseline audit", str(created["body"]))

    def test_skips_archived_repository(self) -> None:
        client = FakeAuditClient(archived=True)
        code, msg = audit.run_audit(
            client,
            publish=True,
            pre_baseline_override=None,
            audit_date="2026-12-30",
            reviewed_revision="abcdef1234567890",
        )
        self.assertEqual(code, 0)
        self.assertIn("archived", msg)
        self.assertEqual(client.created_issues, [])

    def test_api_failures_fail_closed_without_publishing(self) -> None:
        for stage in ("repo", "issues", "baseline", "releases", "create"):
            client = FakeAuditClient(fail_on=stage)
            with self.assertRaises(audit.AuditError):
                audit.run_audit(
                    client,
                    publish=True,
                    pre_baseline_override=None,
                    audit_date="2026-12-30",
                    reviewed_revision="abcdef1234567890",
                )
            self.assertEqual(client.created_issues, [])

    def test_checklist_uses_explicit_verification_tasks_for_shipped_unreleased_and_unverified(self) -> None:
        ctx = audit.AuditContext(
            repo="Muneer320/klicky",
            default_branch="master",
            reviewed_revision="abcdef1234567890",
            latest_stable_tag="v0.9.0",
            latest_stable_sha="1111112222223333",
            audit_date="2026-12-30",
            pre_baseline=True,
        )
        body = audit.build_audit_body(ctx, repo_root=Path(__file__).resolve().parent.parent)
        self.assertIn("- [ ] **Shipped in `v0.9.0` (`111111222222`):**", body)
        self.assertIn("- [ ] **Unreleased / source-only on `master` (`abcdef123456`):**", body)
        self.assertIn("- [ ] **Unverified platform claims:**", body)
        self.assertIn("Differs from `v0.9.0`", body)

    def test_publish_creates_single_bounded_issue_when_none_open(self) -> None:
        client = FakeAuditClient()
        code, msg = audit.run_audit(
            client,
            publish=True,
            pre_baseline_override=None,
            audit_date="2026-12-30",
            reviewed_revision="abcdef1234567890",
        )
        self.assertEqual(code, 0)
        self.assertIn("Created audit issue #901", msg)
        self.assertEqual(len(client.created_issues), 1)
        created = client.created_issues[0]
        self.assertTrue(str(created["title"]).startswith("[Pre-baseline]"))
        self.assertEqual(created["labels"], ["documentation", "planning"])
        self.assertIn(audit.AUDIT_MARKER, str(created["body"]))

    def test_concurrent_duplicate_issue_is_closed_immediately(self) -> None:
        class RaceClient(FakeAuditClient):
            def create_issue(self, title: str, body: str, labels: list[str]) -> dict:
                earlier = {
                    "number": 900,
                    "title": title,
                    "body": body,
                    "labels": labels,
                    "user": {"login": "github-actions[bot]"},
                }
                self.open_issues_pages[0].append(earlier)
                return super().create_issue(title, body, labels)

        client = RaceClient()
        code, msg = audit.run_audit(
            client,
            publish=True,
            pre_baseline_override=None,
            audit_date="2026-12-30",
            reviewed_revision="abcdef1234567890",
        )
        self.assertEqual(code, 0)
        self.assertEqual(client.closed_issues, [901])
        self.assertIn("#900", msg)


    def test_sample_mode_without_local_tags_uses_unknown_release_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            no_tags = unittest.mock.Mock(stdout="")
            with patch("subprocess.run", return_value=no_tags):
                tag, sha = audit._read_local_sample_tag(Path(tmp))
            self.assertEqual((tag, sha), ("unknown", "unknown"))
            ctx = audit.AuditContext(
                repo="Muneer320/klicky",
                default_branch="master",
                reviewed_revision="abcdef1234567890",
                latest_stable_tag=tag,
                latest_stable_sha=sha,
                audit_date="2026-12-30",
                pre_baseline=True,
                sample_mode=True,
            )
            body = audit.build_audit_body(ctx, repo_root=Path(tmp))
            self.assertIn("Release tag or target commit is unknown", body)
            self.assertIn("- [ ] **Shipped release claims (release tag unknown):**", body)
            self.assertNotIn("sample-only (no local release tag)", body)


    def test_sample_mode_with_local_tag_marks_tag_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tag_list = unittest.mock.Mock(stdout="v0.9.0\n")
            tag_sha = unittest.mock.Mock(stdout="1111112222223333\n")
            with patch("subprocess.run", side_effect=[tag_list, tag_sha]):
                tag, sha = audit._read_local_sample_tag(Path(tmp))
            self.assertEqual((tag, sha), ("v0.9.0", "1111112222223333"))
            ctx = audit.AuditContext(
                repo="Muneer320/klicky",
                default_branch="master",
                reviewed_revision="abcdef1234567890",
                latest_stable_tag=tag,
                latest_stable_sha=sha,
                audit_date="2026-12-30",
                pre_baseline=True,
                sample_mode=True,
            )
            body = audit.build_audit_body(ctx, repo_root=Path(tmp))
            self.assertIn("unverified against GitHub Releases", body)
            self.assertNotIn("- [ ] **Shipped in `v0.9.0`", body)

    def test_publish_refuses_feature_branch_checkout(self) -> None:
        client = FakeAuditClient()
        with tempfile.TemporaryDirectory() as tmp:
            branch_proc = unittest.mock.Mock(stdout="refs/heads/feat/docs-drift-audit-517\n")
            with patch("subprocess.run", return_value=branch_proc):
                with self.assertRaises(audit.AuditError):
                    audit.run_audit(
                        client,
                        publish=True,
                        pre_baseline_override=None,
                        audit_date="2026-12-30",
                        repo_root=Path(tmp),
                        reviewed_revision="abcdef1234567890",
                        expected_sha="abcdef1234567890",
                    )
        self.assertEqual(client.created_issues, [])

    def test_workflow_declares_manual_trigger_permissions_and_default_branch_guard(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        wf_text = (repo_root / ".github" / "workflows" / "docs-drift-audit.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("workflow_dispatch:", wf_text)
        self.assertIn("# schedule:", wf_text)
        self.assertIn("contents: read", wf_text)
        self.assertIn("issues: write", wf_text)
        self.assertIn("persist-credentials: false", wf_text)
        self.assertIn("github.event.repository.default_branch", wf_text)
        self.assertIn("ref: ${{ github.sha }}", wf_text)
        self.assertIn("--expected-sha", wf_text)


if __name__ == "__main__":
    unittest.main()
