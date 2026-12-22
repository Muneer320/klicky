"""Regression checks for contributor-tracker grouping and counts."""
import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location(
    "contributor_tracker", Path(__file__).with_name("update-contributor-tracker.py")
)
tracker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tracker)


def issue(number, labels=(), assignees=(), **extra):
    return {
        "number": number,
        "title": f"Task {number}",
        "body": "A task description.",
        "state": "open",
        "labels": [{"name": name} for name in labels],
        "assignees": [{"login": login} for login in assignees],
        **extra,
    }


def group(rendered, name, count):
    return rendered.split(
        f"<summary><strong>{name} ({count})</strong></summary>", 1
    )[1].split("</details>", 1)[0]


class TrackerGroupingTests(unittest.TestCase):
    def test_planning_and_blocked_have_disjoint_sections(self):
        rendered = tracker.render([
            issue(1, ["planning", "help wanted"]),
            issue(2, ["blocked", "good first issue"]),
            issue(3, ["planning", "blocked", "help wanted"]),
            issue(4, ["reserved-for-me"]),
            issue(5, ["good first issue"]),
            issue(6, ["help wanted"]),
            issue(7),
            issue(8, ["blocked", "planning"], ["maintainer"]),
            issue(9, ["blocked"], state="closed"),
            issue(tracker.TRACKER, ["planning"]),
            issue(10, ["blocked"], pull_request={"url": "example"}),
        ], [])
        self.assertIn("**8 open issues** · **1 assigned** · **1 unassigned first-contribution tasks**", rendered)
        planning = group(rendered, "Planning and reserved work", 2)
        blocked = group(rendered, "Blocked and external dependencies", 2)
        self.assertIn("[#1 Task 1]", planning)
        self.assertIn("[#4 Task 4]", planning)
        self.assertIn("[#2 Task 2]", blocked)
        self.assertIn("[#3 Task 3]", blocked)
        for number in range(1, 9):
            self.assertEqual(rendered.count(f"[#{number} Task {number}]"), 1)
        self.assertIn("[#8 Task 8]", group(rendered, "Assigned issues", 1))
        self.assertIn("[#5 Task 5]", group(rendered, "Available first contributions", 1))
        self.assertIn("[#6 Task 6]", group(rendered, "More available work", 1))
        self.assertIn("[#7 Task 7]", group(rendered, "Other open issues", 1))
        for number in (9, 10, tracker.TRACKER):
            self.assertNotIn(f"[#{number} Task {number}]", rendered)

    def test_empty_sections_are_shown_separately(self):
        rendered = tracker.render([], [])
        for name in ("Planning and reserved work", "Blocked and external dependencies"):
            self.assertIn("None currently.", group(rendered, name, 0))
        self.assertNotIn("Planning, blocked and external dependencies", rendered)


if __name__ == "__main__":
    unittest.main()
