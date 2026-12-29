import io
import stat
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, call, patch


ARCHIVE_INFO = SimpleNamespace(st_dev=1, st_ino=2, st_mode=stat.S_IFREG)


def archive_entry(path, *, tree="saved", directory=False):
    return SimpleNamespace(
        id=f"{tree}:{path}",
        path=f"/fixture/{path}",
        payload=f"/vault/{tree}/{path}",
        tree=tree,
        directory=directory,
        removed_ns=0,
        accessed_ns=0,
        modified_ns=0,
    )


def expunge_options(*patterns, recursive=False, directories=False, prompt=None):
    return SimpleNamespace(
        pattern=[f"/fixture/{pattern}" for pattern in patterns],
        recursive=recursive,
        directories=directories,
        prompt=prompt,
        all=False,
        x=False,
    )


class RecoveryExpungeContracts(unittest.TestCase):
    # @proves s-d3mv7k
    def test_recovery_matches_recorded_paths(self):  # {#ut-6sr8mx}
        from modules.commands import saferecover

        options = SimpleNamespace(
            id=None, pattern=["/fixture/report-*.txt"],
            anywhere=False, literal=False,
        )
        records = [
            (archive_entry("report-current.txt"), True),
            (archive_entry("report-current.csv"), True),
            (archive_entry("other/report-current.txt"), True),
        ]
        self.assertEqual(saferecover.matches(options, records), records[:1])

    # @proves s-d9hm4v
    def test_recovery_restores_chosen_tree(self):  # {#ut-3sx7vc}
        from modules.commands import saferecover

        selected = archive_entry("project", tree="chosen", directory=True)
        child = archive_entry("project/config", tree="chosen")
        old = archive_entry("project/old-config", tree="old")
        sibling = archive_entry("project-sibling/config", tree="chosen")
        records = [(entry, True) for entry in (selected, old, sibling, child)]
        dumpster = Mock()
        dumpster.restore.return_value = None
        restored = set()
        with (
            patch.object(saferecover, "os", Mock()),
            redirect_stdout(io.StringIO()),
        ):
            success = saferecover.restore_branch(
                dumpster, selected, records, restored, None,
                program="saferecover",
            )
        self.assertTrue(success)
        self.assertEqual(dumpster.restore.call_args_list, [
            call(selected, current=None), call(child, current=None),
        ])
        self.assertEqual(restored, {selected.path, child.path})

    # @proves s-x5nk7q
    def test_recovery_accepts_leading_dash(self):  # {#ut-3rj8ma}
        from modules.commands import saferecover

        with (
            patch.object(sys, "argv", ["saferecover", "--", "--help"]),
            patch.object(saferecover, "require_macos"),
            patch.object(saferecover, "Dumpster") as dumpster,
            patch.object(saferecover, "matches", return_value=[]) as matches,
            redirect_stderr(io.StringIO()),
        ):
            dumpster.return_value.read.return_value = []
            self.assertEqual(saferecover.main(), 1)
        matches.assert_called_once()
        self.assertEqual(matches.call_args.args[0].pattern, ["--help"])

    # @proves s-n6kw4r
    def test_expunge_matches_same_tree_descendants(self):  # {#ut-9ex3ry}
        from modules.commands import safexpunge

        root = archive_entry("project", tree="chosen", directory=True)
        child = archive_entry("project/config", tree="chosen")
        old = archive_entry("project/old-config", tree="older")
        sibling = archive_entry("project-sibling/config", tree="chosen")
        records = [(entry, True) for entry in (root, old, child, sibling)]
        options = expunge_options("project", recursive=True)
        filesystem = Mock(lstat=Mock(return_value=ARCHIVE_INFO))
        with patch.object(safexpunge, "os", filesystem):
            review = safexpunge.review_candidates(options, records)
        choices, _, checked, blocked, problems = review
        self.assertEqual(choices, [(root, True), (child, True)])
        self.assertEqual(checked, {0, 1})
        self.assertEqual(blocked, {})
        self.assertEqual(problems, [])

    # @proves s-f2vp7m
    # @proves s-p8zn4k
    def test_expunge_d_allows_only_empty_directories(self):  # {#ut-5dx8fr}
        from modules.commands import safexpunge

        empty = archive_entry("empty", directory=True)
        nonempty = archive_entry("nonempty", directory=True)
        records = [(empty, True), (nonempty, True)]
        options = expunge_options("empty", "nonempty", directories=True)
        filesystem = Mock(lstat=Mock(return_value=ARCHIVE_INFO))
        with (
            patch.object(safexpunge, "os", filesystem),
            patch.object(
                safexpunge, "directory_empty",
                side_effect=lambda payload: payload == empty.payload,
            ),
        ):
            _, _, checked, blocked, problems = safexpunge.review_candidates(
                options, records,
            )
        self.assertEqual(checked, {0})
        self.assertEqual(blocked, {1: "Nonempty directory requires -r"})
        self.assertEqual(problems, [
            f"{nonempty.path!r}: Nonempty directory requires -r",
        ])

    # @proves s-c8jr2w
    # @proves s-r4vn7k
    def test_expunge_missing_pattern_honors_force(self):  # {#ut-7hx3em}
        from modules.commands import safexpunge

        missing = "'/fixture/missing*': no matching archived entries"
        for prompt, expected in ((None, [missing]), ("force", [])):
            with self.subTest(prompt=prompt):
                review = safexpunge.review_candidates(
                    expunge_options("missing*", prompt=prompt), [],
                )
                choices, _, checked, _, problems = review
                self.assertEqual(choices, [])
                self.assertEqual(checked, set())
                self.assertEqual(problems, expected)

    # @proves s-h3xb8q
    def test_expunge_rejects_nonterminal(self):  # {#ut-2hn6ex}
        from modules.commands import safexpunge

        stderr = io.StringIO()
        with (
            patch.object(sys, "argv", ["safexpunge", "archive*"]),
            patch.object(sys, "stdin", io.StringIO()),
            patch.object(sys, "stdout", io.StringIO()),
            patch.object(safexpunge, "Dumpster") as dumpster,
            redirect_stderr(stderr),
            self.assertRaises(SystemExit) as caught,
        ):
            safexpunge.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("an interactive terminal is required", stderr.getvalue())
        dumpster.assert_not_called()

    # @proves s-y5mc3q
    # @proves s-b6xt9m
    def test_expunge_picker_honors_last_prompt_option(self):  # {#ut-4mx6tp}
        from modules.commands import safexpunge

        entry = archive_entry("report")
        tty = Mock()
        tty.isatty.return_value = True
        filesystem = Mock(lstat=Mock(return_value=ARCHIVE_INFO))
        picker = Mock(return_value=None)
        cases = ((["-f", "-i"], set()), (["-i", "-f"], {0}))
        for flags, expected in cases:
            with (
                self.subTest(flags=flags),
                patch.object(sys, "argv", ["safexpunge", *flags, entry.path]),
                patch.object(sys, "stdin", tty),
                patch.object(sys, "stdout", tty),
                patch.object(safexpunge, "require_macos"),
                patch.object(safexpunge, "Dumpster") as dumpster,
                patch.object(safexpunge, "os", filesystem),
                patch.object(safexpunge.curses, "wrapper", picker),
            ):
                picker.reset_mock()
                dumpster.return_value.read.return_value = [(entry, True)]
                self.assertEqual(safexpunge.main(), 0)
                picker.assert_called_once_with(
                    safexpunge.pick_screen, None, [(entry, True)],
                    expunge=True, initially_checked=expected, blocked={},
                )
                dumpster.return_value.expunge.assert_not_called()
