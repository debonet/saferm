"""Private on-disk storage for archived files and snapshots."""

import ctypes
import errno
import fcntl
import fnmatch
import json
import os
import re
import stat
import struct
import sys
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

# Darwin constants from stdio.h, sys/fcntl.h, and sys/attr.h.
RENAME_EXCL = 0x00000004
O_NOFOLLOW_ANY = 0x20000000
FSOPT_NOFOLLOW = 0x00000001
ATTR_CMN_NAME = 0x00000001
ATTR_DIR_ENTRYCOUNT = 0x00000002
COPYFILE_ALL = 0x0000000f
VOLUME_DIRECTORY = f".saferm-{os.geteuid()}"

if sys.platform == "darwin":
    libc = ctypes.CDLL(None, use_errno=True)
    renameatx = libc.renameatx_np
    renameatx.argtypes = [
        ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint,
    ]
    renameatx.restype = ctypes.c_int
    getattrlist = libc.getattrlist
    getattrlist.argtypes = [
        ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong,
    ]
    getattrlist.restype = ctypes.c_int
    fcopyfile = libc.fcopyfile
    fcopyfile.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]
    fcopyfile.restype = ctypes.c_int


def require_macos():
    if sys.platform != "darwin":
        raise OSError("this version requires macOS")


def attributes(path, common=0, directory=0):
    request = struct.pack("=HHIIIII", 5, 0, common, 0, directory, 0, 0)
    result = ctypes.create_string_buffer(4096)
    if getattrlist(os.fsencode(path), request, result, len(result), FSOPT_NOFOLLOW):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), path)
    return result.raw


def canonical_source(path):
    """Resolve the parent without following a leaf symlink, except with a trailing slash."""
    if path.endswith("/"):
        path = os.path.realpath(path, strict=True)
    parent, name = os.path.split(path)
    parent = os.path.realpath(parent or ".", strict=True)
    path = os.path.join(parent, name)
    if name:
        try:
            result = attributes(path, common=ATTR_CMN_NAME)
            offset, size = struct.unpack_from("=iI", result, 4)
            name = os.fsdecode(result[4 + offset : 4 + offset + size - 1])
        except OSError:
            pass
    return os.path.join(parent, name)


def directory_empty(path):
    try:
        result = attributes(path, directory=ATTR_DIR_ENTRYCOUNT)
        return struct.unpack_from("=I", result, 4)[0] == 0
    except OSError:
        with os.scandir(path) as children:
            return next(children, None) is None


def birthtime_ns(info):
    nanoseconds = getattr(info, "st_birthtime_ns", None)
    if nanoseconds is not None:
        return nanoseconds
    seconds = getattr(info, "st_birthtime", None)
    return int(seconds * 1_000_000_000) if seconds is not None else None


def identity(info):
    return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)


@contextmanager
def open_directory(path, flags=None, *, dir_fd=None):
    if flags is None:
        flags = os.O_SEARCH
    fd = os.open(path, flags | os.O_DIRECTORY | O_NOFOLLOW_ANY, dir_fd=dir_fd)
    try:
        yield fd
    finally:
        os.close(fd)


def move_without_replacing(source, destination, expected=None):
    source_parent, source_name = os.path.split(source)
    destination_parent, destination_name = os.path.split(destination)
    with open_directory(source_parent) as source_fd, open_directory(destination_parent) as destination_fd:
        if expected is not None:
            current = os.stat(source_name, dir_fd=source_fd, follow_symlinks=False)
            if identity(current) != identity(expected):
                raise OSError(errno.EBUSY, "file changed while it was being removed")
        result = renameatx(
            source_fd, os.fsencode(source_name), destination_fd, os.fsencode(destination_name),
            RENAME_EXCL,
        )
        if result:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))


def check_private_directory(path):
    info = path.lstat()
    check_private_info(info, path)


def check_private_info(info, path):
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise OSError(errno.EACCES, "dumpster must be a private directory owned by you", str(path))


def private_directory(path, *, parents=False):
    path.mkdir(mode=0o700, parents=parents, exist_ok=True)
    check_private_directory(path)


@contextmanager
def locked_record(path, *, dir_fd=None):
    with open_directory(path, os.O_RDONLY, dir_fd=dir_fd) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield fd


def is_within(path, directory):
    return os.path.commonpath((path, directory)) == os.fspath(directory)


def search_pattern(value, literal=False):
    if not os.path.isabs(value):
        value = os.path.join(os.getcwd(), value)
    value = value.rstrip("/") or "/"
    parent, leaf = os.path.split(value)
    if literal or not any(character in parent for character in "*?["):
        parent = os.path.realpath(parent)
    return os.path.normpath(os.path.join(parent, leaf))


def error_message(error):
    message = error.strerror if isinstance(error, OSError) else None
    return message or str(error)


def snapshot_signature(info):
    return identity(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True)
class Entry:
    id: str
    path: str
    tree: str
    payload: str
    external: bool
    directory: bool
    removed_ns: int
    created_ns: int | None
    modified_ns: int
    accessed_ns: int
    snapshot: bool = False


class Dumpster:
    def __init__(self):
        location = os.environ.get("SAFERM_DUMPSTER")
        if not location:
            data_home = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
            location = Path(data_home) / "saferm"
        location = Path(location).expanduser().absolute()
        self.root = location.parent.resolve() / location.name
        self.entries_path = self.root / "entries"

    def protect(self, path):
        if (
            is_within(path, self.root)
            or is_within(self.root, path)
            or VOLUME_DIRECTORY in Path(path).parts
        ):
            raise OSError(errno.EPERM, "cannot remove the dumpster or an ancestor")

    def volume_directory(self, source, device, operand):
        current = Path(source).parent
        candidates = []
        while current.stat().st_dev == device:
            # Keep the vault outside the operand when both are on this volume.
            if not is_within(current, operand) or Path(operand).stat().st_dev != device:
                candidates.append(current / VOLUME_DIRECTORY)
            if current == current.parent:
                break
            current = current.parent
        for directory in reversed(candidates):
            try:
                private_directory(directory)
                if directory.stat().st_dev == device:
                    return directory
            except OSError:
                continue
        raise OSError(errno.EXDEV, "no writable private dumpster on this volume")

    def discard(self, identifier):
        record_dir = self.entries_path / identifier
        for name in ("record.tmp", "record.json"):
            (record_dir / name).unlink(missing_ok=True)
        try:
            record_dir.rmdir()
        except FileNotFoundError:
            pass

    def read(self):
        try:
            check_private_directory(self.root)
            check_private_directory(self.entries_path)
        except FileNotFoundError:
            return
        for record_dir in self.entries_path.iterdir():
            try:
                check_private_directory(record_dir)
                with (record_dir / "record.json").open(encoding="utf-8") as stream:
                    entry = Entry(**json.load(stream))
                if entry.id != record_dir.name:
                    raise ValueError(f"invalid dumpster entry {record_dir.name}")
                payload = Path(entry.payload)
                if entry.external:
                    if payload.name != entry.id or payload.parent.name != VOLUME_DIRECTORY:
                        raise ValueError(f"invalid payload location for {entry.id}")
                    try:
                        check_private_directory(payload.parent)
                    except FileNotFoundError:
                        yield entry, False
                        continue
                elif payload != record_dir / "item":
                    raise ValueError(f"invalid payload location for {entry.id}")
                if os.path.lexists(payload):
                    yield entry, True
            except FileNotFoundError:
                continue

    def expunge(self, entry, expected, *, recursive=False):
        if expected is None:
            raise ValueError("dumpster entry must be reviewed before expunge")
        if re.fullmatch(r"[0-9a-f]{32}", entry.id) is None:
            raise ValueError("invalid dumpster entry ID")
        check_private_directory(self.root)
        check_private_directory(self.entries_path)
        with open_directory(self.entries_path, os.O_RDONLY) as index_fd:
            with locked_record(entry.id, dir_fd=index_fd) as record_fd:
                check_private_info(os.fstat(record_fd), entry.id)
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                fd = os.open("record.json", flags, dir_fd=record_fd)
                with os.fdopen(fd, encoding="utf-8") as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise ValueError("invalid dumpster record")
                    recorded = Entry(**json.load(stream))
                if recorded != entry:
                    raise OSError(errno.EBUSY, "dumpster entry changed after review")

                payload = Path(entry.payload)
                if entry.external:
                    if (not payload.is_absolute() or payload.name != entry.id
                            or payload.parent.name != VOLUME_DIRECTORY):
                        raise ValueError("invalid external dumpster location")
                    with open_directory(payload.parent, os.O_RDONLY) as parent_fd:
                        info = os.fstat(parent_fd)
                        check_private_info(info, payload.parent)
                        expunge_payload(parent_fd, entry.id, info.st_dev, expected, recursive=recursive)
                else:
                    if payload != self.entries_path / entry.id / "item":
                        raise ValueError("invalid dumpster payload location")
                    expunge_payload(record_fd, "item", os.fstat(record_fd).st_dev, expected, recursive=recursive)

                os.unlink("record.json", dir_fd=record_fd)
                os.rmdir(entry.id, dir_fd=index_fd)

    # @implements s-b8vs5z
    # @implements s-m3hz5b
    # @implements s-z5fm3c
    # @implements s-p8wb4t
    # @tested-by #ut-51dz0n
    # @tested-by #ut-51dz1n
    # @tested-by #ut-51dz2n
    def archive(self, source, info, tree, operand, *, original=None, removed_ns=None,
                empty=False, snapshot=False):
        if original is None:
            self.protect(source)
        directory = stat.S_ISDIR(info.st_mode)
        if snapshot and not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
            raise OSError(errno.EINVAL, "snapshots require a regular file or symbolic link")
        if empty and not directory_empty(source):
            raise OSError(errno.ENOTEMPTY, os.strerror(errno.ENOTEMPTY))

        private_directory(self.root, parents=True)
        private_directory(self.entries_path)
        identifier = uuid.uuid4().hex
        record_dir = self.entries_path / identifier
        record_dir.mkdir(mode=0o700)
        external = not snapshot and info.st_dev != record_dir.stat().st_dev
        payload = record_dir / "item"
        staged_copy = record_dir / "copy.tmp"
        moved = False
        try:
            with locked_record(record_dir) as record_fd:
                if external:
                    payload = self.volume_directory(source, info.st_dev, operand) / identifier
                entry = Entry(
                    id=identifier,
                    path=original if original is not None else source,
                    tree=tree,
                    payload=str(payload),
                    external=external,
                    directory=directory,
                    removed_ns=time.time_ns() if removed_ns is None else removed_ns,
                    created_ns=birthtime_ns(info),
                    modified_ns=info.st_mtime_ns,
                    accessed_ns=info.st_atime_ns,
                    snapshot=snapshot,
                )
                # Commit the record before the rename so an interrupted move is discoverable.
                temporary = record_dir / "record.tmp"
                with temporary.open("x", encoding="utf-8") as stream:
                    json.dump(asdict(entry), stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                temporary.rename(record_dir / "record.json")
                os.fsync(record_fd)
                with open_directory(self.entries_path, os.O_RDONLY) as fd:
                    os.fsync(fd)

                if snapshot:
                    copy_snapshot(source, staged_copy, info)
                    move_without_replacing(str(staged_copy), str(payload))
                else:
                    move_without_replacing(source, str(payload), info)
                moved = True
                if empty:
                    try:
                        if not directory_empty(payload):
                            raise OSError(errno.ENOTEMPTY, os.strerror(errno.ENOTEMPTY))
                    except OSError:
                        # Roll back without overwriting a concurrently recreated path.
                        try:
                            move_without_replacing(str(payload), source, info)
                            moved = False
                        except OSError as rollback:
                            raise OSError(rollback.errno, f"directory kept in dumpster as {identifier}: "
                                          f"{error_message(rollback)}") from rollback
                        raise
        except (OSError, KeyboardInterrupt):
            if not moved and not os.path.lexists(payload):
                staged_copy.unlink(missing_ok=True)
                self.discard(identifier)
            raise
        return entry

    # @implements s-h7t4zk
    # @implements s-c8q4yx
    # @implements s-u7j4mv
    # @implements s-v6n2gq
    # @implements s-y7md6c
    # @tested-by #ut-51dz3n
    # @tested-by #ut-51dz4n
    def restore(self, entry, *, current=None):
        record_dir = self.entries_path / entry.id
        with locked_record(record_dir):
            if entry.external:
                try:
                    check_private_directory(Path(entry.payload).parent)
                except FileNotFoundError as error:
                    raise OSError(errno.ENODEV, "the dumpster volume is unavailable") from error
            saved = None
            if current is not None:
                os.lstat(entry.payload)
                saved = self.archive(entry.path, current, uuid.uuid4().hex, entry.path)
            try:
                move_without_replacing(entry.payload, entry.path)
            except OSError as error:
                if saved is not None:
                    try:
                        self.restore(saved)
                    except OSError as rollback:
                        message = f"{error_message(error)}. Current version was saved as {saved.id}"
                        raise OSError(error.errno, message) from rollback
                raise
            self.discard(entry.id)
            return saved


# @implements s-t3pv8r
# @tested-by #ut-51dz5n
def path_matches(path, pattern, literal=False, anywhere=False):
    if anywhere:
        path = os.path.basename(path)
    if literal:
        return path == pattern
    parts = path.split("/")
    patterns = pattern.split("/")
    return len(parts) == len(patterns) and all(
        fnmatch.fnmatchcase(part, component) for part, component in zip(parts, patterns)
    )


# @implements s-q6fs2k
# @implements s-j5cs8v
# @tested-by #ut-51dz6n
def copy_snapshot(source, destination, expected):
    parent, name = os.path.split(source)
    signature = snapshot_signature(expected)

    def verify(info):
        if snapshot_signature(info) != signature:
            raise OSError(errno.EBUSY, "file changed while it was being copied")

    with open_directory(parent) as parent_fd:
        verify(os.stat(name, dir_fd=parent_fd, follow_symlinks=False))
        if stat.S_ISLNK(expected.st_mode):
            destination.symlink_to(os.readlink(name, dir_fd=parent_fd))
        else:
            source_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
            try:
                verify(os.fstat(source_fd))
                with destination.open("xb") as output:
                    if fcopyfile(source_fd, output.fileno(), None, COPYFILE_ALL):
                        code = ctypes.get_errno()
                        raise OSError(code, os.strerror(code))
                    os.fsync(output.fileno())
                verify(os.fstat(source_fd))
            finally:
                os.close(source_fd)
        verify(os.stat(name, dir_fd=parent_fd, follow_symlinks=False))


# @implements s-f3tn7p
# @implements s-w7cd4r
# @implements s-k6qs3x
# @tested-by #ut-51dz7n
# @tested-by #ut-51dz8n
def expunge_payload(parent_fd, name, device, expected=None, *, recursive):
    current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    if expected is not None and identity(current) != expected:
        raise OSError(errno.EBUSY, "stored item changed after review")
    if current.st_dev != device:
        raise OSError(errno.EXDEV, "refusing to cross a mount point in the dumpster")
    if not stat.S_ISDIR(current.st_mode):
        os.unlink(name, dir_fd=parent_fd)
        return
    if recursive:
        with open_directory(name, os.O_RDONLY, dir_fd=parent_fd) as directory:
            if identity(os.fstat(directory)) != identity(current):
                raise OSError(errno.EBUSY, "stored directory changed during expunge")
            for child in os.listdir(directory):
                expunge_payload(directory, child, device, recursive=True)
    os.rmdir(name, dir_fd=parent_fd)
