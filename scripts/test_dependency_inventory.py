import io
import json
import subprocess
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import call, patch

from scripts.dependency_inventory import ROOT, inventory, main


class InventoryTest(unittest.TestCase):
    def test_repeated_edges_and_feature_union(self):
        graph = inventory(
            "0@app v1.0.0 (/home/me/checkout)|\n"
            "1@helper v2.0.0 (proc-macro)|derive\n"
            "2@shared v1.0.0|std,default\n"
            "1@shared v1.0.0|default,extra (*)\n"
            "2@shared v0.9.0|\n"
            "12@3d-lib v0.1.0| (*)\n"
        )
        self.assertEqual(graph["total"], 4)
        self.assertEqual(graph["direct"], 2)
        self.assertEqual(graph["transitive_only"], 2)
        self.assertEqual(graph["duplicates"], {"shared": ["0.9.0", "1.0.0"]})
        self.assertEqual(graph["packages"]["shared 1.0.0"],
                         {"direct": True, "features": ["default", "extra", "std"]})
        self.assertEqual(graph["packages"]["3d-lib 0.1.0"]["features"], [])
        self.assertNotIn("checkout", str(graph))

    def test_reject_unexpected_rows_and_multiple_roots(self):
        for tree in ("", "1@missing v1|", "0@a v1|\n0@b v2|", "0@a v1|\nunknown"):
            with self.subTest(tree=tree), self.assertRaises(ValueError):
                inventory(tree)


class InventoryCLITest(unittest.TestCase):
    MATRIX = (
        ("Cargo.toml", "x86_64-unknown-linux-gnu"),
        ("Cargo.toml", "x86_64-pc-windows-msvc"),
        ("Cargo.toml", "x86_64-apple-darwin"),
        ("Cargo.toml", "aarch64-apple-darwin"),
        ("packaging/linux-tray/Cargo.toml", "x86_64-unknown-linux-gnu"),
        ("tools/windows-qualification/Cargo.toml", "x86_64-unknown-linux-gnu"),
        ("tools/windows-qualification/Cargo.toml", "x86_64-pc-windows-msvc"),
    )

    ENGINE = (
        "0@app v1.0.0|\n"
        "1@helper v2.0.0|derive\n"
        "2@shared v1.0.0|std,default\n"
        "1@shared v1.0.0|extra,default (*)\n"
        "2@shared v0.9.0|\n"
    )
    TRAY = (
        "0@tray v1.0.0|\n"
        "1@shared v1.0.0|tray\n"
    )
    QUALIFICATION = (
        "0@qualification v1.0.0|\n"
        "1@helper v2.0.0|test\n"
        "2@support v1.0.0|\n"
    )
    HOST = "aarch64-apple-darwin"
    CARGO = "cargo 1.90.0"

    def expected_calls(self):
        commands = [
            (
                "cargo", "tree", "--locked",
                "--manifest-path", manifest,
                "--target", target,
                "--edges", "normal,build",
                "--prefix", "depth",
                "--format", "@{p}|{f}",
                "--color", "never",
            )
            for manifest, target in self.MATRIX
        ]
        commands.extend([
            ("rustc", "-vV"),
            ("cargo", "--version"),
        ])
        return [
            call(command, cwd=ROOT, text=True, encoding="utf-8")
            for command in commands
        ]

    def run_cli(self, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        responses = (
            [self.ENGINE] * 4
            + [self.TRAY]
            + [self.QUALIFICATION] * 2
            + [
                f"rustc 1.90.0\\nhost: {self.HOST}\\n",
                self.CARGO + "\\n",
            ]
        )
        # Use synthetic command responses for every subprocess.
        responses[-2] = responses[-2].replace("\\n", "\n")
        responses[-1] = responses[-1].replace("\\n", "\n")
        with patch("sys.argv", ["dependency_inventory.py", *args]), \
                patch(
                    "scripts.dependency_inventory.subprocess.check_output",
                    side_effect=responses,
                ) as mocked, \
                redirect_stdout(stdout), redirect_stderr(stderr):
            result = main()

        self.assertIsNone(result)
        self.assertEqual(mocked.call_args_list, self.expected_calls())
        self.assertEqual(stderr.getvalue(), "")
        return stdout.getvalue()

    def test_table_output_and_command_matrix(self):
        lines = self.run_cli().splitlines()
        self.assertEqual(lines[0], f"{self.CARGO} on {self.HOST}")
        self.assertEqual(
            lines[1],
            "manifest\ttarget\tdirect\ttransitive-only\ttotal\tmultiple versions",
        )

        totals = (
            [(2, 1, 3, "shared 0.9.0/1.0.0")] * 4
            + [(1, 0, 1, "-")]
            + [(1, 1, 2, "-")] * 2
        )
        expected = [
            "\t".join(map(str, (manifest, target, *counts)))
            for (manifest, target), counts in zip(self.MATRIX, totals)
        ]
        self.assertEqual(lines[2:], expected)

    def test_json_output_and_independent_graphs(self):
        report = json.loads(self.run_cli("--json"))
        self.assertEqual(report["cargo"], self.CARGO)
        self.assertEqual(report["host"], self.HOST)
        graphs = report["graphs"]

        self.assertEqual(
            [(graph["manifest"], graph["target"]) for graph in graphs],
            list(self.MATRIX),
        )
        self.assertEqual(
            [
                (graph["direct"], graph["transitive_only"], graph["total"])
                for graph in graphs
            ],
            [(2, 1, 3)] * 4 + [(1, 0, 1)] + [(1, 1, 2)] * 2,
        )

        for graph in graphs[:4]:
            self.assertEqual(
                graph["duplicates"],
                {"shared": ["0.9.0", "1.0.0"]},
            )
            self.assertEqual(
                graph["packages"]["shared 1.0.0"],
                {"direct": True, "features": ["default", "extra", "std"]},
            )

        self.assertEqual(
            graphs[4]["packages"],
            {"shared 1.0.0": {"direct": True, "features": ["tray"]}},
        )
        for graph in graphs[4:]:
            self.assertEqual(graph["duplicates"], {})

        for graph in graphs[5:]:
            self.assertEqual(
                graph["packages"],
                {
                    "helper 2.0.0": {"direct": True, "features": ["test"]},
                    "support 1.0.0": {"direct": False, "features": []},
                },
            )

    def test_failed_cargo_command_emits_no_partial_report(self):
        for args in ([], ["--json"]):
            with self.subTest(args=args):
                stdout = io.StringIO()
                stderr = io.StringIO()
                failure = subprocess.CalledProcessError(
                    101, self.expected_calls()[1].args[0]
                )

                with patch(
                    "sys.argv", ["dependency_inventory.py", *args]
                ), patch(
                    "scripts.dependency_inventory.subprocess.check_output",
                    side_effect=[self.ENGINE, failure],
                ) as mocked, redirect_stdout(stdout), redirect_stderr(stderr):
                    with self.assertRaises(subprocess.CalledProcessError) as raised:
                        main()

                self.assertEqual(raised.exception.returncode, 101)
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(stderr.getvalue(), "")
                self.assertEqual(
                    mocked.call_args_list, self.expected_calls()[:2]
                )

    def test_metadata_failure_emits_no_partial_report(self):
        responses = (
            [self.ENGINE] * 4
            + [self.TRAY]
            + [self.QUALIFICATION] * 2
            + [f"rustc 1.90.0\nhost: {self.HOST}\n"]
        )
        expected = self.expected_calls()

        for index in (7, 8):
            for args in ([], ["--json"]):
                with self.subTest(command=expected[index], args=args):
                    stdout = io.StringIO()
                    stderr = io.StringIO()
                    failure = subprocess.CalledProcessError(
                        101, expected[index].args[0]
                    )

                    with patch(
                        "sys.argv", ["dependency_inventory.py", *args]
                    ), patch(
                        "scripts.dependency_inventory.subprocess.check_output",
                        side_effect=responses[:index] + [failure],
                    ) as mocked, redirect_stdout(stdout), redirect_stderr(stderr):
                        with self.assertRaises(subprocess.CalledProcessError) as raised:
                            main()

                    self.assertEqual(raised.exception.returncode, 101)
                    self.assertEqual(stdout.getvalue(), "")
                    self.assertEqual(stderr.getvalue(), "")
                    self.assertEqual(
                        mocked.call_args_list, expected[:index + 1]
                    )
