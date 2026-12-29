"""Review and permanently remove selected entries from the dumpster."""

import curses
import os
import sys
from pathlib import Path

from modules.commands._cli import UsageParser
from modules.picker._picker import pick_screen
from modules.storage._dumpster import (
    Dumpster, directory_empty, error_message, identity, path_matches, require_macos, search_pattern,
)


# @implements s-n6kw4r
# @implements s-f2vp7m
# @implements s-p8zn4k
# @implements s-c8jr2w
# @implements s-r4vn7k
# @tested-by #ut-9ex3ry
# @tested-by #ut-5dx8fr
# @tested-by #ut-7hx3em
# #im-f7348be5
def review_candidates(options, records):
    matched, problems = set(), []
    for operand in options.pattern:
        pattern = search_pattern(operand)
        hits = {
            entry.id for entry, _ in records
            if (entry.directory or not operand.endswith("/")) and path_matches(entry.path, pattern)
        }
        if not hits and options.prompt != "force":
            problems.append(f"{operand!r}: no matching archived entries")
        matched.update(hits)

    roots = {(entry.tree, Path(entry.path)): entry.id for entry, _ in records
             if options.recursive and entry.directory and entry.id in matched}
    parents = set()
    if options.directories and not options.recursive:
        parents = {(entry.tree, parent) for entry, _ in records for parent in Path(entry.path).parents}

    reviewed = {}
    for entry, available in records:
        if available:
            try:
                reviewed[entry.id] = identity(os.lstat(entry.payload))
            except FileNotFoundError:
                pass

    choices, checked, blocked = [], set(), {}
    for entry, _ in records:
        expected = reviewed.get(entry.id)
        in_scope = entry.id in matched
        if not in_scope and roots:
            for parent in Path(entry.path).parents:
                root = roots.get((entry.tree, parent))
                if root is None:
                    continue
                root_identity = reviewed.get(root)
                if not options.x or (expected and root_identity and expected[0] == root_identity[0]):
                    in_scope = True
                    break
        if not (options.all or in_scope):
            continue

        index = len(choices)
        choices.append((entry, expected is not None))
        if expected is None:
            continue
        if entry.directory and not options.recursive:
            if not options.directories:
                blocked[index] = "Directory requires -d or -r"
            elif (entry.tree, Path(entry.path)) in parents or not directory_empty(entry.payload):
                blocked[index] = "Nonempty directory requires -r"
        if in_scope:
            if index in blocked:
                problems.append(f"{entry.path!r}: {blocked[index]}")
            elif options.prompt != "interactive":
                checked.add(index)
    return choices, reviewed, checked, blocked, problems


# @implements s-h3xb8q
# @implements s-y5mc3q
# @implements s-b6xt9m
# @tested-by #ut-2hn6ex
# @tested-by #ut-4mx6tp
# #im-40c1ab63
def main():
    parser = UsageParser("safexpunge", usage="%(prog)s [-dfIiPrRvx] [--all] [--] [pattern ...]")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("-d", dest="directories", action="store_true")
    parser.add_argument("-f", dest="prompt", action="store_const", const="force")
    parser.add_argument("-i", dest="prompt", action="store_const", const="interactive")
    parser.add_argument("-I", action="store_true")
    parser.add_argument("-r", "-R", dest="recursive", action="store_true")
    parser.add_argument("-v", action="store_true")
    parser.add_argument("-x", action="store_true")
    parser.add_argument("-P", action="store_true")
    parser.add_argument("pattern", nargs="*")
    options = parser.parse_args()
    if not options.all and not options.pattern:
        parser.print_help()
        return 0
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error("an interactive terminal is required")

    try:
        require_macos()
        dumpster = Dumpster()
        records = sorted(dumpster.read(), key=lambda row: (row[0].path, -row[0].removed_ns, row[0].id))
        if not records and options.all:
            print("The dumpster is empty.")
        choices, reviewed, checked, blocked, problems = review_candidates(options, records)
        selected = curses.wrapper(
            pick_screen, None, choices, expunge=True, initially_checked=checked, blocked=blocked,
        ) if choices else None
        for problem in dict.fromkeys(problems):
            print(f"{parser.prog}: {problem}", file=sys.stderr)
        if not selected:
            return int(bool(problems))
        count = 0
        for index in selected:
            entry = choices[index][0]
            try:
                dumpster.expunge(entry, reviewed[entry.id], recursive=options.recursive)
                count += 1
                if options.v:
                    print(f"expunged {entry.path!r} ({entry.id})")
            except (OSError, ValueError, RecursionError) as error:
                print(f"{parser.prog}: {entry.path!r} ({entry.id}): {error_message(error)}", file=sys.stderr)
        print(f"Expunged {count} of {len(selected)} marked entries.")
        return int(bool(problems) or count != len(selected))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, curses.error) as error:
        print(f"{parser.prog}: {error_message(error)}", file=sys.stderr)
        return 1
