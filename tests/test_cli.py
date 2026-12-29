import errno
import fcntl
import json
import os
import pty
import re
import select
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
import zlib
from pathlib import Path

from containment import PROJECT, verify_fixture


def solid_png(width, height, color):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    scanline = b"\0" + bytes(color) * width
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(scanline * height)) + chunk(b"IEND", b""))


@unittest.skipUnless(os.uname().sysname == "Darwin", "macOS rm compatibility")
class Commands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_root = verify_fixture()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=self.fixture_root)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.work = self.root / "work"
        self.work.mkdir()
        self.dumpster = self.root / "dumpster"
        self.env = {
            **os.environ,
            "SAFERM_DUMPSTER": str(self.dumpster),
            "PATH": f"{PROJECT}:{os.environ['PATH']}",
        }

    def command(self, program, *args, input="", cwd=None):
        return subprocess.run(
            [str(PROJECT / program), *args], cwd=cwd or self.work, env=self.env,
            input=input, capture_output=True, text=True, timeout=10,
        )

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)

    def fixture(self, base):
        base.mkdir(exist_ok=True)
        for name in ("file", "second", "-f"):
            (base / name).write_text(name)
        (base / "link").symlink_to("missing")
        (base / "linkdir").symlink_to("dir")
        (base / "dir").mkdir()
        (base / "dir" / "a").touch()
        (base / "dir" / "b").touch()
        (base / "empty").mkdir()

    # @proves s-8w3fm2
    # @proves s-k3sj7v
    # @proves s-q8x2mv
    # @proves s-6qr8jh
    # @proves s-t7p2mn
    # @proves s-j4km8q
    # {#it-by88io}
    def test_option_parity_with_native_rm(self):
        cases = (
            (("-f",), ""),
            (("missing", "file"), ""),
            (("-v", "--", "-f", "file"), ""),
            (("file", "-f"), ""),
            (("-f", "missing", "broken/"), ""),
            (("-v", "dir", "file"), ""),
            (("-dv", "dir", "empty", "link"), ""),
            (("-vf", "file/", "link/", "notfound/", "file"), ""),
            (("-rv", "linkdir/"), ""),
            (("-rv", "dir/"), ""),
            (("-rf", "file/", "notfound/subpath"), ""),
            (("-if", "file", "missing"), "n\n"),
            (("-fi", "file", "missing"), "n\n"),
            (("-If", "file", "second", "link", "empty"), "n\n"),
            (("-Ir", "dir", "file"), "n\n"),
            (("-Ir", "file"), "n\n"),
            (("-irv", "dir"), "y\nn\ny\ny\n"),
            (("-irv", "dir"), "n\n"),
            (("-P", "file"), ""),
            (("-W", "file", "missing"), ""),
            (("-Wr", "dir"), ""),
        )
        for index, (args, answers) in enumerate(cases):
            with self.subTest(args=args, answers=answers):
                native, safe = self.root / f"native{index}", self.root / f"safe{index}"
                self.fixture(native)
                self.fixture(safe)
                expected = self.command("/bin/rm", *args, input=answers, cwd=native)
                actual = self.command("saferemove", *args, input=answers, cwd=safe)
                self.assertEqual(
                    (actual.returncode, actual.stdout, actual.stderr.replace("saferemove: ", "rm: ")),
                    (expected.returncode, expected.stdout, expected.stderr),
                )
                self.assertEqual(
                    sorted(str(path.relative_to(safe)) for path in safe.rglob("*")),
                    sorted(str(path.relative_to(native)) for path in native.rglob("*")),
                )

    # @proves s-d7zm3q
    # @proves s-v2hk8z
    # @proves s-w6q2dx
    # {#it-1be3sj}
    def test_special_operands_filtered_before_any_removal(self):
        (self.work / "root-link").symlink_to("/")
        file = self.work / "file"
        file.write_text("ordinary operand")
        result = self.command("saferm", "-rf", "/", "////", ".", "dir/../", "root-link/", "file")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.splitlines(), [
            'saferm: "/" may not be removed',
            'saferm: "." and ".." may not be removed',
        ])
        self.assertTrue((self.work / "root-link").is_symlink())
        self.assertFalse(file.exists())
        self.assert_success(self.command("saferecover", "file"))
        self.assertEqual(file.read_text(), "ordinary operand")

    # @proves s-b8vs5z
    # @proves s-h7t4zk
    # {#it-jak0jg}
    def test_multiple_versions_and_noninteractive_replacement(self):
        foo, bar = self.work / "foo", self.work / "bar"
        foo.write_text("version 1")
        bar.write_text("bar")
        self.assert_success(self.command("saferm", "foo", "bar"))
        foo.write_text("version 2")
        self.assert_success(self.command("saferm", "foo"))
        result = self.command("saferecover", "*")
        self.assertEqual(result.returncode, 1)
        self.assertIn("multiple versions", result.stderr)
        self.assertFalse(foo.exists())
        self.assertEqual(bar.read_text(), "bar")

        listing = self.command("saferecover", "--list", "fo*")
        self.assert_success(listing)
        ids = [line.split()[0] for line in listing.stdout.splitlines()]
        self.assertEqual(len(set(ids)), 2)
        self.assertNotIn("created unknown", listing.stdout)
        self.assert_success(self.command("saferecover", "--id", ids[1][:10]))
        self.assertEqual(foo.read_text(), "version 1")
        ambiguous = self.command("saferecover", "foo")
        self.assertEqual(ambiguous.returncode, 1)
        self.assertIn("multiple versions", ambiguous.stderr)
        self.assertEqual(foo.read_text(), "version 1")
        replacement = self.command("saferecover", "--id", ids[0])
        self.assert_success(replacement)
        self.assertEqual(foo.read_text(), "version 2")
        saved_id = self.command("saferecover", "--list", "foo").stdout.split()[0]
        self.assertIn(saved_id, replacement.stdout)
        self.assert_success(self.command("saferecover", "--id", saved_id))
        self.assertEqual(foo.read_text(), "version 1")

    # @proves s-c8q4yx
    # {#it-ysc825}
    def test_failed_replacement_puts_current_file_back(self):
        foo = self.work / "foo"
        foo.write_text("history")
        self.assert_success(self.command("saferm", "foo"))
        foo.write_text("live version")
        script = """
import errno
import os
from pathlib import Path
from unittest.mock import patch

from modules.storage import _dumpster

dumpster = _dumpster.Dumpster()
[(entry, available)] = list(dumpster.read())
assert available
move = _dumpster.move_without_replacing

def fail_history_move(source, destination, expected=None):
    if source == entry.payload:
        raise OSError(errno.EACCES, 'forced restore failure')
    return move(source, destination, expected)

with patch.object(_dumpster, 'move_without_replacing', side_effect=fail_history_move):
    try:
        dumpster.restore(entry, current=os.lstat(entry.path))
    except OSError as error:
        assert error.errno == errno.EACCES
    else:
        raise AssertionError('restore should have failed')
assert Path(entry.path).read_text() == 'live version'
assert Path(entry.payload).read_text() == 'history'
assert list(dumpster.read()) == [(entry, True)]
"""
        self.assert_success(self.command(sys.executable, "-c", script, cwd=PROJECT))
        self.assertEqual(foo.read_text(), "live version")

    # @proves s-b8vs5z
    # @proves s-d9hm4v
    # {#it-vbo4n3}
    def test_directory_versions_have_separate_members(self):
        tree = self.work / "tree"
        tree.mkdir()
        (tree / "original").write_text("version 1")
        self.assert_success(self.command("saferm", "-r", "tree"))
        tree.mkdir()
        (tree / "different").write_text("version 2")
        self.assert_success(self.command("saferm", "-r", "tree"))
        listing = self.command("saferecover", "--list", "tree")
        ids = [line.split()[0] for line in listing.stdout.splitlines()]
        self.assertEqual(len(ids), 2)
        tree.mkdir()
        (tree / "live").write_text("keep directory")
        collision = self.command("saferecover", "--id", ids[1])
        self.assertEqual(collision.returncode, 1)
        self.assertIn("destination already exists", collision.stderr)
        self.assertEqual((tree / "live").read_text(), "keep directory")
        tree.rename(self.work / "kept")
        self.assert_success(self.command("saferecover", "--id", ids[1]))
        self.assertEqual([path.name for path in tree.iterdir()], ["original"])
        self.assertEqual((tree / "original").read_text(), "version 1")

    # @proves s-u7j4mv
    # {#it-hdzsht}
    def test_recursive_dir_inode_permissions_and_children_survive(self):
        tree = self.work / "tree"
        tree.mkdir(0o750)
        child = tree / "child"
        child.write_text("child")
        child.chmod(0o640)
        os.link(child, tree / "hardlink")
        (tree / "link").symlink_to("missing")
        (tree / "empty").mkdir()
        os.utime(tree, ns=(1_650_000_000_000_000_000, 1_650_000_000_000_000_000))
        before = tree.stat()
        self.assert_success(self.command("saferm", "-rx", "tree"))
        self.assertFalse(tree.exists())
        self.assert_success(self.command("saferecover", "tree"))
        after = tree.stat()
        self.assertEqual(after.st_ino, before.st_ino)
        self.assertEqual(after.st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(stat.S_IMODE(after.st_mode), 0o750)
        self.assertEqual(stat.S_IMODE(child.stat().st_mode), 0o640)
        self.assertEqual(child.stat().st_ino, (tree / "hardlink").stat().st_ino)
        self.assertEqual(os.readlink(tree / "link"), "missing")
        self.assertTrue((tree / "empty").is_dir())

    # @proves s-v6n2gq
    # {#it-53te8v}
    def test_partial_removal_can_be_recovered_within_live_directory(self):
        tree = self.work / "tree"
        tree.mkdir()
        (tree / "a").write_text("A")
        (tree / "b").write_text("B")
        result = self.command("saferm", "-ri", "tree", input="y\ny\nn\nn\n")
        self.assert_success(result)
        self.assertEqual(len(list(tree.iterdir())), 1)
        self.assert_success(self.command("saferecover", "tree/*"))
        self.assertEqual(sorted(path.name for path in tree.iterdir()), ["a", "b"])

    # @proves s-q8x2mv
    # @proves s-x5nk7q
    # {#it-b7rcmt}
    def test_empty_unreadable_directory_and_leading_dash(self):
        empty = self.work / "-empty"
        empty.mkdir(0o300)
        self.assert_success(self.command("saferm", "-d", "--", "-empty"))
        self.assert_success(self.command("saferecover", "--", "-empty"))
        self.assertEqual(stat.S_IMODE(empty.stat().st_mode), 0o300)
        empty.chmod(0o700)

    # @proves s-t3pv8r
    # {#it-094v43}
    def test_case_and_literal_name_are_preserved(self):
        file = self.work / "Test [1]\nVersion"
        file.write_text("keep")
        spelling = file.name.lower() if (self.work / file.name.lower()).exists() else file.name
        self.assert_success(self.command("saferm", spelling))
        self.assert_success(self.command("saferecover", "--literal", file.name))
        self.assertEqual(file.read_text(), "keep")

    # @proves s-b8vs5z
    # {#it-gkeh10}
    def test_concurrent_commands_do_not_replace_each_others_payload(self):
        children = []
        for name in ("one", "two"):
            path = self.work / name
            path.mkdir()
            (path / "foo").write_text(name)
            children.append(subprocess.Popen(
                [PROJECT / "saferm", "foo"], cwd=path, env=self.env, stderr=subprocess.PIPE,
            ))
        for process in children:
            _, error = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, error)
        listing = self.command("saferecover", "--list", "--anywhere", "foo")
        self.assert_success(listing)
        self.assertEqual(len(listing.stdout.splitlines()), 2)
        self.assert_success(self.command("saferecover", "--anywhere", "foo"))
        for name in ("one", "two"):
            self.assertEqual((self.work / name / "foo").read_text(), name)

    # @proves s-m3hz5b
    # {#it-r9dmg6}
    def test_store_error_does_not_remove_source(self):
        (self.work / "file").write_text("keep")
        self.dumpster.mkdir(0o755)
        result = self.command("saferm", "-f", "file")
        self.assertEqual(result.returncode, 1)
        self.assertIn("private directory", result.stderr)
        self.assertEqual((self.work / "file").read_text(), "keep")

    # @proves s-z5fm3c
    # {#it-jhaa8p}
    def test_cross_volume_payload_and_recovery(self):
        second = self.fixture_root.parent / "second"
        with tempfile.TemporaryDirectory(dir=second) as folder:
            path = Path(folder) / "external"
            path.write_text("on the second volume")
            self.assert_success(self.command("saferm", "external", cwd=path.parent))
            self.assertFalse(path.exists())
            directory = second / f".saferm-{os.geteuid()}"
            self.assertEqual(len(list(directory.iterdir())), 1)
            self.assert_success(self.command("saferecover", "external", cwd=path.parent))
            self.assertEqual(path.read_text(), "on the second volume")
            self.assertEqual(list(directory.iterdir()), [])

    # @proves s-y7md6c
    # {#it-zkm0xo}
    def test_recovery_refuses_a_replaced_parent_symlink(self):
        parent = self.work / "target"
        parent.mkdir()
        (parent / "file").write_text("keep")
        self.assert_success(self.command("saferm", "target/file"))
        parent.rmdir()
        survivor = self.work / "survivor"
        survivor.mkdir()
        parent.symlink_to(survivor)
        listing = self.command("saferecover", "--list", "--anywhere", "file")
        self.assert_success(listing)
        result = self.command("saferecover", "--id", listing.stdout.split()[0])
        self.assertEqual(result.returncode, 1)
        self.assertFalse((survivor / "file").exists())

    # @proves s-f3tn7p
    # @proves s-w7cd4r
    # @proves s-k6qs3x
    # {#it-obs9so}
    def test_expunge_checks_payload_identity_and_never_follows_stored_symlinks(self):
        survivor = self.work / "survivor"
        survivor.mkdir()
        (survivor / "keep").write_text("live file")
        script = """
import errno
import os
import sys
import uuid
from pathlib import Path
from modules.storage._dumpster import Dumpster, identity

source, original, survivor = map(Path, sys.argv[1:])
dumpster = Dumpster()
entry = dumpster.archive(str(source), source.lstat(), uuid.uuid4().hex,
                         str(source), original=str(original))
assert entry.external == (source.parent.stat().st_dev != dumpster.root.stat().st_dev)
payload = Path(entry.payload)
expected = identity(payload.lstat())
try:
    dumpster.expunge(entry, (expected[0], -1, expected[2]))
except OSError as error:
    assert error.errno == errno.EBUSY
else:
    raise AssertionError("expunge accepted a different payload identity")
assert (payload / "nested" / "old").read_text() == "archive"
try:
    dumpster.expunge(entry, expected)
except OSError as error:
    assert error.errno == errno.ENOTEMPTY
else:
    raise AssertionError("expunge recursively removed an archive without permission")
dumpster.expunge(entry, expected, recursive=True)
assert not os.path.lexists(payload)
assert not list(dumpster.read())
assert (survivor / "keep").read_text() == "live file"
"""
        second = self.fixture_root.parent / "second"
        for volume in (self.work, second):
            with self.subTest(volume=volume), tempfile.TemporaryDirectory(dir=volume) as folder:
                source = Path(folder) / "tree"
                (source / "nested").mkdir(parents=True)
                (source / "nested" / "old").write_text("archive")
                (source / "link").symlink_to(survivor, target_is_directory=True)
                self.assert_success(self.command(
                    sys.executable, "-c", script, str(source), str(self.work / "original"),
                    str(survivor), cwd=PROJECT,
                ))

    # @proves s-d3mv7k
    # {#it-rnwzic}
    def test_both_shells_pass_unquoted_recovery_patterns(self):
        for shell, aliases in (("/bin/zsh", "zsh"), ("/bin/tcsh", "tcsh")):
            with self.subTest(shell=shell):
                original = self.work / "foo"
                original.write_text("keep")
                (self.work / "foreign").touch()
                (self.work / "discard").touch()
                script = (
                    f'source "{PROJECT}/shell/aliases.{aliases}"\n'
                    'rm foo\nundel fo*\nrm foo\nunrm *\ndelete discard\n'
                )
                result = self.command(shell, "-f", input=script)
                self.assert_success(result)
                self.assertEqual(result.stderr, "")
                self.assertEqual(original.read_text(), "keep")
                self.assertFalse((self.work / "discard").exists())
                self.assertEqual(self.command("saferecover", "--list").returncode, 1)

    # @proves s-d9xr4q
    # @proves s-v7pk2m
    # @proves s-j5gn8c
    # @proves s-p6wq9r
    # @proves s-m2nv8k
    # @proves s-x7tf4v
    # {#it-10iwk4}
    def test_shell_installer_preserves_startup_file_and_is_idempotent(self):
        home = self.root / "shell-home"
        config = home / "zsh-config"
        config.mkdir(parents=True)
        dotfiles = home / "dotfiles"
        dotfiles.mkdir()
        target = dotfiles / "zshrc"
        original = b"# Keep these settings\nexport MY_SETTING=kept\n"
        target.write_bytes(original)
        target.chmod(0o640)
        link = config / ".zshrc"
        link.symlink_to(target)
        env = {**self.env, "HOME": str(home), "ZDOTDIR": str(config), "SHELL": "/bin/zsh"}

        def setup(*args):
            return subprocess.run(
                [PROJECT / "install-shell", *args], env=env, cwd=self.work,
                capture_output=True, text=True, timeout=10,
            )

        backup = dotfiles / "zshrc.saferm.bak"
        preview = setup("--dry-run")
        self.assert_success(preview)
        self.assertIn(f"Would update {link}", preview.stdout)
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse(backup.exists())
        self.assert_success(setup("--apply"))
        installed = target.read_bytes()
        self.assertTrue(installed.startswith(original))
        self.assertIn(b"alias expunge='noglob safexpunge'", installed)
        self.assertTrue(link.is_symlink())
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)

        repeated = setup("--apply", "--shell", "zsh")
        self.assert_success(repeated)
        self.assertIn("Already configured", repeated.stdout)
        self.assertEqual(target.read_bytes(), installed)

    # @proves s-q6fs2k
    # @proves s-p8wb4t
    # @proves s-j5cs8v
    # {#it-hvilyx}
    def test_snapshot_alias_leaves_independent_recoverable_copies(self):
        original = self.work / "foo"
        original.write_text("archived content")
        inode = original.stat().st_ino
        for shell, aliases in (("/bin/zsh", "zsh"), ("/bin/tcsh", "tcsh")):
            with self.subTest(shell=shell):
                result = self.command(shell, "-f", input=f'source "{PROJECT}/shell/aliases.{aliases}"\nss foo\n')
                self.assert_success(result)
                self.assertIn("snapshotted 'foo' as", result.stdout)
                self.assertEqual(original.stat().st_ino, inode)
        listing = self.command("saferecover", "--list", "foo")
        self.assert_success(listing)
        ids = [entry.split()[0] for entry in listing.stdout.splitlines()]
        self.assertEqual(len(set(ids)), 2)
        original.write_text("live content")
        self.assert_success(self.command("saferecover", "--id", ids[0]))
        self.assertEqual(original.read_text(), "archived content")
        self.assertNotEqual(original.stat().st_ino, inode)
        self.assertIn("snapshotted", self.command("saferecover", "--list", "foo").stdout)

        link = self.work / "link"
        link.symlink_to("missing")
        self.assert_success(self.command("safesnapshot", "link"))
        link.unlink()
        self.assert_success(self.command("saferecover", "link"))
        self.assertEqual(os.readlink(link), "missing")
        self.assertEqual(self.command("safesnapshot", ".").returncode, 1)

    def open_picker(self, *args, program="saferecover", background=None, colorfgbg="", columns=110):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 25, columns, 0, 0))
        screen = subprocess.Popen(
            [PROJECT / program, *args], cwd=self.work,
            env={**self.env, "TERM": "xterm-256color", "COLORTERM": "truecolor", "COLORFGBG": colorfgbg},
            stdin=slave, stdout=slave, stderr=slave,
        )
        os.close(slave)
        def stop_screen():
            if screen.poll() is None:
                screen.kill()
                screen.wait(timeout=5)

        self.addCleanup(stop_screen)

        def wait_for(*needles):
            output = b""
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not all(needle in output for needle in needles):
                readable, _, _ = select.select([master], [], [], 0.2)
                if readable:
                    try:
                        output += os.read(master, 16_384)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        break
            for needle in needles:
                self.assertIn(needle, output)
            return output

        if background is not None:
            wait_for(b"\x1b]11;?\x1b\\")
            os.write(master, background)
        return screen, master, wait_for

    # @proves s-pi7chk
    # {#it-mfl4cp}
    def test_terminal_expunge_patterns_check_matching_versions(self):
        (self.work / "nested").mkdir()
        for name, content in (
            ("ahead", "Other archive"), ("draft-one", "Old draft"),
            ("draft-one", "Newest draft"), ("nested/draft-two", "Nested draft"),
            ("nested/draft-three", "Out of scope"),
        ):
            (self.work / name).write_text(content)
            self.assert_success(self.command("saferm", name))

        screen, master, wait_for = self.open_picker(
            "draft*", str(self.work / "nested/draft-two"), program="safexpunge",
        )
        output = wait_for(b"3 marked", b"[x] draft-one", b"[x] nested/draft-two", b"Newest draft", b"q cancel")
        self.assertNotIn(b"ahead", output)
        self.assertNotIn(b"draft-three", output)
        os.write(master, b" \r")
        wait_for(b"Confirm permanent expunge", b"type '2'")
        os.write(master, b"q")
        wait_for(b"q cancel")
        os.write(master, b"q")
        wait_for(b"\x1b[?1049l")
        self.assertEqual(screen.wait(timeout=5), 0)
        listing = self.command("saferecover", "--list", "--anywhere")
        self.assert_success(listing)
        self.assertEqual(len(listing.stdout.splitlines()), 5)

    # @proves s-h3xb8q
    # {#it-9cjx60}
    def test_expunge_aliases_preserve_unquoted_globs(self):
        for shell, aliases in (("/bin/zsh", "zsh"), ("/bin/tcsh", "tcsh")):
            with self.subTest(shell=shell):
                # A noninteractive invocation should reach safexpunge with the
                # pattern intact instead of failing glob expansion in the shell.
                script = f'source "{PROJECT}/shell/aliases.{aliases}"\nexpunge missing*\n'
                result = self.command(shell, "-f", input=script)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("safexpunge: error: an interactive terminal is required", result.stderr)

    # @proves s-m8gx3r
    # @proves s-u4cp6n
    # @proves s-g9vn2x
    # {#it-87q8ks}
    def test_help_and_errors_use_the_invoked_name(self):
        for command, operands in (
            ("saferemove", ("missing",)), ("saferecover", ("missing",)),
            ("safesnapshot", ("missing",)), ("safexpunge", ("--all",)),
            ("migrate-legacy-dumpster", ("--from", "missing")),
        ):
            with self.subTest(command=command):
                link = self.work / f"my-{command}"
                link.symlink_to(PROJECT / command)
                result = self.command(link, "--help")
                self.assert_success(result)
                self.assertTrue(result.stdout.startswith(f"usage: {link.name} "))
                self.assertIn(f"See man {command} for details.", result.stdout)
                error = self.command(link, *operands)
                self.assertNotEqual(error.returncode, 0)
                self.assertTrue(any(line.startswith(f"{link.name}: ")
                                    for line in error.stderr.splitlines()), error.stderr)
        self.assertFalse(self.dumpster.exists())

    # @proves s-n6kw4r
    # @proves s-f2vp7m
    # @proves s-p8zn4k
    # {#it-0pqqyk}
    def test_expunge_recursive_scope_and_directory_flags(self):
        tree = self.work / "tree"
        tree.mkdir()
        child = tree / "child"
        child.write_text("Unrelated older removal")
        self.assert_success(self.command("saferemove", "tree/child"))
        child.write_text("Removed with tree")
        self.assert_success(self.command("saferemove", "-r", "tree"))

        screen, master, wait_for = self.open_picker("-Rx", "tree", program="safexpunge")
        wait_for(b"2 marked", b"[x] tree/", b"[x] tree/child", b"q cancel")
        os.write(master, b"q")
        wait_for(b"\x1b[?1049l")
        self.assertEqual(screen.wait(timeout=5), 0)

        screen, master, wait_for = self.open_picker("-d", "tree", program="safexpunge")
        wait_for(b"0 marked", b"Nonempty directory requires -r", b"q cancel")
        os.write(master, b"q")
        wait_for(b"\x1b[?1049l")
        self.assertEqual(screen.wait(timeout=5), 1)

        (self.work / "empty").mkdir()
        self.assert_success(self.command("saferemove", "-d", "empty"))
        screen, master, wait_for = self.open_picker("-d", "empty", program="safexpunge")
        wait_for(b"1 marked", b"[x] empty/", b"q cancel")
        os.write(master, b"q")
        wait_for(b"\x1b[?1049l")
        self.assertEqual(screen.wait(timeout=5), 0)

    # @proves s-y5mc3q
    # @proves s-b6xt9m
    # @proves s-c8jr2w
    # @proves s-r4vn7k
    # {#it-b7f3ol}
    def test_expunge_force_and_interactive_flags_override_each_other(self):
        (self.work / "draft").write_text("Archive")
        self.assert_success(self.command("saferemove", "draft"))
        for flags, count, status in (("-if", b"1 marked", 0), ("-fi", b"0 marked", 1)):
            with self.subTest(flags=flags):
                screen, master, wait_for = self.open_picker(flags, "draft", "missing", program="safexpunge")
                wait_for(count, b"q cancel")
                os.write(master, b"q")
                if status == 1:
                    wait_for(b"'missing': no matching archived entries")
                else:
                    wait_for(b"\x1b[?1049l")
                self.assertEqual(screen.wait(timeout=5), status)

    # @proves s-pi4cnt
    # {#it-0bu23r}
    def test_terminal_expunge_only_deletes_reviewed_entries_after_exact_count(self):
        path = self.work / "foo"
        ids = []
        for content in ("EARLY_ARCHIVE", "LATEST_ARCHIVE"):
            path.write_text(f"common line\nstatus: {content}\n")
            result = self.command("safesnapshot", "foo")
            self.assert_success(result)
            ids.append(result.stdout.split()[-1])
        live = "common line\nstatus: LIVE_CASE\n"
        path.write_text(live)
        live_inode = path.stat().st_ino
        (self.work / "zmissing").write_text("MISSING_ARCHIVE\n")
        self.assert_success(self.command("saferm", "zmissing"))
        self.assertEqual(self.command("safexpunge", "--all").returncode, 2)

        screen, master, wait_for = self.open_picker(
            "-fvI", "--all", program="safexpunge", columns=220, background=b"\x1b]11;rgb:ffff/ffff/ffff\x1b\\",
        )
        pink = b"\x1b[38;2;0;0;0;48;2;255;170;170m"
        red = b"\x1b[38;2;255;255;255;48;2;255;0;0m"
        wait_for(b"0 marked", b"q cancel", b"LIVE_CASE", b"LATEST_ARCHIVE",
                 pink + "› [ ]".encode(), pink + b" snapshot")
        os.write(master, b" ")
        wait_for(pink + "› [x]".encode())
        os.write(master, b"\x1bOB")
        wait_for(b"LIVE_CASE", b"EARLY_ARCHIVE", red + b"  [x]")
        os.write(master, b"\x1bOB")
        wait_for(b"Archived preview", b"MISSING_ARCHIVE")
        os.write(master, b" \r")
        wait_for(b"Confirm permanent expunge", b"zmissing", b"type '2'")
        os.write(master, b"1\r")
        wait_for(b"Count did not match")
        for entry_id in ids:
            self.assert_success(self.command("saferecover", "--list", "--id", entry_id))

        os.write(master, b"\x1b")
        wait_for(b"q cancel")
        os.write(master, b" \r")
        wait_for(b"Confirm permanent expunge", b"type '1'")
        os.write(master, b"1\r")
        wait_for(b"expunged '", ids[1].encode(), b"Expunged 1 of 1 marked entries.")
        self.assertEqual(screen.wait(timeout=5), 0)
        self.assertEqual(path.read_text(), live)
        self.assertEqual(path.stat().st_ino, live_inode)
        self.assert_success(self.command("saferecover", "--list", "--id", ids[0]))
        self.assertEqual(self.command("saferecover", "--list", "--id", ids[1]).returncode, 1)
        self.assert_success(self.command("saferecover", "--list", "zmissing"))

    # @proves s-pi3rel
    # @proves s-pi8mdl
    # @proves s-pi5scr
    # {#it-q6bxbd}
    def test_expunge_modal_centers_red_confirmation_and_scrolls_relative_paths(self):
        (self.work / "first").mkdir()
        (self.work / "second").mkdir()
        names = ["first/foo", *(f"second/draft-{i:02d}" for i in range(7)), "second/z-final"]
        for name in names:
            (self.work / name).touch()
        self.assert_success(self.command("saferemove", *names))
        (self.work / "first/foo").touch()
        self.assert_success(self.command("saferemove", "first/foo"))

        columns = 150
        screen, master, wait_for = self.open_picker(
            "first/*", "second/*", program="safexpunge", columns=columns,
            background=b"\x1b]11;rgb:00/00/00\x07",
        )
        root = (str(self.work.resolve()) + "/").encode()
        pink = b"\x1b[38;2;0;0;0;48;2;255;170;170m"
        red = b"\x1b[38;2;255;255;255;48;2;255;0;0m"
        initial = wait_for(b"From " + root, b"[x] first/foo", b"[x] second/draft-00", b"10 marked", pink)
        self.assertNotIn(b"'foo'", initial)
        os.write(master, b"\r")
        output = wait_for(
            b"Confirm permanent expunge", b"From ", b"first/foo", b"second/draft-00",
            b"\x1b[38;5;244m", red + b" There are 10 files", b"type '10'", b"Enter confirm",
        )
        prompt_position = re.search(rb"\x1b\[(\d+);(\d+)H" + re.escape(red) + b" There are 10 files", output)
        self.assertIsNotNone(prompt_position)
        self.assertEqual(int(prompt_position[2]), (columns - 74) // 2 + 2)
        self.assertEqual(int(prompt_position[1]), 16)
        self.assertNotIn(b"z-final", output)
        os.write(master, b"\x1b[6~")
        wait_for(b"z-final")
        os.write(master, b"\x1b")
        wait_for(b"q cancel", pink)
        os.write(master, b"q")
        wait_for(b"\x1b[?1049l")
        self.assertEqual(screen.wait(timeout=5), 0)
        listing = self.command("saferecover", "--list", "--anywhere")
        self.assert_success(listing)
        self.assertEqual(len(listing.stdout.splitlines()), 10)

    # @proves s-pi6mrk
    # @proves s-pi8dif
    # {#it-qnjuws}
    def test_terminal_picker_unified_diff_and_space_to_mark(self):
        path = self.work / "foo"
        for content in ("earlier_alpha!", "ZULU42LATEST"):
            path.write_text(f"shared line\nstatus: {content}\n")
            self.assert_success(self.command("saferm", "foo"))
        path.write_text("shared line\nstatus: LIVE_current77\n")

        screen, master, wait_for = self.open_picker(
            "foo", background=b"\x1b]11;rgb:ffff/ffff/ffff\x1b\\", colorfgbg="15;0",
        )
        initial = wait_for(
            b"Enter restore", b"Current Version", b"Version #1 (marked)",
            "━━▶".encode(), b"shared line", b"LIVE_current77", b"\x1b[48;5;24m",
        )
        self.assertNotIn(b"Diff #", initial)
        self.assertNotIn(b"\x1b[48;5;224m", initial)
        os.write(master, b"\x1bOB")
        removed = b"\x1b[38;2;32;35;40;48;2;247;208;204m"
        added = b"\x1b[38;2;32;35;40;48;2;186;236;191m"
        comparison = wait_for(
            b"Diff #1", b"shared line", b"\x1b[38;2;91;99;109;48;2;225;243;254m@@",
            b"\x1b[38;2;91;99;109;48;2;191;226;252m" + "  ▼".encode(),
            b"\x1b[38;2;32;35;40;48;2;252;236;234m-status:", removed + b"  2    ",
            removed + b"LIVE_current77", b"\x1b[38;2;32;35;40;48;2;224;250;227m+status:",
            added + b"     2 ", added + b"ZULU42LATEST",
        )
        self.assertNotIn("│".encode(), comparison)
        os.write(master, b" ")
        wait_for(b"Version #2", "━━▶".encode(), b"ZULU42LATEST")
        os.write(master, b"\x1bOB")
        wait_for(b"Diff #2", removed + b"ZULU42LATEST", added + b"earlier_alpha!")
        os.write(master, b"\r")
        wait_for(b"restored ")
        self.assertEqual(screen.wait(timeout=5), 0)
        self.assertEqual(path.read_text(), "shared line\nstatus: earlier_alpha!\n")
        saved_id = self.command("saferecover", "--list", "foo").stdout.split()[0]
        self.assert_success(self.command("saferecover", "--id", saved_id))
        self.assertEqual(path.read_text(), "shared line\nstatus: LIVE_current77\n")

        self.assert_success(self.command("saferm", "foo"))
        screen, master, wait_for = self.open_picker("foo")
        wait_for(b"Version #1 (marked)", "━━▶".encode(), b"LIVE_current77", b"q skip")
        os.write(master, b"q")
        wait_for(b"\x1b[?1049l")
        self.assertEqual(screen.wait(timeout=5), 0)
        self.assertFalse(path.exists())

    # @proves s-pi4img
    # @proves s-pi4mod
    # {#it-2w1mw0}
    def test_both_pickers_render_images_and_switch_diff_scale_and_mode(self):
        path = self.work / "example.png"
        path.write_bytes(solid_png(4, 4, (100, 120, 150)))
        self.assert_success(self.command("saferemove", path.name))
        path.write_bytes(solid_png(8, 4, (20, 40, 60)))
        for command, skip in (("saferecover", b"q skip"), ("safexpunge", b"q cancel")):
            with self.subTest(command=command):
                screen, master, wait_for = self.open_picker(
                    path.name, program=command, background=b"\x1b]11;rgb:00/00/00\x07",
                )
                if command == "saferecover":
                    wait_for(b"Image", "8 × 4".encode(), skip, b"\x1b[38;2;20;40;60;48;2;20;40;60m")
                    os.write(master, b"\x1bOB")
                wait_for(b"Image diff a", b"scale 0.5", b"\x1b[38;2;167;167;172;48;2;167;167;172m",
                         b"\x1b[38;2;117;107;97;48;2;117;107;97m")
                os.write(master, b"\t\x1bOA")
                wait_for(b"mode", b"\x1b[38;2;207;207;217;48;2;207;207;217m")
                os.write(master, b"\x1bOC")
                wait_for(b"\x1b[38;2;160;160;180;48;2;160;160;180m")
                os.write(master, b"\x1bOB")
                wait_for(b"\x1b[38;2;80;80;90;48;2;80;80;90m")
                os.write(master, b"q")
                wait_for(b"\x1b[?1049l")
                self.assertEqual(screen.wait(timeout=5), 0)

    # @proves s-pi7pig
    # @proves s-pi7pik
    # {#it-vk01mq}
    def test_identical_images_render_uniform_diff_at_every_scale(self):
        script = """
from modules.picker._media import ImageComparison, Raster

rgba = bytes((255, 72, 45, 255, 4, 23, 99, 255, 51, 161, 52, 255, 42, 49, 17, 255))
comparison = ImageComparison(Raster(2, 2, 2, 2, rgba), Raster(2, 2, 2, 2, rgba))
for exponent in range(-8, 9):
    scale = 2 ** exponent
    assert comparison.pixels(2, 2, scale, False) == (2, 2, bytes([127]) * 12), scale
    assert comparison.pixels(2, 2, scale, True) == (2, 2, bytes(12)), scale
"""
        self.assert_success(self.command(sys.executable, "-c", script, cwd=PROJECT))

    # @proves s-pi9bin
    # {#it-s6o6p1}
    def test_binary_comparison_shows_focused_size_and_signed_difference(self):
        path = self.work / "data.bin"
        path.write_bytes(b"\0" * 1234)
        self.assert_success(self.command("saferemove", path.name))
        path.write_bytes(b"\0" * 1000)
        for command in ("saferecover", "safexpunge"):
            with self.subTest(command=command):
                screen, master, wait_for = self.open_picker(path.name, program=command)
                if command == "saferecover":
                    wait_for(b"Size: 1,000 bytes", b"q skip")
                    os.write(master, b"\x1bOB")
                    wait_for(b"Live: 1,000 bytes", b"Difference: +234 bytes")
                else:
                    wait_for(b"Size: 1,234 bytes", b"Live: 1,000 bytes", b"Difference: +234 bytes")
                os.write(master, b"q")
                wait_for(b"\x1b[?1049l")
                self.assertEqual(screen.wait(timeout=5), 0)

    # @proves s-pi4opn
    # {#it-bcnmgp}
    def test_open_archive_passes_a_read_only_copy_to_the_associated_app(self):
        path = self.work / "archive.png"
        path.write_bytes(solid_png(1, 1, (1, 2, 3)))
        survivor = self.work / "survivor.png"
        os.link(path, survivor)
        self.assert_success(self.command("saferemove", path.name))
        script = """
import os
import stat
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
from modules.picker import _media, _picker
from modules.storage._dumpster import Dumpster

entry, available = next(Dumpster().read())
payload = Path(entry.payload)
original_mode = payload.stat().st_mode
received = []
_picker.launch_associated = received.append
assert _picker.open_version(entry, available) == "Opening read-only copy"
opened, = received
assert opened.name == "archive.png"
assert opened.read_bytes() == payload.read_bytes()
assert stat.S_IMODE(opened.stat().st_mode) == stat.S_IRUSR
assert not os.path.samefile(opened, payload)
try:
    opened.write_bytes(b"changed")
except PermissionError:
    pass
else:
    raise AssertionError("the viewer's copy accepted a write")
assert payload.stat().st_mode == original_mode
assert os.path.samefile(payload, "survivor.png")
with patch.object(_media.sys, "platform", "linux"), patch.object(_media.subprocess, "Popen") as launch:
    _media.launch_associated(opened)
    assert launch.call_args.args == (["xdg-open", str(opened)],)
with patch.object(_media.sys, "platform", "win32"), patch.object(_media.os, "startfile", create=True) as launch:
    _media.launch_associated(opened)
    launch.assert_called_once_with(str(opened))
opened.unlink()
opened.parent.rmdir()
"""
        self.assert_success(self.command(sys.executable, "-c", script, str(PROJECT), cwd=self.work))

    # @proves s-pi6drk
    # {#it-779yhu}
    def test_terminal_picker_uses_saturated_colors_on_dark_background(self):
        path = self.work / "foo"
        path.write_text("status: retired\n")
        self.assert_success(self.command("saferm", "foo"))
        path.write_text("status: active\n")

        dark_background = b"\x1b]11;rgb:1919/1717/2323\x07"
        for background, fallback in ((dark_background, "0;15"), (None, "15;0")):
            with self.subTest(terminal_replies=background is not None):
                screen, master, wait_for = self.open_picker("foo", background=background, colorfgbg=fallback)
                wait_for(b"Version #1 (marked)", b"q skip")
                os.write(master, b"\x1bOB")
                wait_for(
                    b"\x1b[38;2;197;230;255;48;2;24;57;83m@@",
                    b"\x1b[38;2;255;224;229;48;2;81;34;50m-status:",
                    b"\x1b[38;2;255;224;229;48;2;143;48;68mactive",
                    b"\x1b[38;2;219;255;229;48;2;21;61;36m+status:",
                    b"\x1b[38;2;219;255;229;48;2;36;107;60mretired",
                )
                os.write(master, b"q")
                wait_for(b"\x1b[?1049l")
                self.assertEqual(screen.wait(timeout=5), 0)

    # @proves s-pi5fcs
    # {#it-s1l1zk}
    def test_terminal_picker_focus_folds_and_reaches_late_changes(self):
        path = self.work / "foo"
        gap = "".join("SCROLL_visible_later_17\n" if i == 17 else f"unchanged gap line {i:03}\n"
                      for i in range(60))
        old = "".join(f"old {i:03} {'a' * 90}\n" for i in range(190))
        new = "".join(f"new {i:03} {'b' * 90}\n" for i in range(190))
        archived = old + gap + "archived " + "x" * 120 + " END_ARCHIVED\n"
        live = new + gap + "live " + "x" * 120 + " END_LIVE\n"
        path.write_text(archived)
        self.assert_success(self.command("saferm", "foo"))
        path.write_text(live)

        screen, master, wait_for = self.open_picker("foo", background=b"\x1b]11;rgb:ff/ff/ff\x07")
        wait_for("┏━ Versions".encode(), b"Enter restore")
        os.write(master, b"\x1bOC")
        wait_for(b"Diff #1", b"@@ -1")
        os.write(master, b"\t")
        wait_for("┏━ Diff".encode(), b"/Enter fold")

        accent = b"\x1b[38;2;91;99;109;48;2;191;226;252m"
        os.write(master, b" ")
        wait_for(accent + "› ▶".encode(), b"54 unchanged lines")
        os.write(master, b"\x1bOC")
        wait_for(accent + "› ▶".encode() + b"    ", b"54 unchanged lines")
        os.write(master, b"\r")
        wait_for(accent + "› ▼".encode(), b"unchanged gap line 003")
        os.write(master, b"\x1bOB")
        wait_for(b"SCROLL_visible_later_17")
        self.assertEqual(path.read_text(), live)

        os.write(master, b"\x1bOC")
        wait_for(b"END_ARCHIVED", b"END_LIVE")
        os.write(master, b"\x1bOD\x1bOD")
        wait_for(accent + "› ▶".encode())
        os.write(master, b"\t")
        wait_for("┏━ Versions".encode(), b"Enter restore")
        os.write(master, b"\r")
        wait_for(b"restored ")
        self.assertEqual(screen.wait(timeout=5), 0)
        self.assertEqual(path.read_text(), archived)

    # @proves s-pi5tim
    # {#it-zn7yxd}
    def test_picker_dates_move_below_list_on_narrow_terminals(self):
        path = self.work / "foo"
        for text in ("first version", "second version"):
            path.write_text(text)
            self.assert_success(self.command("saferm", "foo"))
        records = [(file, json.loads(file.read_text())) for file in
                   (self.dumpster / "entries").glob("*/record.json")]
        records.sort(key=lambda record: record[1]["removed_ns"], reverse=True)
        now = time.time_ns()
        for (file, record), hours in zip(records, (7.9, 11.2), strict=True):
            record["removed_ns"] = now - int(hours * 3600 * 1_000_000_000)
            file.write_text(json.dumps(record))
        first, second = b"Removed   7.9 hours   ago", b"Removed  11.2 hours   ago"
        removed = b"removed    7.9 hours   ago ("

        for columns, side_by_side in ((155, True), (60, False)):
            with self.subTest(columns=columns):
                screen, master, wait_for = self.open_picker("foo", columns=columns)
                output = wait_for(first, second, removed, b"modified ", b"created ", b"q skip")
                self.assertLess(output.index(first), output.index(removed))
                self.assertEqual(output.index(removed) < output.index(second), side_by_side)
                self.assertLess(output.index(removed), output.index(b"modified "))
                self.assertLess(output.index(b"modified "), output.index(b"created "))
                for _, record in records:
                    self.assertNotIn(record["id"][:10].encode(), output)
                for label in (removed, b"modified ", b"created "):
                    changes = re.findall(rb"\x1b\[(?:48;5;(\d+)|39;49|49|0?)m", output[:output.index(label)])
                    self.assertEqual(changes[-1], b"24")
                os.write(master, b"q")
                wait_for(b"\x1b[?1049l")
                self.assertEqual(screen.wait(timeout=5), 0)

    # @proves s-pi3age
    # {#it-yi0f8z}
    def test_picker_dates_use_padded_ages_and_full_local_dates(self):
        script = """
import datetime as dt
import os
import runpy
import time

os.environ['TZ'] = 'UTC'
time.tzset()
functions = runpy.run_path('modules/picker/_picker.py')
format_date, elapsed = functions['picker_timestamp'], functions['elapsed']
now = dt.datetime(2026, 1, 9, 12, tzinfo=dt.timezone.utc)
for offset, expected in (
    (dt.timedelta(hours=2.5), '  2.5 hours   ago (2026-01-09  9:30:00 AM)'),
    (dt.timedelta(days=2.5), '  2.5 days    ago (2026-01-07 12:00:00 AM)'),
    (dt.timedelta(days=11), ' 11.0 days    ago (2025-12-29 12:00:00 PM)'),
):
    stamp = int((now - offset).timestamp()) * 1_000_000_000
    assert format_date(stamp, now) == expected, format_date(stamp, now)
assert format_date(None, now) == 'unknown'
assert elapsed(2.5 * 86400 * (365.25 / 12)) == '  2.5 months  ago'
assert elapsed(2.5 * 86400 * 365.25) == '  2.5 years   ago'
assert elapsed(-3600) == '  1.0 hour    away'
assert elapsed(0.5) == 'just now'
"""
        self.assert_success(self.command(sys.executable, "-c", script, cwd=PROJECT))

    # @proves s-pi2hlg
    # @proves s-pi2ins
    # {#it-zthf8a}
    def test_picker_highlight_connects_to_the_moving_details_panel(self):
        script = """
import curses
import runpy
import time
from types import SimpleNamespace

functions = runpy.run_path('modules/picker/_picker.py')
pick_screen = functions['pick_screen']
comparison = functions['Comparison']([functions['PreviewSection']()])
highlight = 42
pick_screen.__globals__.update(
    picker_colors=lambda dark: {'selected': highlight, 'marked': 43, 'context': 0},
    truecolor_terminal=lambda: False,
    picker_diff=lambda *_: comparison,
)
now = time.time_ns()
choices = [(SimpleNamespace(removed_ns=now - i * 3_600_000_000_000,
                            modified_ns=now, created_ns=now, snapshot=False), True) for i in range(1, 7)]

class Screen:
    def __init__(self, width):
        self.width = width
        self.frames = []
        self.keys = iter([curses.KEY_DOWN] * 5 + [ord('q')])

    def getmaxyx(self):
        return 25, self.width

    def erase(self):
        self.cells = {}

    def addstr(self, row, column, text, style):
        for index, char in enumerate(text, start=column):
            self.cells[row, index] = (char, style)

    def getch(self):
        self.frames.append(self.cells.copy())
        return next(self.keys)

for width, beside in ((110, True), (60, False)):
    screen = Screen(width)
    pick_screen(screen, 'foo', choices)
    right = width - 3
    for choice, cells in enumerate(screen.frames):
        selected_row = 2 + choice
        panel_top = 2 + min(3, max(0, choice - 1)) if beside else 8
        labels = ('removed', 'modified', 'created')
        for row, label in enumerate(labels, start=panel_top):
            text = ''.join(cells.get((row, column), (' ', 0))[0] for column in range(width))
            column = text.index(label)
            assert cells[row, column - 1] == (' ', highlight), (width, row, 'left padding')
            assert cells[row, right] == (' ', highlight), (width, row, 'right padding')
            assert all(cells[row, x][1] == highlight for x in range(column, right)), (width, row)
        assert all(cells[selected_row, column][1] == highlight for column in range(5, right + 1))
        if beside:
            for row in set(range(2, 8)) - set(range(panel_top, panel_top + 3)):
                assert cells.get((row, right), (' ', 0))[1] != highlight, (choice, row)
        else:
            connector = right - 3
            for row in range(selected_row + 1, panel_top):
                assert cells[row, connector] == (' ', highlight), (choice, row, 'connector')
                assert cells[row, connector - 1][1] != highlight, (choice, row, 'connector width')
                for column in range(connector + 1, right + 1):
                    assert cells.get((row, column), (' ', 0))[1] != highlight, (choice, row, 'inset')

pink, red = 44, 45
pick_screen.__globals__.update(
    picker_colors=lambda dark: {'expunge_focus': pink, 'expunge': red, 'context': 0},
    expunge_preview=lambda *_: ('Archived preview', comparison),
)
for i, (entry, _) in enumerate(choices):
    entry.path = f'/dir/foo{i}'
    entry.directory = False

for width, beside in ((110, True), (60, False)):
    screen = Screen(width)
    screen.keys = iter([curses.KEY_DOWN, ord('q')])
    pick_screen(screen, None, choices, expunge=True, initially_checked=(1,))
    for selected_row, cells in zip((3, 4), screen.frames):
        right = width - 3
        assert cells[selected_row, 1][1] == pink
        assert cells[3, 1][1] == (pink if selected_row == 3 else red)
        panel_top = selected_row - 1 if beside else 8
        label_column = next(col for col in range(width) if cells.get((panel_top, col)) == ('r', pink))
        for row in range(panel_top, panel_top + 3):
            assert all(cells[row, col][1] == pink for col in range(label_column - 1, right + 1))
        if beside:
            detail_column = label_column - 1
            gap_start = detail_column - functions['EXPUNGE_PANEL_GAP']
            assert all(cells[selected_row, col][1] == pink for col in range(1, right + 1))
            assert all(cells[selected_row, col] == (' ', pink) for col in range(gap_start, detail_column))
            for row in range(2, 8):
                if row != selected_row:
                    assert all((row, col) not in cells for col in range(gap_start, detail_column))
        else:
            connector = right - 3
            for row in range(selected_row + 1, panel_top):
                assert cells[row, connector] == (' ', pink)
"""
        self.assert_success(self.command(sys.executable, "-c", script, cwd=PROJECT))

    # @proves s-x5nk7q
    # {#it-7joh46}
    def test_double_dash_accepts_help_as_a_name(self):
        file = self.work / "--help"
        file.write_text("keep")
        self.assert_success(self.command("saferm", "--", file.name))
        self.assert_success(self.command("saferecover", "--", file.name))
        self.assertEqual(file.read_text(), "keep")

    # @proves s-f5qm8j
    # @proves s-t8vx5n
    # @proves s-k7bm4p
    # @proves s-w3jp8c
    # @proves s-n4zk6r
    # {#it-xa1a86}
    def test_migration_dry_run_and_apply(self):
        legacy = self.root / "legacy"
        legacy.mkdir()
        payload = legacy / "1995.01.01.00.00.00-1-foo"
        payload.write_text("legacy")
        sidecar = payload.with_name(payload.name + ".und")
        sidecar.write_text(f"{self.work}/foo\n")
        unknown = legacy / "1995.01.01.00.00.00-missing.und"
        unknown.write_text(f"{self.work}/missing\n")

        preview = self.command("migrate-legacy-dumpster", "--from", str(legacy))
        self.assertEqual(preview.returncode, 1)
        self.assertIn("1 ready to import, 1 skipped", preview.stdout)
        self.assertTrue(payload.exists())
        self.assertFalse(self.dumpster.exists())
        applied = self.command("migrate-legacy-dumpster", "--from", str(legacy), "--apply")
        self.assertEqual(applied.returncode, 1)
        self.assertIn("1 imported, 1 skipped", applied.stdout)
        self.assertFalse(payload.exists())
        self.assertFalse(sidecar.exists())
        self.assertTrue(unknown.exists())
        self.assert_success(self.command("saferecover", "foo"))
        self.assertEqual((self.work / "foo").read_text(), "legacy")

    # @proves s-v2d8qx
    # @proves s-g5n0mb
    # @proves s-q8kr6h
    # @proves s-0he9xf
    # @proves s-z4ac1j
    # @proves s-2m8vqp
    # @spec specs/commands.md
    def test_installed_shell_aliases_handle_live_and_archived_patterns(self):  # {#it-7vds4p}
        binaries = self.root / "command path"
        binaries.mkdir()
        for name in ("saferemove", "saferecover", "safesnapshot", "safexpunge"):
            stub = binaries / name
            stub.write_text('#!/bin/sh\nprintf "@@ %s\\n" "${0##*/}" "$@"\n')
            stub.chmod(0o700)
        for name in ("draft.one", "draft.two"):
            (self.work / name).touch()

        for shell, flags, source, profiles, no_glob in (
            ("zsh", ("-fi",), 'source "$HOME/.zshrc"', (".zshrc",), True),
            ("bash", ("--noprofile", "--norc", "-i"), '. "$HOME/.bashrc"', (".bashrc", ".bash_login"), False),
            ("tcsh", ("-fi",), 'source "$HOME/.tcshrc"', (".tcshrc",), True),
            ("csh", ("-fi",), 'source "$HOME/.cshrc"', (".cshrc",), True),
            ("ksh", ("-i",), "", (".kshrc",), False),
            ("sh", ("-il",), "", (".profile", ".shrc"), False),
            ("dash", ("-il",), "", (".profile", ".shrc"), False),
        ):
            with self.subTest(shell=shell):
                home = self.root / f"{shell}-home"
                home.mkdir()
                if shell == "bash":
                    (home / ".bash_login").write_text("# existing login file\n")
                env = {**self.env, "HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                       "SHELL": f"/bin/{shell}", "TERM": "dumb"}
                env.pop("ENV", None)
                env.pop("ZDOTDIR", None)
                install = subprocess.run(
                    [sys.executable, PROJECT / "install-shell", "--apply", "--shell", shell, "--bin-dir", binaries],
                    env=env, cwd=self.work, capture_output=True, text=True, timeout=10,
                )
                self.assert_success(install)
                for profile in profiles:
                    self.assertIn(b"# >>> saferm shell setup", (home / profile).read_bytes())
                if shell == "bash":
                    self.assertFalse((home / ".bash_profile").exists())

                archived = "archive*" if no_glob else "'archive*'"
                result = subprocess.run(
                    [f"/bin/{shell}", *flags], cwd=self.work, env=env, capture_output=True, text=True,
                    input=f"{source}\nrm draft.*\nss draft.*\nundel {archived}\n"
                          f"unrm {archived}\nexpunge {archived}\nalias delete\nexit\n",
                    timeout=10,
                )
                self.assert_success(result)
                self.assertEqual(re.findall(r"@@ (.*)", result.stdout), [
                    "saferemove", "draft.one", "draft.two", "safesnapshot", "draft.one", "draft.two",
                    "saferecover", "archive*", "saferecover", "archive*", "safexpunge", "archive*",
                ], result.stderr)
                self.assertRegex(result.stdout, r"(?m)^(?:(?:alias )?delete=)?(?:'/bin/rm'|/bin/rm)$")

    # @proves s-3wyk7p
    # @spec specs/commands.md
    def test_bare_invocations_print_short_help(self):  # {#it-61c7kq}
        manuals = {
            "saferm": "saferemove", "saferemove": "saferemove", "saferecover": "saferecover",
            "safesnapshot": "safesnapshot", "safexpunge": "safexpunge", "safeexpunge": "safexpunge",
            "migrate-legacy-dumpster": "migrate-legacy-dumpster", "install-shell": "install-shell",
        }
        for name, manual in manuals.items():
            with self.subTest(name=name):
                help_result = self.command(name, "--help")
                self.assert_success(help_result)
                self.assertTrue(help_result.stdout.startswith(f"usage: {name} "))
                self.assertIn(f"See man {manual} for details.", help_result.stdout)
                self.assertLessEqual(len(help_result.stdout.splitlines()), 4)
                bare = self.command(name)
                if manual == "saferemove":
                    self.assertEqual((bare.returncode, bare.stdout, bare.stderr), (64, "", help_result.stdout))
                else:
                    self.assertEqual((bare.returncode, bare.stdout, bare.stderr), (0, help_result.stdout, ""))
        self.assertFalse(self.dumpster.exists())
        missing_operands = self.command("saferemove", "-i")
        self.assertEqual(missing_operands.returncode, 64)
        self.assertTrue(missing_operands.stderr.startswith("usage: saferemove "))


if __name__ == "__main__":
    unittest.main()
