"""Run pytest and collect attributed Python subprocess coverage in the guest."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from containment import PROJECT


STAGED = PROJECT / "tmp" / "concord-coverage"
REPORT = "saferm-guest-coverage.json"
REPORTS = ("pytest-items.json", REPORT)


def coverage_environment(fixture):
    results = fixture / "coverage"
    results.mkdir()
    (results / "sitecustomize.py").write_text(
        'import os\n'
        'if "COVERAGE_PROCESS_START" in os.environ:\n'
        '    import coverage\n'
        '    coverage.process_startup()\n'
    )
    return {
        "PYTHONPATH": os.pathsep.join(map(str, (results, STAGED, STAGED / "packages", PROJECT))),
        "CONCORD_PYTEST_COVERAGE_ITEMS": str(results / "pytest-items.json"),
        "COVERAGE_FILE": str(results / ".coverage"),
        "COVERAGE_RCFILE": str(results / ".coveragerc"),
        "COVERAGE_CORE": "pytrace",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }


def normalize_context_lines(report):
    from coverage.parser import PythonParser

    data = json.loads(report.read_text())
    for name, file in data["files"].items():
        parser = PythonParser(filename=str(PROJECT / name))
        parser.parse_source()
        # Coverage's executed_lines already uses statement starts, while JSON
        # contexts retain the raw trace lines. Use the same parser for both.
        contexts = {}
        for line, names in file["contexts"].items():
            start = str(parser.first_line(int(line)))
            contexts.setdefault(start, set()).update(names)
        file["contexts"] = {line: sorted(names) for line, names in contexts.items()}
    report.write_text(json.dumps(data))


def run_pytest(arguments):
    import pytest

    fixture = Path(os.environ["SAFERM_TEST_FIXTURE"])
    results = fixture / "coverage"
    config = Path(os.environ["COVERAGE_RCFILE"])
    sources = [argument.removeprefix("--cov=") for argument in arguments if argument.startswith("--cov=")]
    config.write_text(
        "[run]\nparallel = true\ncontext = ${SAFERM_COVERAGE_CONTEXT-}\n"
        + "source =\n"
        + "".join(f"    {source}\n" for source in sources)
    )

    class FixtureCoverage:
        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtestloop(self, session):
            os.chdir(fixture)
            try:
                yield
            finally:
                os.chdir(PROJECT)

        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_protocol(self, item, nextitem):
            os.environ["COVERAGE_PROCESS_START"] = str(config)
            os.environ["SAFERM_COVERAGE_CONTEXT"] = f"{item.nodeid}|run"
            try:
                yield
            finally:
                os.environ.pop("COVERAGE_PROCESS_START")
                os.environ.pop("SAFERM_COVERAGE_CONTEXT")

    os.chdir(PROJECT)
    status = pytest.main([
        "-p", "pytest_cov.plugin", "-p", "no:cacheprovider",
        f"--ignore={PROJECT / 'tmp'}", *arguments,
    ], plugins=[FixtureCoverage()])
    if list(results.glob(".coverage.*")):
        subprocess.run([sys.executable, "-B", "-m", "coverage", "combine", "--append", results], check=True)
    subprocess.run([
        sys.executable, "-B", "-m", "coverage", "json", "--show-contexts", "-o", results / (REPORT + ".tmp"),
    ], check=True)
    normalize_context_lines(results / (REPORT + ".tmp"))
    (results / (REPORT + ".tmp")).replace(results / REPORT)
    return status


def export_reports(fixture):
    for name in REPORTS:
        shutil.copyfile(fixture / "coverage" / name, STAGED / name)
