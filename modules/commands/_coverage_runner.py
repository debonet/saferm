#!/usr/bin/env python3
"""Adapt Concord's pytest subprocess calls to the disposable guest."""

import os
import shutil
import subprocess
import sys
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[2]
SCRATCH = PROJECT / "tmp"
DEPENDENCIES = SCRATCH / "saferm-coverage-deps"
REPORT = "saferm-guest-coverage.json"


def coverage_directory(environment):
    data = Path(environment["COVERAGE_FILE"]).resolve()
    if SCRATCH != SCRATCH.resolve() or data.name != ".coverage" or not data.is_relative_to(SCRATCH):
        raise ValueError("expected Concord's coverage data path inside the project tmp directory")
    return data.parent


def python_environment():
    return {**os.environ, "PYTHONPATH": str(DEPENDENCIES), "PYTHONDONTWRITEBYTECODE": "1"}


def prepare_dependencies():
    if SCRATCH != SCRATCH.resolve() or DEPENDENCIES != DEPENDENCIES.resolve():
        raise ValueError("expected real coverage dependency directories under the project tmp directory")
    if not DEPENDENCIES.is_dir():
        subprocess.run(
            ["uv", "pip", "install", "--target", DEPENDENCIES, "--python-version", "3.10",
             "--only-binary", ":all:", "-r", PROJECT / "tests" / "coverage-requirements.txt"],
            env={**os.environ, "UV_CACHE_DIR": str(SCRATCH / "uv-cache")},
            check=True, stdout=sys.stderr,
        )


# @implements s-fk2pn6
# @tested-by #ut-vm7c2p
def run_pytest(arguments):
    directory = coverage_directory(os.environ)
    items = Path(os.environ["CONCORD_PYTEST_COVERAGE_ITEMS"]).resolve()
    if items != directory / "pytest-items.json":
        raise ValueError("unexpected Concord coverage items path")
    if directory.is_dir():
        items.unlink(missing_ok=True)
        (directory / REPORT).unlink(missing_ok=True)
    return subprocess.run(
        [sys.executable, "-B", PROJECT / "tests" / "run-vm.py", "--concord-pytest", *arguments],
        env=os.environ, check=False,
    ).returncode


def main(arguments):
    if len(arguments) == 2 and arguments[0] == "-c":
        prepare_dependencies()
        return subprocess.run(
            [sys.executable, "-B", *arguments], env=python_environment(), check=False,
        ).returncode
    if arguments[:2] == ["-m", "pytest"]:
        return run_pytest(arguments[2:])
    if len(arguments) == 6 and arguments[:5] == ["-m", "coverage", "json", "--show-contexts", "-o"]:
        directory = coverage_directory(os.environ)
        output = Path(arguments[5]).resolve()
        if output != directory / "pytest-coverage.json":
            raise ValueError("unexpected Concord coverage report path")
        shutil.copyfile(directory / REPORT, output)
        return 0
    raise ValueError("unsupported Concord Python invocation")


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"saferm coverage: {error}", file=sys.stderr)
        sys.exit(1)
