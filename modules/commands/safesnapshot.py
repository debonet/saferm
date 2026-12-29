"""Save independent copies of files in the dumpster."""

import os
import sys
import uuid

from modules.commands._cli import UsageParser
from modules.storage._dumpster import Dumpster, canonical_source, error_message, require_macos


def main():
    parser = UsageParser("safesnapshot", usage="%(prog)s [--] path ...")
    parser.add_argument("path", nargs="+")
    options = parser.parse_args()
    try:
        require_macos()
        dumpster = Dumpster()
        failed = False
        for path in options.path:
            try:
                info = os.lstat(path)
                source = canonical_source(path)
                entry = dumpster.archive(source, info, uuid.uuid4().hex, source, snapshot=True)
                print(f"snapshotted {path!r} as {entry.id}")
            except OSError as error:
                print(f"{parser.prog}: {path!r}: {error_message(error)}", file=sys.stderr)
                failed = True
        return int(failed)
    except KeyboardInterrupt:
        return 130
    except OSError as error:
        print(f"{parser.prog}: {error_message(error)}", file=sys.stderr)
        return 1
