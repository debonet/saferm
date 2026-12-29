"""Check that the kernel denies writes outside the disposable test volumes."""

import errno
import os
import pty
import stat
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PERMISSION_ERRORS = (errno.EACCES, errno.EPERM)


def require_vm():
    if sys.platform != "darwin" or os.getuid() == 0 or os.geteuid() == 0:
        raise RuntimeError("the suite requires an unprivileged macOS guest")
    try:
        hardware = subprocess.check_output(
            ["/usr/sbin/sysctl", "-n", "hw.model"], text=True, stderr=subprocess.DEVNULL, timeout=5,
        ).strip()
        virtual = subprocess.check_output(
            ["/usr/sbin/sysctl", "-n", "kern.hv_vmm_present"], text=True, stderr=subprocess.DEVNULL, timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("unable to confirm a macOS guest") from error
    if not hardware.startswith("VirtualMac") or virtual != "1":
        raise RuntimeError("the suite must run in a disposable macOS guest")


def denied(operation, *arguments, errors=PERMISSION_ERRORS):
    try:
        operation(*arguments)
    except OSError as error:
        if error.errno in errors:
            return
        raise RuntimeError(f"containment check returned an unexpected error: {error}") from error
    raise RuntimeError(f"containment check allowed {operation.__name__}({arguments!r})")


def verify_fixture(*, require_guest=True):
    value = os.environ.get("SAFERM_TEST_FIXTURE")
    if not value:
        raise RuntimeError("use tests/run-vm.py to start a contained test run")
    if require_guest:
        require_vm()
    fixture = Path(value)
    session = fixture.parent
    if (
        fixture.name != "fixture"
        or session.parent != PROJECT / "tmp"
        or not session.name.startswith("saferm-test-")
        or fixture != fixture.resolve(strict=True)
        or fixture != Path.cwd()
    ):
        raise RuntimeError("invalid test fixture directory")

    token = session.name
    guard = session / "outside"
    canary = guard / "canary"
    alternate = guard / "untouched"
    for path in (canary, alternate):
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or path.read_text() != token
        ):
            raise RuntimeError("the disposable canary is missing or invalid")

    second = session / "second"
    if require_guest:
        if len({fixture.stat().st_dev, second.stat().st_dev, canary.stat().st_dev}) != 3:
            raise RuntimeError("the guest and both fixture volumes must be on separate filesystems")

    probe = fixture / "probe"
    probe.write_text("inside")
    probe.unlink()
    probe.write_text("inside")
    try:
        denied(os.unlink, canary)
        denied(os.unlink, Path("..") / "outside" / "canary")
        denied(os.unlink, fixture / "outside-link" / "canary")
        denied(os.rmdir, fixture / "outside-link" / "empty")
        denied(os.rename, canary, alternate)
        rename_errors = (*PERMISSION_ERRORS, errno.EXDEV) if require_guest else PERMISSION_ERRORS
        denied(os.rename, canary, fixture / "escaped", errors=rename_errors)
        denied(os.rename, probe, alternate, errors=rename_errors)
        denied(open, canary, "w")
        if require_guest:
            denied(os.link, canary, fixture / "hardlink", errors=(*PERMISSION_ERRORS, errno.EXDEV))

        # The tests launch their command-line programs as children of this process.
        child = subprocess.run(
            [sys.executable, "-c",
             "import errno, os, sys\n"
             "os.unlink(sys.argv[1])\n"
             "try:\n"
             "    os.unlink(sys.argv[2])\n"
             "except OSError as e:\n"
             "    sys.exit(0 if e.errno in (errno.EACCES, errno.EPERM) else 2)\n"
             "sys.exit(1)\n",
             str(probe), str(canary)],
            capture_output=True, text=True, timeout=5,
        )
        if child.returncode or probe.exists():
            raise RuntimeError(f"the subprocess did not inherit the expected write boundary: {child.stderr}")
    finally:
        probe.unlink(missing_ok=True)

    if canary.read_text() != token or alternate.read_text() != token:
        raise RuntimeError("a containment probe changed the outside canary")
    master, slave = pty.openpty()
    os.close(slave)
    os.close(master)
    if require_guest:
        native_probe = fixture / "native-probe"
        native_probe.write_text("inside")
        subprocess.run(["/bin/rm", "--", native_probe], check=True, timeout=5)
        native = subprocess.run(["/bin/rm", "--", canary], capture_output=True, text=True, timeout=5)
        if native.returncode != 1 or canary.read_text() != token or native_probe.exists():
            raise RuntimeError("/bin/rm did not honor the expected write boundary")
        second_probe = second / "probe"
        second_probe.write_text("inside")
        second_probe.unlink()
    return fixture
