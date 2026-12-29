import contextlib
import errno
import io
import os
import stat
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, Mock, call, patch

from modules.commands import install_shell, migrate_legacy_dumpster
from modules.commands._cli import UsageParser


class InstallImportContracts(unittest.TestCase):
    # @proves s-m8gx3r
    # @proves s-u4cp6n
    # @proves s-g9vn2x
    def test_alternate_command_name(self):  # {#ut-z1gc7p}
        with patch.object(sys, "argv", ["/fixture/bin/alias-name"]):
            a_parser = UsageParser("install-shell", usage="%(prog)s --apply")

        s_help = a_parser.format_help()
        self.assertTrue(s_help.startswith("usage: alias-name --apply\n"))
        self.assertIn("See man install-shell for details.", s_help)
        a_error = io.StringIO()
        with contextlib.redirect_stderr(a_error), self.assertRaises(
            SystemExit
        ) as a_exit:
            a_parser.error("missing option")
        self.assertEqual(a_exit.exception.code, 2)
        self.assertIn("alias-name: error: missing option", a_error.getvalue())

    # @proves s-d9xr4q
    # @proves s-v7pk2m
    # @proves s-j5gn8c
    # @proves s-p6wq9r
    # @proves s-m2nv8k
    # @proves s-x7tf4v
    def test_startup_file_update(self):  # {#ut-iy7w9m}
        a_link = MagicMock(spec=Path)
        a_link.is_symlink.return_value = True
        a_target = a_link.resolve.return_value
        a_target.name = ".zshrc"
        y_original = b"# Existing settings\n"
        a_target.read_bytes.return_value = y_original
        a_target.exists.return_value = True
        a_target.is_file.return_value = True
        a_backup = Path("/fixture/dotfiles/.zshrc.saferm.bak")
        a_target.with_name.return_value = a_backup
        a_stage = Path("/fixture/stage/startup")
        a_stage_file, a_backup_file = MagicMock(), MagicMock()
        y_configured = (
            y_original + b"\n# >>> saferm shell setup (zsh) >>>\n"
            b"alias delete=/bin/rm\n# <<< saferm shell setup (zsh) <<<\n"
        )
        vs_alias = ["alias delete=/bin/rm"]

        with (
            patch.object(install_shell.tempfile, "TemporaryDirectory") as f_dir,
            patch.object(
                install_shell.os, "open", side_effect=[10, 11]
            ) as f_open,
            patch.object(
                install_shell.os, "fdopen",
                side_effect=[a_stage_file, a_backup_file],
            ),
            patch.object(install_shell.os, "replace") as f_replace,
            patch.object(install_shell.os, "utime"),
            patch.object(install_shell.os, "fsync"),
            patch.object(install_shell.shutil, "copystat") as f_copy_mode,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            f_dir.return_value.__enter__.return_value = str(a_stage.parent)
            install_shell.edit_startup(a_link, "zsh", vs_alias, dry_run=True)
            a_target.parent.mkdir.assert_not_called()
            f_dir.assert_not_called()
            f_open.assert_not_called()
            f_replace.assert_not_called()

            install_shell.edit_startup(a_link, "zsh", vs_alias, dry_run=False)
            a_target.with_name.assert_called_once_with(".zshrc.saferm.bak")
            z_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            self.assertEqual(f_open.call_args_list, [
                call(a_stage, z_flags, 0o600), call(a_backup, z_flags, 0o600),
            ])
            a_stage_file.__enter__.return_value.write.assert_called_once_with(
                y_configured
            )
            a_backup_file.__enter__.return_value.write.assert_called_once_with(
                y_original
            )
            f_copy_mode.assert_called_once_with(a_target, a_stage)
            f_replace.assert_called_once_with(a_stage, a_target)

            a_target.read_bytes.return_value = y_configured
            install_shell.edit_startup(a_link, "zsh", vs_alias, dry_run=False)
            f_dir.assert_called_once()
            self.assertEqual(f_open.call_count, 2)
            f_replace.assert_called_once()

    # @proves s-f5qm8j
    # @proves s-t8vx5n
    # @proves s-k7bm4p
    # @proves s-w3jp8c
    # @proves s-n4zk6r
    def test_legacy_preview_and_apply(self):  # {#ut-f1jc4k}
        a_legacy = Path("/fixture/legacy")
        a_sidecar = a_legacy / "1995.01.01.00.00.00-1-report.und"
        a_missing = a_legacy / "1995.01.01.00.00.00-missing.und"
        a_payload = a_sidecar.with_suffix("")
        a_info = SimpleNamespace(st_mode=stat.S_IFREG)
        s_original = "/fixture/files/report"

        def fa_lstat(a_path):
            if a_path == a_missing.with_suffix(""):
                raise FileNotFoundError(errno.ENOENT, "missing", str(a_path))
            return a_info

        for b_apply in (False, True):
            with self.subTest(apply=b_apply):
                vs_arg = ["migrate-legacy-dumpster", "--from", str(a_legacy)]
                if b_apply:
                    vs_arg.append("--apply")
                a_dumpster = Mock(root=Path("/fixture/dumpster"))
                a_output, a_error = io.StringIO(), io.StringIO()
                with (
                    patch.object(sys, "argv", vs_arg),
                    patch.object(migrate_legacy_dumpster, "require_macos"),
                    patch.object(migrate_legacy_dumpster, "Dumpster",
                                 return_value=a_dumpster),
                    patch.object(Path, "resolve", return_value=a_legacy),
                    patch.object(Path, "glob",
                                 return_value=[a_sidecar, a_missing]),
                    patch.object(Path, "is_file", return_value=False),
                    patch.object(Path, "lstat", autospec=True,
                                 side_effect=fa_lstat),
                    patch.object(Path, "read_bytes",
                                 return_value=(s_original + "\n").encode()),
                    patch.object(Path, "unlink", autospec=True) as f_unlink,
                    contextlib.redirect_stdout(a_output),
                    contextlib.redirect_stderr(a_error),
                ):
                    a_operations = Mock()
                    a_operations.attach_mock(a_dumpster.archive, "archive")
                    a_operations.attach_mock(f_unlink.mock, "unlink")
                    self.assertEqual(migrate_legacy_dumpster.main(), 1)

                self.assertIn("payload is missing", a_error.getvalue())
                if b_apply:
                    self.assertIn(
                        "1 imported, 1 skipped.", a_output.getvalue()
                    )
                    self.assertEqual(a_operations.mock_calls, [
                        call.archive(str(a_payload), a_info, ANY,
                                     str(a_payload), original=s_original,
                                     removed_ns=ANY),
                        call.unlink(a_sidecar),
                    ])
                else:
                    self.assertIn("1 ready to import, 1 skipped.",
                                  a_output.getvalue())
                    self.assertEqual(a_operations.mock_calls, [])
