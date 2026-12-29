import os
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


PROJECT = Path(__file__).resolve().parents[3]


class EntryPoints(unittest.TestCase):
    # @proves s-3wyk7p
    def test_command_exit_status(self):  # {#ut-rn6m2e}
        launchers = {
            "saferemove": "saferemove",
            "saferm": "saferemove",
            "saferecover": "saferecover",
            "safesnapshot": "safesnapshot",
            "safexpunge": "safexpunge",
            "safeexpunge": "safexpunge",
            "migrate-legacy-dumpster": "migrate_legacy_dumpster",
            "install-shell": "install_shell",
        }
        for name, module in launchers.items():
            with self.subTest(launcher=name):
                path = PROJECT / name
                self.assertTrue(os.access(path, os.X_OK))
                with patch(f"modules.commands.{module}.main", return_value=64) as main:
                    with self.assertRaises(SystemExit) as raised:
                        runpy.run_path(str(path), run_name="__main__")
                    main.assert_called_once_with()
                    self.assertEqual(raised.exception.code, 64)

    # @proves s-v2d8qx
    # @proves s-g5n0mb
    # @proves s-q8kr6h
    # @proves s-0he9xf
    # @proves s-z4ac1j
    # @proves s-2m8vqp
    def test_bash_alias_targets(self):  # {#ut-as9d4k}
        result = subprocess.run(
            ["/bin/bash", "-c", '. "$1"\nalias rm unrm undel ss expunge delete',
             "bash", PROJECT / "shell" / "aliases.sh"],
            capture_output=True, check=True, text=True, env={},
        )
        self.assertEqual(result.stdout.splitlines(), [
            "alias rm='saferemove'",
            "alias unrm='saferecover'",
            "alias undel='saferecover'",
            "alias ss='safesnapshot'",
            "alias expunge='safexpunge'",
            "alias delete='/bin/rm'",
        ])

    # @proves s-fk2pn6
    def test_coverage_dispatches_to_the_test_vm(self):  # {#ut-vm7c2p}
        from modules.commands._coverage_runner import run_pytest

        directory = PROJECT / "tmp" / f"coverage-dispatch-{uuid4().hex}"
        arguments = ["--cov=modules", "tests/test_cli.py"]
        environment = {
            "COVERAGE_FILE": str(directory / ".coverage"),
            "CONCORD_PYTEST_COVERAGE_ITEMS": str(directory / "pytest-items.json"),
        }
        with patch.dict(os.environ, environment), patch(
            "modules.commands._coverage_runner.subprocess.run"
        ) as run:
            run.return_value = subprocess.CompletedProcess([], 17)
            self.assertEqual(run_pytest(arguments), 17)
            run.assert_called_once_with(
                [sys.executable, "-B", PROJECT / "tests" / "run-vm.py",
                 "--concord-pytest", *arguments], env=os.environ, check=False,
            )
            run.reset_mock()
            with patch.dict(os.environ, {"COVERAGE_FILE": str(PROJECT / ".coverage")}):
                with self.assertRaisesRegex(ValueError, "inside the project tmp directory"):
                    run_pytest(arguments)
            run.assert_not_called()
