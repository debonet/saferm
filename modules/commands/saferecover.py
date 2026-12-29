"""Search the dumpster and restore selected versions to their original paths."""

import errno
import os
import sys
from collections import defaultdict

from modules.commands._cli import UsageParser
from modules.picker._picker import CurrentVersion, current_version, describe, select
from modules.storage._dumpster import Dumpster, error_message, is_within, path_matches, require_macos, search_pattern


# @implements s-d3mv7k
# @tested-by #ut-6sr8mx
# #im-97d1204a
def matches(options, records):
    if options.id:
        rows = [(entry, available) for entry, available in records if entry.id.startswith(options.id)]
        if len(rows) > 1:
            raise ValueError("ID prefix is ambiguous. Use more digits.")
        return rows
    patterns = options.pattern or ["*"]
    if not options.anywhere:
        patterns = [search_pattern(pattern, options.literal) for pattern in patterns]
    return [
        (entry, available) for entry, available in records
        if any(path_matches(entry.path, pattern, options.literal, options.anywhere) for pattern in patterns)
    ]


# @implements s-d9hm4v
# @tested-by #ut-3sx7vc
# #im-72835fe9
def restore_branch(dumpster, entry, records, restored, current, *, program):
    related = [
        candidate for candidate, _ in records
        if candidate.tree == entry.tree and candidate.path != entry.path
        and is_within(candidate.path, entry.path)
    ] if entry.directory else []
    related.sort(key=lambda candidate: candidate.path.count("/"))
    blocked = set()
    directories = []
    ok = True
    for item in [entry, *related]:
        if item.path in restored or any(is_within(item.path, path) for path in blocked):
            continue
        try:
            replace = current.info if item == entry and current is not None else None
            saved = dumpster.restore(item, current=replace)
            if saved is not None:
                print(f"saved current version as {saved.id}")
            restored.add(item.path)
            if item.directory:
                directories.append(item)
        except OSError as error:
            message = "destination already exists" if error.errno == errno.EEXIST else error_message(error)
            print(f"{program}: {item.path!r}: {message}", file=sys.stderr)
            if item.directory:
                blocked.add(item.path)
            ok = False
    for directory in reversed(directories):
        try:
            os.utime(directory.path, ns=(directory.accessed_ns, directory.modified_ns), follow_symlinks=False)
        except OSError as error:
            print(f"{program}: {directory.path!r}: restored, but timestamps could not be set: "
                  f"{error_message(error)}", file=sys.stderr)
            ok = False
    if entry.path in restored:
        print(f"restored {entry.path!r}")
    return ok


# @implements s-x5nk7q
# @tested-by #ut-3rj8ma
# #im-a5b15908
def main():
    parser = UsageParser(
        "saferecover",
        usage=(
            "%(prog)s [--anywhere] [--literal] [--plain] [--] pattern ...\n"
            "       %(prog)s --list [--anywhere] [--literal] [--] [pattern ...]\n"
            "       %(prog)s [--list] --id ID"
        ),
    )
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--id", metavar="ID")
    parser.add_argument("--anywhere", action="store_true")
    parser.add_argument("--literal", action="store_true")
    parser.add_argument("--plain", action="store_true")
    parser.add_argument("pattern", nargs="*")
    options = parser.parse_args()
    if options.id and (options.pattern or options.anywhere or options.literal):
        parser.error("--id cannot be combined with path matching")
    if not (options.id or options.list or options.pattern):
        parser.error("supply a path or glob, --list, or --id")

    try:
        require_macos()
        dumpster = Dumpster()
        records = list(dumpster.read())
        candidates = matches(options, records)
        if not candidates:
            print(f"{parser.prog}: no matching entries", file=sys.stderr)
            return 1

        grouped = defaultdict(list)
        for entry, available in candidates:
            grouped[entry.path].append((entry, available))
        restored = set()
        ok = True
        for path in sorted(grouped, key=lambda name: (name.count("/"), name)):
            choices = sorted(grouped[path], key=lambda row: (row[0].removed_ns, row[0].id), reverse=True)
            if options.list:
                for entry, available in choices:
                    print(f"{entry.id}  {path!r}  {describe(entry, available, short_id=False)}")
            elif path not in restored:
                try:
                    current = current_version(path)
                    if options.id:
                        entry = choices[0][0]
                    else:
                        if current is not None:
                            choices.insert(0, (current, True))
                        entry = select(path, choices, options.plain)
                    if isinstance(entry, CurrentVersion):
                        print(f"kept current {path!r}")
                    elif entry is not None:
                        ok = restore_branch(
                            dumpster, entry, records, restored, current, program=parser.prog,
                        ) and ok
                except (OSError, ValueError) as error:
                    print(f"{parser.prog}: {error_message(error)}", file=sys.stderr)
                    ok = False
        return int(not ok)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as error:
        print(f"{parser.prog}: {error_message(error)}", file=sys.stderr)
        return 1
