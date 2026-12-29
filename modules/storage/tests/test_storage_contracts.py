import errno
import os
import stat
import unittest
from contextlib import ExitStack, nullcontext
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, mock_open, patch


class StorageContracts(unittest.TestCase):
    def setUp(self):
        from modules.storage import _dumpster

        self.storage = _dumpster
        self.dumpster = _dumpster.Dumpster.__new__(_dumpster.Dumpster)
        self.dumpster.root = Path("/dev/null/saferm-unit")
        self.dumpster.entries_path = self.dumpster.root / "entries"
        self.source = str(self.dumpster.root / "work" / "letter")
        self.info = SimpleNamespace(
            st_dev=1, st_ino=42, st_mode=stat.S_IFREG | 0o600, st_size=4,
            st_mtime_ns=100, st_ctime_ns=100, st_atime_ns=100,
        )

    def archive_dependencies(self, stack):
        a_os = Mock(spec=os, O_RDONLY=os.O_RDONLY)
        stack.enter_context(patch.object(self.storage, "os", a_os))
        for name in ("mkdir", "rename", "unlink", "rmdir"):
            stack.enter_context(patch.object(Path, name))
        stack.enter_context(patch.object(Path, "open", mock_open()))
        stack.enter_context(patch.object(Path, "stat", return_value=self.info))

        def opened(*args, **kwargs):
            return nullcontext(42)

        for name in ("locked_record", "open_directory"):
            stack.enter_context(
                patch.object(self.storage, name, side_effect=opened),
            )
        stack.enter_context(patch.object(self.storage, "private_directory"))
        stack.enter_context(
            patch.object(self.storage, "move_without_replacing"),
        )

    def entry(self, identifier, *, directory=False):
        payload = str(self.dumpster.entries_path / identifier / "item")
        return self.storage.Entry(
            identifier, self.source, "tree", payload, False, directory,
            100, None, 100, 100,
        )

    # @proves s-b8vs5z
    # @proves s-z5fm3c
    # {#ut-51dz0n}
    def test_archive_uses_distinct_records_and_keeps_payload_on_source_volume(
        self,
    ):
        volume = self.dumpster.root / "external" / self.storage.VOLUME_DIRECTORY
        self.info.st_dev = 2
        source = self.source
        with ExitStack() as stack:
            self.archive_dependencies(stack)
            Path.stat.return_value = SimpleNamespace(st_dev=1)
            locate = stack.enter_context(
                patch.object(
                    self.dumpster, "volume_directory", return_value=volume,
                ),
            )
            first = self.dumpster.archive(source, self.info, "first", source)
            second = self.dumpster.archive(source, self.info, "second", source)

            self.assertNotEqual(first.id, second.id)
            self.assertEqual(first.path, second.path)
            self.assertEqual(
                {Path(entry.payload).parent for entry in (first, second)},
                {volume},
            )
            self.assertTrue(first.external and second.external)
            self.assertEqual(
                locate.call_args_list, [call(source, 2, source)] * 2,
            )
            self.assertEqual(
                self.storage.move_without_replacing.call_args_list,
                [call(source, entry.payload, self.info)
                 for entry in (first, second)],
            )
            self.assertEqual(Path.mkdir.call_count, 2)
            self.assertEqual(
                Path.rename.call_args_list,
                [call(self.dumpster.entries_path / entry.id / "record.json")
                 for entry in (first, second)],
            )

    # @proves s-m3hz5b
    # {#ut-51dz1n}
    def test_archive_private_location_failure_never_moves_source(self):
        with ExitStack() as stack:
            self.archive_dependencies(stack)
            self.storage.private_directory.side_effect = PermissionError(
                errno.EACCES, "vault",
            )
            with self.assertRaises(PermissionError):
                self.dumpster.archive(
                    self.source, self.info, "tree", self.source,
                )
            self.storage.move_without_replacing.assert_not_called()
            Path.unlink.assert_not_called()
            Path.rename.assert_not_called()

    # @proves s-p8wb4t
    # {#ut-51dz2n}
    def test_snapshot_moves_only_the_copy_into_the_archive(self):
        with ExitStack() as stack:
            self.archive_dependencies(stack)
            copy = stack.enter_context(
                patch.object(self.storage, "copy_snapshot"),
            )
            entry = self.dumpster.archive(
                self.source, self.info, "tree", self.source, snapshot=True,
            )
            self.assertTrue(entry.snapshot)
            self.assertEqual(entry.path, self.source)
            staged = self.dumpster.entries_path / entry.id / "copy.tmp"
            copy.assert_called_once_with(self.source, staged, self.info)
            self.storage.move_without_replacing.assert_called_once_with(
                str(staged), entry.payload,
            )
            Path.unlink.assert_not_called()

    # @proves s-h7t4zk
    # @proves s-c8q4yx
    # {#ut-51dz3n}
    def test_replacement_retains_both_versions_if_the_install_fails(self):
        chosen = self.entry("chosen")
        saved = self.entry("saved")
        for fail in (False, True):
            with self.subTest(fail=fail):
                contents = {chosen.payload: "chosen", self.source: "live"}

                def archive(source, *args):
                    contents[saved.payload] = contents.pop(source)
                    return saved

                def move(source, destination):
                    if fail and source == chosen.payload:
                        raise OSError(errno.EIO, "could not install")
                    contents[destination] = contents.pop(source)

                with (
                    patch.object(self.storage, "os", Mock(spec=os)),
                    patch.object(
                        self.storage, "locked_record",
                        side_effect=lambda *a: nullcontext(),
                    ),
                    patch.object(
                        self.storage, "move_without_replacing",
                        side_effect=move,
                    ),
                    patch.object(self.dumpster, "archive", side_effect=archive),
                    patch.object(self.dumpster, "discard") as discard,
                ):
                    if fail:
                        with self.assertRaises(OSError):
                            self.dumpster.restore(chosen, current=self.info)
                        self.assertEqual(
                            contents,
                            {chosen.payload: "chosen", self.source: "live"},
                        )
                        discard.assert_called_once_with(saved.id)
                    else:
                        replacement = self.dumpster.restore(
                            chosen, current=self.info,
                        )
                        self.assertEqual(replacement, saved)
                        self.assertEqual(
                            contents,
                            {saved.payload: "live", self.source: "chosen"},
                        )
                        discard.assert_called_once_with(chosen.id)

    # @proves s-u7j4mv
    # @proves s-v6n2gq
    # @proves s-y7md6c
    # {#ut-51dz4n}
    def test_restore_renames_into_an_existing_parent_without_following_links(
        self,
    ):
        entry = self.entry("chosen", directory=True)
        source_parent, name = os.path.split(entry.payload)
        destination_parent, restored_name = os.path.split(entry.path)
        for symlink_parent in (False, True):
            with self.subTest(symlink_parent=symlink_parent):
                inodes = {(10, os.fsencode(name)): self.info.st_ino}
                fds = {source_parent: 10, destination_parent: 20}

                def open_directory(path, flags, *, dir_fd):
                    if (symlink_parent and path == destination_parent
                            and flags & self.storage.O_NOFOLLOW_ANY):
                        raise OSError(errno.ELOOP, "symlink parent")
                    return fds[path]

                def rename(source_fd, source, target_fd, target, flags):
                    inodes[target_fd, target] = inodes.pop((source_fd, source))
                    return 0

                a_os = Mock(
                    spec=os, O_SEARCH=os.O_SEARCH, O_DIRECTORY=os.O_DIRECTORY,
                    path=os.path, fsencode=os.fsencode,
                )
                a_os.open.side_effect = open_directory
                with (
                    patch.object(self.storage, "os", a_os),
                    patch.object(
                        self.storage, "locked_record",
                        return_value=nullcontext(),
                    ),
                    patch.object(self.storage, "renameatx", side_effect=rename),
                    patch.object(self.dumpster, "discard") as discard,
                ):
                    if symlink_parent:
                        with self.assertRaises(OSError) as error:
                            self.dumpster.restore(entry)
                        self.assertEqual(error.exception.errno, errno.ELOOP)
                        self.storage.renameatx.assert_not_called()
                        self.assertEqual(
                            inodes, {(10, os.fsencode(name)): self.info.st_ino},
                        )
                        discard.assert_not_called()
                    else:
                        self.dumpster.restore(entry)
                        expected = {(20, os.fsencode(restored_name)): self.info.st_ino}
                        self.assertEqual(inodes, expected)
                        discard.assert_called_once_with(entry.id)

    # @proves s-t3pv8r
    # {#ut-51dz5n}
    def test_literal_match_does_not_expand_filename_patterns(self):
        pattern = "/project/[a]*?"
        matches = self.storage.path_matches
        self.assertTrue(matches(pattern, pattern, literal=True))
        self.assertTrue(matches("/project/abc", pattern))
        self.assertFalse(matches("/project/abc", pattern, literal=True))

    # @proves s-q6fs2k
    # @proves s-j5cs8v
    def test_copy_captures_contents_or_link_target(self):  # {#ut-51dz6n}
        source = BytesIO(b"original")
        output = BytesIO()
        target = Mock(spec=Path)
        target.open.return_value = nullcontext(output)
        output.fileno = Mock(return_value=8)
        a_os = Mock(
            spec=os, O_RDONLY=os.O_RDONLY, O_NOFOLLOW=os.O_NOFOLLOW,
            O_NONBLOCK=os.O_NONBLOCK, path=os.path,
        )
        a_os.open.return_value = 7
        a_os.stat.return_value = self.info
        a_os.fstat.return_value = self.info

        def copy_data(source_fd, output_fd, state, flags):
            self.assertEqual((source_fd, output_fd), (7, 8))
            output.write(source.getvalue())
            return 0

        with (
            patch.object(self.storage, "os", a_os),
            patch.object(
                self.storage, "open_directory",
                side_effect=lambda *a: nullcontext(6),
            ),
            patch.object(self.storage, "fcopyfile", side_effect=copy_data),
        ):
            self.storage.copy_snapshot(self.source, target, self.info)
            source.write(b"modified")
            self.assertEqual(output.getvalue(), b"original")
            target.open.assert_called_once_with("xb")

            self.info.st_mode = stat.S_IFLNK | 0o777
            a_os.readlink.return_value = "../missing"
            a_os.open.reset_mock()
            self.storage.copy_snapshot(self.source, target, self.info)
            target.symlink_to.assert_called_once_with("../missing")
            a_os.readlink.assert_called_once_with("letter", dir_fd=6)
            a_os.open.assert_not_called()

    # @proves s-f3tn7p
    # {#ut-51dz7n}
    def test_expunge_rejects_changed_payload_before_touching_it(self):
        a_os = Mock(spec=os)
        expected = self.storage.identity(self.info)
        self.info.st_ino += 1
        a_os.stat.return_value = self.info
        with patch.object(self.storage, "os", a_os):
            with self.assertRaises(OSError) as error:
                self.storage.expunge_payload(
                    20, "item", 1, expected, recursive=True,
                )
        self.assertEqual(error.exception.errno, errno.EBUSY)
        a_os.unlink.assert_not_called()
        a_os.rmdir.assert_not_called()
        a_os.listdir.assert_not_called()

    # @proves s-w7cd4r
    # @proves s-k6qs3x
    # {#ut-51dz8n}
    def test_expunge_requires_recursion_for_children_and_unlinks_only_links(
        self,
    ):
        directory = SimpleNamespace(st_dev=1, st_ino=42, st_mode=stat.S_IFDIR)
        link = SimpleNamespace(st_dev=1, st_ino=43, st_mode=stat.S_IFLNK)
        children = {"link"}
        unrelated = {"link target"}

        def stat_payload(name, *, dir_fd, follow_symlinks):
            self.assertFalse(follow_symlinks)
            return {(20, "item"): directory, (21, "link"): link}[dir_fd, name]

        def remove_directory(name, *, dir_fd):
            self.assertEqual((dir_fd, name), (20, "item"))
            if children:
                raise OSError(errno.ENOTEMPTY, "archived child remains")

        def unlink(name, *, dir_fd):
            if dir_fd == 21:
                children.remove(name)
            else:
                unrelated.remove(name)

        a_os = Mock(spec=os, O_RDONLY=os.O_RDONLY)
        a_os.stat.side_effect = stat_payload
        a_os.fstat.return_value = directory
        a_os.listdir.side_effect = lambda fd: list(children)
        a_os.rmdir.side_effect = remove_directory
        a_os.unlink.side_effect = unlink
        with (
            patch.object(self.storage, "os", a_os),
            patch.object(
                self.storage, "open_directory", return_value=nullcontext(21),
            ) as open_directory,
        ):
            with self.assertRaises(OSError) as error:
                self.storage.expunge_payload(20, "item", 1, recursive=False)
            self.assertEqual(error.exception.errno, errno.ENOTEMPTY)
            self.assertEqual(children, {"link"})
            open_directory.assert_not_called()
            a_os.unlink.assert_not_called()
            self.storage.expunge_payload(20, "item", 1, recursive=True)
            self.assertEqual(children, set())
            self.assertEqual(unrelated, {"link target"})
            open_directory.assert_called_once_with(
                "item", os.O_RDONLY, dir_fd=20,
            )
            a_os.unlink.assert_called_once_with("link", dir_fd=21)
