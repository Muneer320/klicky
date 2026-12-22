"""Regression checks for contributor-tracker text, grouping and counts."""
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


class TrackerTextTests(unittest.TestCase):
    def test_key_names_survive_in_the_rendered_row(self):
        body = "x" * 132 + " Try `klicky <Tab>` and `klicky help <Tab>`. More text follows."
        rendered = tracker.render([issue(478, [], body=body)], [])
        self.assertIn(
            "Try &#96;klicky &lt;Tab&gt;&#96; and &#96;klicky help &lt;Tab&gt;&#96;.",
            rendered,
        )

    def test_description_limit_does_not_split_an_entity(self):
        self.assertEqual(tracker.description("x" * 176 + "|more"), "x" * 176 + "&#124;...")

    def test_code_stays_escaped_and_surrounding_markup_is_removed(self):
        body = "<b>Use</b> ``cmd ` <DIRECTORY> | @name`` <!-- hidden --> <i>here</i>"
        self.assertEqual(
            tracker.description(body),
            "Use &#96;&#96;cmd &#96; &lt;DIRECTORY&gt; &#124; @\u200bname&#96;&#96; here",
        )

    def test_backticks_in_html_attributes_do_not_open_code_spans(self):
        body = '<a title="try `x > y`">See</a> `<Tab>`'
        self.assertEqual(tracker.description(body), "See &#96;&lt;Tab&gt;&#96;")

    def test_code_closes_inside_apparent_attribute(self):
        body = 'Use `<a href="`"> <b>outside</b> and `<Tab>`'
        self.assertEqual(
            tracker.description(body),
            'Use &#96;&lt;a href="&#96;"&gt; outside and &#96;&lt;Tab&gt;&#96;',
        )

    def test_title_comments_and_unclosed_quotes(self):
        for title in ("<!-- don't --> Fix parser", "<b title='x> Fix parser"):
            with self.subTest(title=title):
                self.assertEqual(tracker.text(title), "Fix parser")

    def test_literal_comment_in_code(self):
        value = "Use `<!-- x -->` <!-- hidden --> here"
        expected = "Use &#96;&lt;!-- x --&gt;&#96; here"
        self.assertEqual(tracker.text(value), expected)
        self.assertEqual(tracker.description(value), expected)

    def test_soft_wrapped_code_preserves_literal_comment(self):
        body = "Use `example\n<!-- literal -->\n<Tab>` then continue."
        self.assertEqual(
            tracker.description(body),
            "Use &#96;example &lt;!-- literal --&gt; &lt;Tab&gt;&#96; then continue.",
        )

    def test_comments_and_fences_do_not_open_each_other(self):
        body = "Before\n<!-- hidden\n```\n-->\n~~~text\n<!-- hidden\n~~~\nVisible text."
        for newline in ("\n", "\r\n", "\r"):
            self.assertEqual(tracker.description(body.replace("\n", newline)), "Before Visible text.")

    def test_multiline_comment_after_literal_comment(self):
        body = "Use `<!-- x -->` <!-- don't\nshow this --> here"
        self.assertEqual(tracker.description(body), "Use &#96;&lt;!-- x --&gt;&#96; here")

    def test_unmatched_delimiter_does_not_hide_later_code(self):
        self.assertEqual(
            tracker.text("`` <b>Try</b> `<Tab>` <br>"),
            "&#96;&#96; Try &#96;&lt;Tab&gt;&#96;",
        )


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
