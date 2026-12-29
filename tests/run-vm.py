#!/usr/bin/env python3
"""Run the destructive test suite in a fresh Tart macOS guest."""

import argparse
import io
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import uuid
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
IMAGE = "ghcr.io/cirruslabs/macos-tahoe-base@sha256:f747a1980f560701c3f91ea5559371df4d12d2ff78a4b0bf34ba2d48135bb51a"
ARTIFACTS = (
    "_cli.py", "_dumpster.py", "_media.py", "_picker.py", "install-shell", "migrate-legacy-dumpster", "saferemove",
    "saferecover",
    "safesnapshot", "safexpunge",
    "shell/aliases.fish", "shell/aliases.sh", "shell/aliases.tcsh", "shell/aliases.zsh",
    "tests/containment.py", "tests/fixture.sb", "tests/run-contained.py", "tests/test_cli.py",
)


def test_archive():
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name in ARTIFACTS:
            path = PROJECT / name
            if not path.is_file() or path.is_symlink() or path.resolve() != path:
                raise RuntimeError(f"expected a regular project file at {path}")
            archive.add(path, arcname=name, recursive=False)
        for alias, target in (("saferm", "saferemove"), ("safeexpunge", "safexpunge")):
            path = PROJECT / alias
            if not path.is_symlink() or os.readlink(path) != target:
                raise RuntimeError(f"expected {alias} to link to {target}")
            archive.add(path, arcname=alias, recursive=False)
    return stream.getvalue()


def discard_network_frames(endpoint, stop):
    endpoint.settimeout(0.25)
    while not stop.is_set():
        try:
            endpoint.recv(65536)
        except socket.timeout:
            continue
        except OSError:
            return


class Tart:
    def __init__(self, executable, scratch):
        self.executable = executable
        self.scratch = scratch
        self.environment = {
            **os.environ, "TART_HOME": str(scratch / "state"), "TART_NO_AUTO_PRUNE": "1",
        }

    def command(self, *args, **options):
        return subprocess.run([self.executable, *args], env=self.environment, check=True, **options)

    def guest(self, vm, *args, **options):
        return self.command("exec", vm, *args, **options)

    def wait_for_guest(self, vm, process):
        until = time.monotonic() + 180
        while time.monotonic() < until:
            if process.poll() is not None:
                raise RuntimeError("Tart exited before the guest started")
            try:
                self.guest(vm, "/usr/bin/true", timeout=8, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except subprocess.SubprocessError:
                time.sleep(2)
        raise RuntimeError("timed out waiting for the guest agent")

    def run_tests(self, vm, process):
        self.wait_for_guest(vm, process)
        version = self.guest(vm, "/usr/bin/sw_vers", text=True, capture_output=True, timeout=15)
        print(version.stdout.strip(), flush=True)
        directory = self.guest(
            vm, "/bin/sh", "-c",
            'umask 077; test "$(id -u)" != 0 && mkdir "$HOME/$1" && printf "%s\n" "$HOME/$1"',
            "saferm", vm, text=True, capture_output=True, timeout=15,
        ).stdout.strip()
        if not directory.startswith("/") or Path(directory).name != vm or "\n" in directory:
            raise RuntimeError("could not create a private directory in the guest")
        self.command("exec", "-i", vm, "/usr/bin/tar", "-xf", "-", "-C", directory,
                     input=test_archive(), timeout=30)
        self.guest(
            vm, "/bin/sh", "-c",
            'export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"; '
            'cd "$1" && exec python3 -B tests/run-contained.py',
            "saferm", directory, timeout=360,
        )

    def run(self, image):
        vm = f"saferm-vm-{uuid.uuid4().hex[:12]}"
        log_path = self.scratch / f"{vm}.log"
        print(f"Cloning a disposable guest from {image}", flush=True)
        process = None
        stop = threading.Event()
        cloned = False
        try:
            self.command("clone", image, vm)
            cloned = True
            # Virtual Ethernet terminates in this socketpair. The host discards
            # frames and never forwards them. The guest agent uses a separate vsock.
            host, guest = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
            with host, guest:
                drain = threading.Thread(target=discard_network_frames, args=(host, stop), daemon=True)
                drain.start()
                with log_path.open("x") as log:
                    process = subprocess.Popen(
                        [self.executable, "run", "--no-graphics", "--no-audio",
                         "--no-usb-accessories", "--no-clipboard", "--net-fd", str(guest.fileno()), vm],
                        env=self.environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                        pass_fds=(guest.fileno(),),
                    )
                    guest.close()
                    self.run_tests(vm, process)
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            raise RuntimeError(f"{error}\nVM log: {log_path}") from error
        finally:
            stop.set()
            if process is not None and process.poll() is None:
                try:
                    self.command("stop", vm, "--timeout", "10", timeout=20)
                    process.wait(timeout=10)
                except (OSError, subprocess.SubprocessError):
                    process.kill()
                    process.wait(timeout=10)
            if cloned:
                self.command("delete", vm, timeout=30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tart", type=Path, help="path to the Tart executable")
    parser.add_argument("--image", default=IMAGE, help="Tart image for a disposable macOS guest")
    options = parser.parse_args()
    scratch = PROJECT / "tmp" / "saferm-vm-tools"
    bundled = scratch / "release" / "tart.app" / "Contents" / "MacOS" / "tart"
    executable = options.tart or (bundled if bundled.is_file() else shutil.which("tart"))
    if not executable:
        parser.error("install Tart or supply its executable with --tart")

    try:
        state = scratch / "state"
        if scratch != scratch.resolve() or state != state.resolve():
            raise RuntimeError("the VM scratch directories must be real directories")
        scratch.mkdir(parents=True, exist_ok=True)
        Tart(Path(executable).resolve(strict=True), scratch).run(options.image)
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"VM tests: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
