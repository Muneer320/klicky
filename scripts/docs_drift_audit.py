#!/usr/bin/env python3
"""Generate or publish a bounded documentation drift and release-alignment checklist."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

API_ROOT = "https://api.github.com"
DEFAULT_REPO = "Muneer320/klicky"
AUDIT_MARKER = "<!-- docs-drift-audit -->"
AUDIT_LABELS = ["documentation", "planning"]
MAX_PAGES = 10
BASELINE_ISSUE_NUMBER = 219
TRUSTED_AUDIT_AUTHORS = {
    "github-actions[bot]",
    "Muneer320",
}

REVIEWED_SURFACES: tuple[tuple[str, str], ...] = (
    ("README.md", "Project overview, install paths, quickstart, and support matrix"),
    ("docs/CONFIGURATION.md", "Config schema, defaults, and environment overrides"),
    ("docs/INSTALLATION.md", "Platform installation prerequisites and package commands"),
    ("docs/WINDOWS.md", "Windows installation, installer paths, and service guidance"),
    ("docs/TROUBLESHOOTING.md", "Common diagnostics, permissions, and recovery commands"),
    ("docs/WEBSITE.md", "Website field guide claims and asset/export instructions"),
    ("CHANGELOG.md", "Released tags vs Unreleased notes"),
)


class AuditError(RuntimeError):
    """Raised when the audit cannot safely read repository or issue state."""


@dataclass(frozen=True)
class AuditContext:
    repo: str
    default_branch: str
    reviewed_revision: str
    latest_stable_tag: str
    latest_stable_sha: str
    audit_date: str
    pre_baseline: bool
    sample_mode: bool = False


def _parse_next_link(link_header: str | None) -> str | None:
    if not link_header:
        return None
    for part in link_header.split(","):
        pieces = [piece.strip() for piece in part.split(";")]
        if len(pieces) >= 2 and 'rel="next"' in pieces[1:]:
            url = pieces[0]
            if url.startswith("<") and url.endswith(">"):
                return url[1:-1]
    return None


def _is_trusted_audit_author(issue: dict) -> bool:
    user = issue.get("user")
    if not isinstance(user, dict):
        return False
    login = str(user.get("login") or "").strip()
    return login in TRUSTED_AUDIT_AUTHORS


def find_existing_audit_issue(issues: list[dict]) -> dict | None:
    """Return the lowest-numbered open issue authored by a trusted identity with AUDIT_MARKER."""
    matches: list[dict] = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        if "pull_request" in issue:
            continue
        if not _is_trusted_audit_author(issue):
            continue
        body = str(issue.get("body") or "")
        if AUDIT_MARKER in body:
            matches.append(issue)
    if not matches:
        return None
    return min(matches, key=lambda item: int(item.get("number", 0)))


class GitHubAuditClient:
    """Minimal standard-library GitHub REST client with bounded pagination."""

    def __init__(self, repo: str, token: str, timeout: int = 20) -> None:
        self.repo = repo
        self.token = token
        self.timeout = timeout

    def _request_json(
        self,
        url: str,
        *,
        method: str = "GET",
        payload: dict | None = None,
    ) -> tuple[object, str | None]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "klicky-docs-drift-audit",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        body_bytes = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body_bytes = json.dumps(payload).encode("utf-8")

        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                link_header = resp.headers.get("Link")
        except urllib.error.HTTPError as exc:
            raise AuditError(
                f"GitHub API HTTP {exc.code} on {method} {url}"
            ) from exc
        except urllib.error.URLError as exc:
            raise AuditError(
                f"GitHub API network error on {method} {url}: {exc.reason}"
            ) from exc

        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError as exc:
            raise AuditError(f"Invalid JSON from GitHub API on {url}") from exc
        return data, link_header

    def fetch_repo_metadata(self) -> dict:
        url = f"{API_ROOT}/repos/{self.repo}"
        data, _ = self._request_json(url)
        if not isinstance(data, dict):
            raise AuditError("Unexpected repository metadata payload")
        return data

    def fetch_issue_state(self, issue_number: int) -> str:
        url = f"{API_ROOT}/repos/{self.repo}/issues/{issue_number}"
        data, _ = self._request_json(url)
        if not isinstance(data, dict):
            raise AuditError(f"Unexpected issue payload for #{issue_number}")
        state = str(data.get("state") or "").strip().lower()
        if state not in {"open", "closed"}:
            raise AuditError(f"Unrecognized state for #{issue_number}: {state!r}")
        return state

    def fetch_tag_commit_sha(self, tag: str) -> str:
        if not tag or tag == "unknown":
            return "unknown"
        encoded = urllib.parse.quote(tag, safe="")
        url = f"{API_ROOT}/repos/{self.repo}/git/ref/tags/{encoded}"
        data, _ = self._request_json(url)
        if not isinstance(data, dict):
            return "unknown"
        obj = data.get("object")
        if not isinstance(obj, dict):
            return "unknown"
        obj_type = str(obj.get("type") or "")
        obj_sha = str(obj.get("sha") or "")
        if obj_type == "commit" and obj_sha:
            return obj_sha
        if obj_type == "tag" and obj_sha:
            tag_url = f"{API_ROOT}/repos/{self.repo}/git/tags/{obj_sha}"
            tag_data, _ = self._request_json(tag_url)
            if isinstance(tag_data, dict):
                target = tag_data.get("object")
                if isinstance(target, dict) and target.get("sha"):
                    return str(target["sha"])
        return obj_sha or "unknown"

    def fetch_latest_stable_release(self) -> tuple[str, str]:
        next_url: str | None = f"{API_ROOT}/repos/{self.repo}/releases?per_page=100&page=1"
        pages = 0
        while next_url and pages < MAX_PAGES:
            data, link_header = self._request_json(next_url)
            if not isinstance(data, list):
                raise AuditError("Unexpected releases payload")
            for release in data:
                if not isinstance(release, dict):
                    continue
                if release.get("draft") or release.get("prerelease"):
                    continue
                tag = str(release.get("tag_name") or "").strip()
                if tag:
                    return tag, self.fetch_tag_commit_sha(tag)
            next_url = _parse_next_link(link_header)
            pages += 1
        return "unknown", "unknown"

    def fetch_open_issues(self) -> list[dict]:
        query = urllib.parse.urlencode({"state": "open", "per_page": "100", "page": "1"})
        next_url: str | None = f"{API_ROOT}/repos/{self.repo}/issues?{query}"
        collected: list[dict] = []
        pages = 0
        while next_url and pages < MAX_PAGES:
            data, link_header = self._request_json(next_url)
            if not isinstance(data, list):
                raise AuditError("Unexpected issues list payload")
            collected.extend(item for item in data if isinstance(item, dict))
            next_url = _parse_next_link(link_header)
            pages += 1
        if next_url is not None:
            raise AuditError("Open issues pagination exceeded safety limit")
        return collected

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict:
        url = f"{API_ROOT}/repos/{self.repo}/issues"
        data, _ = self._request_json(
            url,
            method="POST",
            payload={"title": title, "body": body, "labels": labels},
        )
        if not isinstance(data, dict) or "number" not in data:
            raise AuditError("Issue creation did not return a valid issue payload")
        return data

    def close_issue(self, issue_number: int) -> None:
        url = f"{API_ROOT}/repos/{self.repo}/issues/{issue_number}"
        self._request_json(url, method="PATCH", payload={"state": "closed"})


def resolve_checkout_head_sha(
    repo_root: Path | None,
    *,
    expected_sha: str | None = None,
    env_sha: str | None = None,
) -> str:
    sha = ""
    if repo_root is not None:
        try:
            proc = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=True,
            )
            sha = proc.stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            sha = ""
    if not sha or sha == "unknown":
        sha = (env_sha if env_sha is not None else os.environ.get("GITHUB_SHA", "")).strip()
    if not sha or sha == "unknown":
        raise AuditError("Unable to resolve checked-out HEAD commit SHA.")
    if expected_sha:
        exp = expected_sha.strip()
        if exp and not (sha.startswith(exp) or exp.startswith(sha)):
            raise AuditError(
                f"Checkout HEAD SHA {sha} does not match expected SHA {exp}."
            )
    return sha


def verify_publish_branch(
    repo_root: Path | None,
    default_branch: str,
    *,
    env_ref: str | None = None,
) -> None:
    """Fail closed if --publish runs from a non-default branch."""
    expected_ref = f"refs/heads/{default_branch}"
    raw_ref = (env_ref if env_ref is not None else os.environ.get("GITHUB_REF", "")).strip()
    if raw_ref:
        if raw_ref != expected_ref:
            raise AuditError(
                f"Refusing to publish from non-default ref {raw_ref!r}; expected {expected_ref!r}."
            )
        return
    if repo_root is not None:
        try:
            proc = subprocess.run(
                ["git", "symbolic-ref", "--quiet", "HEAD"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=True,
            )
            head_ref = proc.stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            head_ref = ""
        if head_ref and head_ref != expected_ref:
            raise AuditError(
                f"Refusing to publish from feature branch {head_ref!r}; expected {expected_ref!r}."
            )


def _read_local_sample_tag(repo_root: Path) -> tuple[str, str]:
    try:
        proc = subprocess.run(
            ["git", "tag", "--sort=-creatordate"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        )
        for line in proc.stdout.splitlines():
            tag = line.strip()
            if re.match(r"^v\d+\.\d+\.\d+$", tag):
                sha_proc = subprocess.run(
                    ["git", "rev-list", "-n", "1", tag],
                    cwd=repo_root,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return tag, sha_proc.stdout.strip() or "unknown"
    except (OSError, subprocess.CalledProcessError):
        pass
    return "unknown", "unknown"


def build_audit_title(ctx: AuditContext) -> str:
    prefix = "[Pre-baseline] " if ctx.pre_baseline else ""
    return f"{prefix}Documentation drift and release-alignment audit ({ctx.audit_date})"


def build_audit_body(ctx: AuditContext, repo_root: Path | None = None) -> str:
    short_rev = ctx.reviewed_revision[:12] if ctx.reviewed_revision != "unknown" else "unknown"
    short_tag_sha = ctx.latest_stable_sha[:12] if ctx.latest_stable_sha != "unknown" else "unknown"

    if ctx.latest_stable_tag == "unknown" or short_tag_sha == "unknown":
        snapshot_note = (
            f"Release tag or target commit is unknown (`{ctx.latest_stable_tag}` / `{short_tag_sha}`); "
            "compare manually before classifying shipped claims."
        )
    elif short_rev != "unknown" and short_rev == short_tag_sha:
        snapshot_note = f"Matches `{ctx.latest_stable_tag}` (`{short_tag_sha}`)"
    else:
        snapshot_note = f"Differs from `{ctx.latest_stable_tag}` (`{short_tag_sha}`); verify post-release changes."

    if ctx.pre_baseline:
        baseline_banner = (
            "> **Pre-baseline audit:** Baseline reconciliation (#219) is still open. "
            "Treat findings below as provisional triage only and keep automated monthly "
            "scheduling disabled until #219 closes."
        )
    else:
        baseline_banner = (
            "> **Post-baseline audit:** Baseline reconciliation (#219) is closed. "
            "Verify all documentation claims against the latest stable release tag and "
            "current default-branch state."
        )

    surface_rows: list[str] = []
    for rel_path, description in REVIEWED_SURFACES:
        present = (repo_root / rel_path).is_file() if repo_root is not None else True
        status = "Present" if present else "Missing"
        surface_rows.append(f"| `{rel_path}` | {description} | {status} |")
    surface_table = "\n".join(surface_rows)

    if ctx.latest_stable_tag == "unknown":
        shipped_line = (
            "- [ ] **Shipped release claims (release tag unknown):** "
            "Identify the latest published release tag and verify documented CLI playback, sound packs, and config keys against it."
        )
    elif ctx.sample_mode:
        shipped_line = (
            f"- [ ] **Sample local tag `{ctx.latest_stable_tag}` (`{short_tag_sha}`, unverified against GitHub Releases):** "
            f"Confirm `{ctx.latest_stable_tag}` is the latest published release and verify documented CLI playback, sound packs, and config keys against it."
        )
    else:
        shipped_line = (
            f"- [ ] **Shipped in `{ctx.latest_stable_tag}` (`{short_tag_sha}`):** "
            f"Verify documented CLI playback, sound packs, and config keys against tag `{ctx.latest_stable_tag}`."
        )

    unreleased_line = (
        f"- [ ] **Unreleased / source-only on `{ctx.default_branch}` (`{short_rev}`):** "
        "Confirm behavior added after the latest stable release is labeled unreleased/source-only until tagged."
    )
    unverified_line = (
        "- [ ] **Unverified platform claims:** "
        "Confirm any OS or desktop-environment behavior not backed by CI or recorded test evidence is marked unverified."
    )

    sample_note = (
        "- **Mode:** `sample-only` (offline preview generated from local checkout; no GitHub API calls made)\n"
        if ctx.sample_mode
        else ""
    )

    return (
        f"{AUDIT_MARKER}\n\n"
        f"{baseline_banner}\n\n"
        "## Audit metadata\n\n"
        f"- **Repository:** `{ctx.repo}`\n"
        f"- **Audit date (UTC):** `{ctx.audit_date}`\n"
        f"- **Reviewed checkout revision:** `{ctx.default_branch}` (`{short_rev}`)\n"
        f"- **Latest stable release tag:** `{ctx.latest_stable_tag}` (`{short_tag_sha}`{' ? local sample tag, unverified against GitHub Releases' if ctx.sample_mode and ctx.latest_stable_tag != 'unknown' else ''})\n"
        f"- **Snapshot alignment:** {snapshot_note}\n"
        f"- **Baseline status:** `{'pre-baseline (#219 open)' if ctx.pre_baseline else 'post-baseline'}`\n"
        f"{sample_note}\n"
        "## Reviewed documentation surfaces\n\n"
        "| Surface | Scope | Status |\n"
        "|---|---|---|\n"
        f"{surface_table}\n\n"
        "- [ ] Wiki navigation and external field guide links checked against current docs and release notes.\n\n"
        "## Release-alignment classification\n\n"
        f"{shipped_line}\n"
        f"{unreleased_line}\n"
        f"{unverified_line}\n\n"
        "## Drift findings and bounded follow-up issues\n\n"
        "- [ ] Verify whether `CHANGELOG.md` Unreleased entries match commits since the latest stable release (link bounded follow-up issue if drift is confirmed).\n"
        "- [ ] Record any confirmed drift items below and link bounded follow-up issues rather than bundling broad rewrites.\n\n"
        "## Triage and closure rules\n\n"
        "- Keep this checklist bounded to documentation and release-alignment triage.\n"
        "- Open separate focused issues or small PRs for confirmed drift; never edit docs or wiki pages automatically from this workflow.\n"
        "- Close this audit issue once triage is complete and follow-up issues are linked.\n"
    )


def run_audit(
    client: GitHubAuditClient,
    *,
    publish: bool,
    pre_baseline_override: bool | None,
    audit_date: str,
    repo_root: Path | None = None,
    reviewed_revision: str | None = None,
    expected_sha: str | None = None,
) -> tuple[int, str]:
    checkout_sha = reviewed_revision or resolve_checkout_head_sha(
        repo_root,
        expected_sha=expected_sha,
        env_sha=os.environ.get("GITHUB_SHA"),
    )

    if expected_sha and reviewed_revision and reviewed_revision != "unknown":
        exp = expected_sha.strip()
        rev = reviewed_revision.strip()
        if exp and not (rev.startswith(exp) or exp.startswith(rev)):
            raise AuditError(
                f"Checkout HEAD SHA {rev} does not match expected SHA {exp}."
            )
    repo_meta = client.fetch_repo_metadata()
    if repo_meta.get("archived") or repo_meta.get("disabled"):
        return 0, f"Skipped audit: repository {client.repo} is archived or disabled."

    default_branch = str(repo_meta.get("default_branch") or "master")
    if publish:
        verify_publish_branch(repo_root, default_branch)
    open_issues = client.fetch_open_issues()
    existing = find_existing_audit_issue(open_issues)
    if existing is not None:
        number = existing.get("number")
        title = existing.get("title", "")
        return 0, f"Skipped audit: existing audit issue #{number} is already open ({title})."

    if pre_baseline_override is not None:
        pre_baseline = pre_baseline_override
    else:
        baseline_state = client.fetch_issue_state(BASELINE_ISSUE_NUMBER)
        pre_baseline = baseline_state == "open"

    latest_tag, latest_tag_sha = client.fetch_latest_stable_release()
    ctx = AuditContext(
        repo=client.repo,
        default_branch=default_branch,
        reviewed_revision=checkout_sha,
        latest_stable_tag=latest_tag,
        latest_stable_sha=latest_tag_sha,
        audit_date=audit_date,
        pre_baseline=pre_baseline,
        sample_mode=False,
    )
    title = build_audit_title(ctx)
    body = build_audit_body(ctx, repo_root=repo_root)

    if not publish:
        return 0, f"Dry run (no issue created): Title: {title}\n\n{body}"

    created = client.create_issue(title, body, AUDIT_LABELS)
    created_number = int(created["number"])
    post_issues = client.fetch_open_issues()
    canonical = find_existing_audit_issue(post_issues)
    if canonical is not None and int(canonical.get("number", created_number)) < created_number:
        client.close_issue(created_number)
        return (
            0,
            f"Closed concurrent duplicate #{created_number}; canonical audit issue #{canonical['number']} remains open.",
        )
    return 0, f"Created audit issue #{created_number}: {title}"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the bounded documentation drift and release-alignment audit."
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO),
        help="Target GitHub repository in owner/name format.",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Publish the audit issue to GitHub when no open audit issue exists.",
    )
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Print a deterministic offline sample checklist without calling GitHub.",
    )
    parser.add_argument(
        "--expected-sha",
        default=None,
        help="Verify checked-out HEAD matches the expected workflow commit SHA.",
    )
    baseline_group = parser.add_mutually_exclusive_group()
    baseline_group.add_argument(
        "--pre-baseline",
        action="store_true",
        help="Force pre-baseline status regardless of #219 state.",
    )
    baseline_group.add_argument(
        "--post-baseline",
        action="store_true",
        help="Force post-baseline status regardless of #219 state.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repo_root = Path(__file__).resolve().parent.parent
    audit_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    try:
        checkout_sha = resolve_checkout_head_sha(
            repo_root,
            expected_sha=args.expected_sha,
            env_sha=os.environ.get("GITHUB_SHA"),
        )
    except AuditError as exc:
        print(f"Audit failed closed: {exc}", file=sys.stderr)
        return 1

    if args.sample:
        latest_tag, latest_sha = _read_local_sample_tag(repo_root)
        ctx = AuditContext(
            repo=args.repo,
            default_branch="master",
            reviewed_revision=checkout_sha,
            latest_stable_tag=latest_tag,
            latest_stable_sha=latest_sha,
            audit_date=audit_date,
            pre_baseline=not args.post_baseline,
            sample_mode=True,
        )
        print(f"Title: {build_audit_title(ctx)}")
        print(build_audit_body(ctx, repo_root=repo_root))
        return 0

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if args.publish and not token:
        print("Error: GH_TOKEN or GITHUB_TOKEN is required when --publish is set.", file=sys.stderr)
        return 1

    if args.pre_baseline:
        baseline_override: bool | None = True
    elif args.post_baseline:
        baseline_override = False
    else:
        baseline_override = None

    client = GitHubAuditClient(repo=args.repo, token=token)
    try:
        code, message = run_audit(
            client,
            publish=args.publish,
            pre_baseline_override=baseline_override,
            audit_date=audit_date,
            repo_root=repo_root,
            reviewed_revision=checkout_sha,
            expected_sha=args.expected_sha,
        )
    except AuditError as exc:
        print(f"Audit failed closed: {exc}", file=sys.stderr)
        return 1

    print(message)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
