"""Render the upstream contributor tracker without executing issue or PR content."""
import argparse
import json
import re
import subprocess

REPOSITORY = "Muneer320/klicky"
TRACKER = 396
START = "<!-- contributor-tracker:start -->"
END = "<!-- contributor-tracker:end -->"


# Prefer complete quoted attributes, then fall back to the next > for malformed tags.
TOKEN = re.compile(r"""<!--.*?(?:-->|$)|<(?:[^<>"']|"[^"]*"|'[^']*')*>|<[^<>]*>|`+""", re.DOTALL)


# In descriptions, consume a fence or a comment first, whichever opens first.
BLOCK_TOKEN = re.compile(
    r"(?m:^[ \t]*(?P<fence>`{3,}|~{3,})[^\n]*)|" + TOKEN.pattern, re.DOTALL
)


def strip_markup(value, *, blocks=False):
    # A closing delimiter can occur inside what only looks like an HTML tag.
    # Index raw runs once, then skip whole code spans when looking for markup.
    next_run = {}
    ends = {}
    boundaries = r"\n[ \t\r]*\n|(?m:^[ \t]*(?:`{3,}|~{3,})[^\n]*)|`+"
    for run in reversed(list(re.finditer(boundaries, value))):
        if run[0].startswith("\n") or re.match(r"^[ \t]*(?:`{3,}|~{3,})", run[0]):
            next_run.clear()
            continue
        width = run.end() - run.start()
        if width in next_run:
            ends[run.start()] = next_run[width]
        next_run[width] = run.end()

    pattern = BLOCK_TOKEN if blocks else TOKEN
    parts = []
    start = pos = 0
    while token := pattern.search(value, pos):
        if token.lastgroup == "fence":
            fence = token["fence"]
            closing = re.compile(rf"(?m)^[ \t]*{fence[0]}{{{len(fence)},}}[ \t\r]*$")
            close = closing.search(value, token.end())
            pos = close.end() if close else len(value)
        else:
            pos = ends.get(token.start(), token.end())
            if token[0].startswith("`") or (blocks and not token[0].startswith("<!--")):
                continue
        parts.append(value[start:token.start()])
        # A removed block on its own line must not create a paragraph break.
        if blocks and (not token.start() or value[token.start() - 1] == "\n"):
            if value.startswith("\n", pos):
                pos += 1
        start = pos
    parts.append(value[start:])
    return "".join(parts)


def text(value, *, limit=None):
    value = strip_markup(str(value or ""))
    value = " ".join(value.split())
    # Count visible characters before escaping expands them into HTML entities.
    if limit is not None and len(value) > limit:
        value = value[:limit - 3] + "..."
    return value.replace("&", "&amp;").replace("\\", "&#92;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "&#124;").replace("[", "&#91;").replace("]", "&#93;").replace("`", "&#96;").replace("@", "@\u200b")


def description(body):
    lines = []
    body = (body or "").replace("\r\n", "\n").replace("\r", "\n")
    for line in strip_markup(body, blocks=True).splitlines():
        line = line.strip()
        if not line and lines:
            break
        if not line or line.startswith(("#", ">")):
            continue
        lines.append(line)
    return text(" ".join(lines), limit=180)


def people(assignees):
    # Links identify assignees without sending repeated @mention notifications.
    return ", ".join(f"[{text(person['login'])}](https://github.com/{person['login']})" for person in assignees) or "Unassigned"


def render(issues, pulls):
    groups = {name: [] for name in (
        "Available first contributions", "More available work", "Assigned issues",
        "Planning and reserved work", "Blocked and external dependencies", "Other open issues",
    )}
    for issue in sorted(issues, key=lambda item: item["number"]):
        if issue.get("pull_request") or issue["number"] == TRACKER or issue["state"] != "open":
            continue
        labels = {label["name"] for label in issue["labels"]}
        if issue["assignees"]:
            group = "Assigned issues"
        elif "blocked" in labels:
            group = "Blocked and external dependencies"
        elif labels & {"planning", "reserved-for-me"}:
            group = "Planning and reserved work"
        elif "good first issue" in labels:
            group = "Available first contributions"
        elif "help wanted" in labels:
            group = "More available work"
        else:
            group = "Other open issues"
        groups[group].append(issue)

    count = sum(len(items) for items in groups.values())
    lines = [START, f"**{count} open issues** · **{len(groups['Assigned issues'])} assigned** · **{len(groups['Available first contributions'])} unassigned first-contribution tasks**", "",
             "Unassigned is not a reservation: read the issue's latest comments and linked work, then wait for assignment before starting. Planning and blocked items need agreement or a dependency first.", ""]
    for name, items in groups.items():
        details = "<details open>" if name == "Available first contributions" else "<details>"
        lines += [details, f"<summary><strong>{name} ({len(items)})</strong></summary>", ""]
        if not items:
            lines += ["None currently.", ""]
        else:
            lines += ["| Issue | Description | Level | Labels | Assigned to |", "|---|---|---|---|---|"]
            for issue in items:
                labels = sorted(label["name"] for label in issue["labels"])
                levels = [label for label in labels if re.fullmatch(r"level [123]", label)]
                level = text(", ".join(levels)) if levels else "Not graded"
                shown_labels = ", ".join(text(label) for label in labels if label not in levels)
                link = f"[#{issue['number']} {text(issue['title'])}](https://github.com/{REPOSITORY}/issues/{issue['number']})"
                lines.append(f"| {link} | {description(issue.get('body'))} | {level} | {shown_labels} | {people(issue['assignees'])} |")
            lines.append("")
        lines += ["</details>", ""]

    open_pulls = [pull for pull in pulls if pull["state"] == "open"]
    lines += ["<details>", f"<summary><strong>Open pull requests ({len(open_pulls)})</strong></summary>", ""]
    if open_pulls:
        lines += ["| Pull request | Author | State |", "|---|---|---|"]
        for pull in sorted(open_pulls, key=lambda item: item["number"]):
            link = f"[#{pull['number']} {text(pull['title'])}](https://github.com/{REPOSITORY}/pull/{pull['number']})"
            author = people([pull['user']]) if pull.get('user') else "Deleted account"
            state = "Draft" if pull.get("draft") else "Open for review"
            lines.append(f"| {link} | {author} | {state} |")
        lines += ["", "Open for review does not mean approved or ready to merge.", ""]
    else:
        lines += ["None currently.", ""]
    lines += ["</details>", END]
    result = "\n".join(lines)
    if len(result) > 60000:
        raise ValueError("Tracker exceeds the issue-body budget; keep the existing body and split the display first")
    return result


def replace_section(body, generated):
    if body.count(START) != 1 or body.count(END) != 1 or body.index(START) >= body.index(END):
        raise ValueError("Tracker must have exactly one ordered pair of generated-section markers")
    before, remainder = body.split(START)
    _, after = remainder.split(END)
    result = before + generated + after
    if len(result) > 65536:
        raise ValueError("Tracker exceeds GitHub's body limit; no update made")
    return result


def api(endpoint, payload=None, paginate=False):
    command = ["gh", "api", endpoint]
    if paginate:
        command += ["--paginate", "--slurp"]
    if payload is not None:
        command += ["--method", "PATCH", "--input", "-"]
    result = subprocess.run(command, input=json.dumps(payload) if payload is not None else None,
                            capture_output=True, text=True, encoding="utf-8", timeout=45, check=True)
    return json.loads(result.stdout)


def snapshot():
    issues = api(f"repos/{REPOSITORY}/issues?state=open&per_page=100", paginate=True)
    pulls = api(f"repos/{REPOSITORY}/pulls?state=open&per_page=100", paginate=True)
    return render([item for page in issues for item in page], [item for page in pulls for item in page])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true", help="Update only the generated section of the fixed upstream tracker")
    args = parser.parse_args()
    generated = snapshot()
    if not args.publish:
        print(generated)
        return
    endpoint = f"repos/{REPOSITORY}/issues/{TRACKER}"
    issue = api(endpoint)
    updated = replace_section(issue["body"], generated)
    if updated != issue["body"]:
        api(endpoint, {"body": updated})
        print(f"Updated contributor tracker #{TRACKER}")
    else:
        print("Contributor tracker is already current")


if __name__ == "__main__":
    main()
