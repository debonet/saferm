"""One-time importer for the old .dumpster payloads and .und sidecars."""

import datetime
import os
import re
import stat
import sys
import uuid
from pathlib import Path

from modules.commands._cli import UsageParser
from modules.storage._dumpster import Dumpster, error_message, is_within, require_macos


TIMESTAMP = re.compile(r"^(\d{4}(?:\.\d{2}){5})-.+\.und$", re.DOTALL)
TIMESTAMP_FORMAT = "%Y.%m.%d.%H.%M.%S"


def legacy_path(sidecar, allow_absolute):
    contents = sidecar.read_bytes()
    if not contents.endswith(b"\n"):
        raise ValueError("sidecar has no terminating newline")
    path = os.fsdecode(contents[:-1])
    if not path.startswith("/") or "\0" in path:
        raise ValueError("sidecar has no valid absolute path")
    if "//" in path:
        if not allow_absolute:
            raise ValueError("ambiguous // in path. Review with --legacy-absolute.")
        _, _, suffix = path.partition("//")
        path = "/" + suffix.lstrip("/")
    path = os.path.normpath(path)
    if path == "/":
        raise ValueError("sidecar names the filesystem root")
    return path


# @implements s-f5qm8j
# @implements s-t8vx5n
# @implements s-k7bm4p
# @implements s-w3jp8c
# @implements s-n4zk6r
# @tested-by #ut-f1jc4k
# #im-f9827cc4
def main():
    parser = UsageParser(
        "migrate-legacy-dumpster", usage="%(prog)s [--from directory] [--legacy-absolute] [--apply]",
    )
    parser.add_argument("--from", dest="legacy", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--legacy-absolute", action="store_true")
    options = parser.parse_args()

    try:
        require_macos()
        dumpster = Dumpster()
        legacy = (options.legacy or Path.home() / ".dumpster").expanduser().resolve(strict=True)
        if is_within(legacy, dumpster.root):
            raise ValueError("the legacy directory must be outside the new dumpster")
        sidecars = sorted(legacy.glob("*.und"))
        ready = skipped = 0
        for sidecar in sidecars:
            name = TIMESTAMP.fullmatch(sidecar.name)
            if name is None:
                continue
            if not stat.S_ISREG(sidecar.lstat().st_mode):
                continue
            if sidecar.with_name(sidecar.name + ".und").is_file():
                continue  # This .und file is itself a legacy payload.
            payload = sidecar.with_suffix("")
            try:
                info = payload.lstat()
                original = legacy_path(sidecar, options.legacy_absolute)
                stamp = datetime.datetime.strptime(name[1], TIMESTAMP_FORMAT)
                removed_ns = int(stamp.timestamp()) * 1_000_000_000
                if options.apply:
                    dumpster.archive(
                        str(payload), info, uuid.uuid4().hex, str(payload),
                        original=original, removed_ns=removed_ns,
                    )
                    sidecar.unlink()
                print(f"{'Imported' if options.apply else 'Would import'} {payload.name!r} → {original!r}")
                ready += 1
            except FileNotFoundError as error:
                missing = "payload is missing" if error.filename == str(payload) else error_message(error)
                print(f"Skipped {sidecar.name!r}: {missing}", file=sys.stderr)
                skipped += 1
            except (OSError, ValueError) as error:
                print(f"Skipped {sidecar.name!r}: {error_message(error)}", file=sys.stderr)
                skipped += 1
        print(f"{ready} {'imported' if options.apply else 'ready to import'}, {skipped} skipped.")
        return int(skipped > 0)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as error:
        print(f"{parser.prog}: {error_message(error)}", file=sys.stderr)
        return 1
