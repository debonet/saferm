"""The macOS rm interface, with reversible removal."""

import errno
import grp
import os
import pwd
import stat
import subprocess
import sys
import uuid
from dataclasses import dataclass

from modules.commands._cli import command_name, short_help
from modules.storage._dumpster import VOLUME_DIRECTORY, Dumpster, canonical_source, error_message, identity, require_macos


@dataclass
class Options:
    force: bool = False
    interactive: bool = False
    once: bool = False
    directories: bool = False
    recursive: bool = False
    verbose: bool = False
    whiteout: bool = False
    one_device: bool = False


def ask(question):
    print(question, end="", file=sys.stderr, flush=True)
    return sys.stdin.buffer.readline()[:1] in (b"y", b"Y")


def lookup(path):
    if not path:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT))
    # A trailing slash requires a directory and follows a last-component symlink.
    return os.stat(path) if path.endswith("/") else os.lstat(path)


class Remove:
    def __init__(self, options, program):
        self.options = options
        self.program = program
        self.dumpster = Dumpster()
        self.failed = False

    def diagnostic(self, message):
        print(f"{self.program}: {message}", file=sys.stderr)
        self.failed = True

    def confirm(self, source, display, info):
        if self.options.interactive:
            return ask(f"remove {display}? ")
        if (
            self.options.force
            or not sys.stdin.isatty()
            or stat.S_ISLNK(info.st_mode)
            or os.access(source, os.W_OK)
        ):
            return True
        try:
            owner = pwd.getpwuid(info.st_uid).pw_name
        except KeyError:
            owner = str(info.st_uid)
        try:
            group = grp.getgrgid(info.st_gid).gr_name
        except KeyError:
            group = str(info.st_gid)
        return ask(f"override {stat.filemode(info.st_mode)[1:]}  {owner}/{group} for {display}? ")

    def walk(self, source, display, info, tree):
        # Postorder removal preserves the ordinary rm permission checks and lets
        # the user accept or decline individual children with -ri.
        pending = [(source, display, info, False)]
        device = info.st_dev
        while pending:
            path, name, details, visited = pending.pop()
            try:
                if details is None:
                    details = os.lstat(path)
                self.dumpster.protect(path)
            except OSError as error:
                self.error(name, error, lookup_failure=True)
                continue

            if not stat.S_ISDIR(details.st_mode) or visited:
                self.remove(path, name, details, tree, source)
                continue
            if self.options.one_device and details.st_dev != device:
                continue
            if self.options.interactive and not ask(f"examine files in directory {name}? "):
                continue
            try:
                if identity(os.lstat(path)) != identity(details):
                    raise OSError(errno.EBUSY, "directory changed while it was being removed")
                with os.scandir(path) as children:
                    descendants = [
                        (child.path, f"{name}/{child.name}", None, False) for child in children
                        if child.name != VOLUME_DIRECTORY
                    ]
            except OSError as error:
                self.error(name, error)
                continue
            pending.append((path, name, details, True))
            pending.extend(reversed(descendants))

    # @implements s-k3sj7v
    # @tested-by #ut-r6hy4q
    # #im-7c532bfc
    def error(self, display, error, *, lookup_failure=False):
        if self.options.force and isinstance(error, OSError):
            if error.errno == errno.ENOENT:
                return
            if lookup_failure and self.options.recursive and error.errno == errno.ENOTDIR:
                return
        self.diagnostic(f"{display}: {error_message(error)}")

    # @implements s-d7zm3q
    # @implements s-v2hk8z
    # @tested-by #ut-r3bc9h
    # #im-dcc6d87e
    def operands(self, paths):
        permitted = []
        special_reported = set()
        for path in paths:
            leaf = os.path.basename(path.rstrip("/"))
            special = None
            if leaf in (".", ".."):
                special = '"." and ".." may not be removed'
            elif path.endswith("/") and os.path.realpath(path) == "/":
                special = '"/" may not be removed'
            if special:
                if special not in special_reported:
                    self.diagnostic(special)
                    special_reported.add(special)
            else:
                permitted.append(path)
        return permitted

    # @implements s-6qr8jh
    # @implements s-t7p2mn
    # @tested-by #ut-r2bs7n
    # #im-77ce36a1
    def confirm_once(self, paths):
        files = 0
        directories = []
        for path in paths:
            try:
                info = lookup(path)
            except OSError:
                continue
            if self.options.recursive and stat.S_ISDIR(info.st_mode):
                directories.append(path)
            else:
                files += 1
        if directories:
            subject = directories[0] if len(directories) == 1 else f"{len(directories)} dirs"
            if files:
                subject += f" and {files} {'file' if files == 1 else 'files'}"
            return ask(f"recursively remove {subject}? ")
        return files <= 3 or ask(f"remove {files} files? ")

    # @implements s-j4km8q
    # @tested-by #ut-r5pz8f
    # #im-e90cfa69
    def remove(self, source, display, info, tree, operand):
        if not self.confirm(source, display, info):
            return
        try:
            self.dumpster.archive(
                source, info, tree, operand, empty=stat.S_ISDIR(info.st_mode),
            )
        except OSError as error:
            if error.errno == errno.ENOENT and os.path.lexists(source):
                self.diagnostic(f"{display}: dumpster unavailable: {error_message(error)}")
            else:
                self.error(display, error)
        else:
            if self.options.verbose:
                print(display)

    # @implements s-q8x2mv
    # @implements s-w6q2dx
    # @tested-by #ut-r7mv3c
    # #im-37b08f12
    def run(self, arguments):
        paths = self.operands(arguments)
        if self.options.once and not self.confirm_once(paths):
            return 1

        if self.options.whiteout and not self.options.recursive and paths:
            # Darwin's nonrecursive -W is a filesystem whiteout operation.
            options = "-W" + ("v" if self.options.verbose else "")
            status = subprocess.call(["/bin/rm", options, "--", *paths])
            return status or int(self.failed)

        for display in paths:
            try:
                info = lookup(display)
                source = canonical_source(display)
                self.dumpster.protect(source)
            except OSError as error:
                self.error(display, error, lookup_failure=True)
                continue
            directory = stat.S_ISDIR(info.st_mode)
            if directory and not (self.options.recursive or self.options.directories):
                self.diagnostic(f"{display}: is a directory")
                continue

            tree = uuid.uuid4().hex
            if directory and self.options.recursive:
                self.walk(source, display, info, tree)
            else:
                self.remove(source, display, info, tree, source)
        return int(self.failed)


# @implements s-m8gx3r
# @implements s-u4cp6n
# @implements s-g9vn2x
# @tested-by #ut-r9cd5s
# #im-9bc76d2a
def main():
    arguments = sys.argv[1:]
    program = command_name()
    usage = f"usage: {program} [-f | -i] [-dIPRrvWx] [--] path ..."
    help_text = short_help(usage, "saferemove")
    if arguments == ["--help"]:
        print(help_text, end="")
        return 0
    if not arguments:
        print(help_text, end="", file=sys.stderr)
        return 64
    try:
        options, paths = parse(arguments)
    except ValueError as error:
        print(f"{program}: illegal option -- {error}\n{usage}", file=sys.stderr)
        return 64
    if not paths:
        if options.force:
            return 0
        print(usage, file=sys.stderr)
        return 64
    try:
        require_macos()
        return Remove(options, program).run(paths)
    except KeyboardInterrupt:
        return 130
    except OSError as error:
        print(f"{program}: {error_message(error)}", file=sys.stderr)
        return 1


# @implements s-8w3fm2
# @implements s-x5nk7q
# @tested-by #ut-r8k5dw
# #im-3f2a093c
def parse(arguments):
    options = Options()
    switches = {
        "I": "once", "d": "directories", "R": "recursive", "r": "recursive",
        "v": "verbose", "W": "whiteout", "x": "one_device",
    }
    for index, argument in enumerate(arguments):
        if argument == "--":
            return options, arguments[index + 1 :]
        if not argument.startswith("-") or argument == "-":
            return options, arguments[index:]
        for flag in argument[1:]:
            if flag in ("f", "i"):
                options.force = flag == "f"
                options.interactive = flag == "i"
            elif flag in switches:
                setattr(options, switches[flag], True)
            elif flag != "P":  # Accepted by macOS rm for compatibility.
                raise ValueError(flag)
    return options, []
