#!/usr/bin/env python3
"""Prepare the fixture volumes and run tests under the macOS write allowlist."""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path

from containment import PROJECT, require_vm, verify_fixture

HERE = Path(__file__).resolve().parent
HDIUTIL = "/usr/bin/hdiutil"
SANDBOX = "/usr/bin/sandbox-exec"


@contextmanager
def disposable_volume(session, name, *, size="64m"):
    mount = session / name
    mount.mkdir()
    image = session / f"{name}.sparseimage"
    subprocess.run(
        [HDIUTIL, "create", "-size", size, "-fs", "APFS", "-volname", f"saferm-{name}",
         "-type", "SPARSE", image], check=True, stdout=subprocess.DEVNULL, timeout=30,
    )
    subprocess.run(
        [HDIUTIL, "attach", "-nobrowse", "-noautoopen", "-owners", "off", "-mountpoint", mount, image],
        check=True, stdout=subprocess.DEVNULL, timeout=30,
    )
    try:
        yield mount
    finally:
        subprocess.run([HDIUTIL, "detach", mount], check=True, stdout=subprocess.DEVNULL, timeout=30)


def launch(session, stack, check_only, pytest_arguments):
    fixture = session / "fixture"
    if check_only:
        fixture.mkdir()
        second = fixture
    else:
        # Parallel coverage databases and the final JSON share the primary fixture.
        fixture_size = "256m" if pytest_arguments is not None else "64m"
        fixture = stack.enter_context(disposable_volume(session, "fixture", size=fixture_size))
        second = stack.enter_context(disposable_volume(session, "second"))

    guard = session / "outside"
    guard.mkdir()
    (guard / "empty").mkdir()
    for name in ("canary", "untouched"):
        (guard / name).write_text(session.name)
    (fixture / "outside-link").symlink_to(guard, target_is_directory=True)

    for name in ("bin", "home", "temp"):
        (fixture / name).mkdir(mode=0o700)
    (fixture / "bin" / "python3").symlink_to(sys.executable)
    git = shutil.which("git")
    if git:
        (fixture / "bin" / "git").symlink_to(Path(git).resolve())
    env = {
        "HOME": str(fixture / "home"),
        "TMPDIR": str(fixture / "temp"),
        "XDG_DATA_HOME": str(fixture / "home" / "data"),
        "SAFERM_DUMPSTER": str(fixture / "home" / "dumpster"),
        "SAFERM_TEST_FIXTURE": str(fixture),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PATH": f"{fixture / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "en_US.UTF-8",
        "TERM": "xterm",
    }
    arguments = ["--check-only"] if check_only else []
    if pytest_arguments is not None:
        from coverage_guest import coverage_environment

        env.update(coverage_environment(fixture))
        arguments = ["--concord-pytest", *pytest_arguments]
    status = subprocess.run(
        [SANDBOX, "-f", HERE / "fixture.sb", "-D", f"FIXTURE={fixture}",
         "-D", f"SECOND_FIXTURE={second}", sys.executable, "-B", Path(__file__).resolve(),
         "--worker", *arguments],
        cwd=fixture, env=env, stdin=subprocess.DEVNULL, close_fds=True, timeout=240,
    )
    if pytest_arguments is not None:
        from coverage_guest import export_reports

        export_reports(fixture)
    return status.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="exercise only the permission canaries")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--concord-pytest", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    options = parser.parse_args()

    try:
        if sys.version_info < (3, 10):
            raise RuntimeError("the test runner requires Python 3.10 or newer")
        if options.worker:
            verify_fixture(require_guest=not options.check_only)
            print("Filesystem containment checks passed.", flush=True)
            if options.check_only:
                return 0
            if options.concord_pytest is not None:
                from coverage_guest import run_pytest

                return run_pytest(options.concord_pytest)
            sys.path.insert(0, str(PROJECT))
            loader = unittest.TestLoader()
            directories = [HERE, *sorted((PROJECT / "modules").glob("*/tests"))]
            suite = unittest.TestSuite(
                loader.discover(str(directory), top_level_dir=str(directory))
                for directory in directories
            )
            return int(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())

        if not options.check_only:
            require_vm()
        scratch = PROJECT / "tmp"
        scratch.mkdir(exist_ok=True)
        if scratch != scratch.resolve():
            raise RuntimeError("the project's tmp directory must be a real directory")
        session = Path(tempfile.mkdtemp(prefix="saferm-test-", dir=scratch))
        try:
            # ExitStack detaches both images before fixture cleanup.
            with ExitStack() as stack:
                return launch(session, stack, options.check_only, options.concord_pytest)
        finally:
            if any((session / name).is_mount() for name in ("fixture", "second")):
                raise RuntimeError(f"fixture volume still mounted at {session}")
            shutil.rmtree(session)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"contained tests: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
