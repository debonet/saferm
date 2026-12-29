import errno
import io
import stat
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import ANY, call, patch

from modules.commands import saferemove


class RemoveContracts(unittest.TestCase):
    def setUp(self):
        dumpster = patch.object(saferemove, "Dumpster")
        dumpster.start()
        self.addCleanup(dumpster.stop)

    # @proves s-8w3fm2
    # @proves s-x5nk7q
    def test_parse_preserves_operand_names_and_last_prompt_option(self):  # {#ut-r8k5dw}
        for flags, expected in ((("-f", "-i"), (False, True)), (("-i", "-f"), (True, False))):
            with self.subTest(flags=flags):
                options, paths = saferemove.parse([*flags, "--", "--help", "-x"])
                self.assertEqual((options.force, options.interactive), expected)
                self.assertFalse(options.one_device)
                self.assertEqual(paths, ["--help", "-x"])

    # @proves s-k3sj7v
    def test_force_ignores_missing_operands(self):  # {#ut-r6hy4q}
        missing = FileNotFoundError(errno.ENOENT, "No such file or directory")
        forced = saferemove.Remove(saferemove.Options(force=True), "saferemove")
        ordinary = saferemove.Remove(saferemove.Options(), "saferemove")
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            forced.error("absent", missing, lookup_failure=True)
            self.assertFalse(forced.failed)
            self.assertEqual(stderr.getvalue(), "")
            ordinary.error("absent", missing, lookup_failure=True)
        self.assertTrue(ordinary.failed)
        self.assertIn("absent: No such file or directory", stderr.getvalue())

    # @proves s-d7zm3q
    # @proves s-v2hk8z
    def test_rejects_root_and_dot_operands(self):  # {#ut-r3bc9h}
        command = saferemove.Remove(saferemove.Options(), "saferemove")
        stderr = io.StringIO()
        with redirect_stderr(stderr), patch.object(saferemove.os.path, "realpath", return_value="/") as resolve:
            paths = command.operands(["/", "root-link/", ".", "child/..", "ordinary"])
        self.assertEqual(paths, ["ordinary"])
        self.assertEqual(resolve.call_args_list, [call("/"), call("root-link/")])
        self.assertTrue(command.failed)
        self.assertIn('"/" may not be removed', stderr.getvalue())
        self.assertIn('"." and ".." may not be removed', stderr.getvalue())

    # @proves s-6qr8jh
    # @proves s-t7p2mn
    def test_batch_prompt_threshold_and_recursive_directory(self):  # {#ut-r2bs7n}
        regular = SimpleNamespace(st_mode=stat.S_IFREG)
        directory = SimpleNamespace(st_mode=stat.S_IFDIR)
        command = saferemove.Remove(saferemove.Options(once=True), "saferemove")
        with patch.object(saferemove, "lookup", return_value=regular), patch.object(
            saferemove, "ask", return_value=False,
        ) as ask:
            self.assertTrue(command.confirm_once(["a", "b", "c"]))
            ask.assert_not_called()
            self.assertFalse(command.confirm_once(["a", "b", "c", "d"]))
            ask.assert_called_once_with("remove 4 files? ")

        recursive = saferemove.Remove(saferemove.Options(once=True, recursive=True), "saferemove")
        with patch.object(saferemove, "lookup", return_value=directory), patch.object(
            saferemove, "ask", return_value=False,
        ) as ask:
            self.assertFalse(recursive.confirm_once(["folder"]))
            ask.assert_called_once_with("recursively remove folder? ")

    # @proves s-j4km8q
    def test_verbose_reports_only_successfully_archived_paths(self):  # {#ut-r5pz8f}
        command = saferemove.Remove(saferemove.Options(verbose=True), "saferemove")
        command.dumpster.archive.side_effect = [None, PermissionError(errno.EACCES, "Permission denied")]
        info = SimpleNamespace(st_mode=stat.S_IFREG)
        stdout = io.StringIO()
        with (
            patch.object(command, "confirm", return_value=True),
            redirect_stdout(stdout),
            redirect_stderr(io.StringIO()),
        ):
            command.remove("/fixture/first", "first", info, "first-tree", "/fixture/first")
            command.remove("/fixture/denied", "denied", info, "denied-tree", "/fixture/denied")
        self.assertEqual(stdout.getvalue(), "first\n")
        self.assertEqual(command.dumpster.archive.call_count, 2)
        self.assertTrue(command.failed)

    # @proves s-q8x2mv
    # @proves s-w6q2dx
    def test_directory_option_and_mixed_protected_operands(self):  # {#ut-r7mv3c}
        info = SimpleNamespace(st_mode=stat.S_IFDIR)
        for permits_directories in (False, True):
            with self.subTest(permits_directories=permits_directories):
                options = saferemove.Options(directories=permits_directories)
                command = saferemove.Remove(options, "saferemove")
                with patch.object(saferemove, "lookup", return_value=info) as lookup, patch.object(
                    saferemove, "canonical_source", return_value="/fixture/empty",
                ), patch.object(command, "remove") as remove, redirect_stderr(io.StringIO()):
                    self.assertEqual(command.run([".", "empty"]), 1)
                lookup.assert_called_once_with("empty")
                if permits_directories:
                    remove.assert_called_once_with("/fixture/empty", "empty", info, ANY, "/fixture/empty")
                else:
                    remove.assert_not_called()

    # @proves s-m8gx3r
    # @proves s-u4cp6n
    # @proves s-g9vn2x
    def test_help_and_errors_keep_the_invoked_name(self):  # {#ut-r9cd5s}
        invocation = "/fixture/my-saferm"
        stdout = io.StringIO()
        with patch.object(sys, "argv", [invocation, "--help"]), redirect_stdout(stdout):
            self.assertEqual(saferemove.main(), 0)
        self.assertTrue(stdout.getvalue().startswith("usage: my-saferm "))
        self.assertIn("See man saferemove for details.", stdout.getvalue())

        stderr = io.StringIO()
        with patch.object(sys, "argv", [invocation, "-Z"]), redirect_stderr(stderr):
            self.assertEqual(saferemove.main(), 64)
        self.assertTrue(stderr.getvalue().startswith("my-saferm: illegal option -- Z"))
