"""Shared terminal picker, file previews, and unified diffs."""

import curses
import datetime
import difflib
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import textwrap
import time
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass, field
from itertools import groupby

from modules.picker._media import (
    ImageComparison, binary_sample, inspect_media, launch_associated, open_regular, read_only_copy,
)
from modules.storage._dumpster import birthtime_ns, error_message


PREVIEW_LIMIT = 12_000
DIFF_FILE_LIMIT = 2_000_000
DAY = 86_400
AGE_NUMBER_WIDTH = 5
AGE_UNITS = (
    (365.25 * DAY, "year"), (365.25 * DAY / 12, "month"), (DAY, "day"),
    (3600, "hour"), (60, "minute"), (1, "second"),
)
AGE_UNIT_WIDTH = max(len(unit) + 1 for _, unit in AGE_UNITS)
AGE_WIDTH = AGE_NUMBER_WIDTH + AGE_UNIT_WIDTH + len("  ago")
EXPUNGE_PANEL_GAP = 6
EXPUNGE_RGB = {
    "expunge": ((255, 255, 255), (255, 0, 0)),
    "expunge_focus": ((0, 0, 0), (255, 170, 170)),
}


def timestamp(value):
    if value is None:
        return "unknown"
    seconds, nanoseconds = divmod(value, 1_000_000_000)
    date = datetime.datetime.fromtimestamp(seconds).astimezone()
    return date.replace(microsecond=nanoseconds // 1_000).isoformat(sep=" ", timespec="milliseconds")


def elapsed(seconds):
    magnitude = abs(seconds)
    if magnitude < 1:
        return "just now"
    for scale, unit in AGE_UNITS:
        if magnitude >= scale:
            break
    amount = round(magnitude / scale, 1)
    label = unit if amount == 1 else unit + "s"
    direction = "ago" if seconds > 0 else "away"
    return f"{amount:>{AGE_NUMBER_WIDTH}.1f} {label:<{AGE_UNIT_WIDTH}} {direction}"


def picker_age(value, now):
    return "unknown" if value is None else elapsed(now.timestamp() - value / 1_000_000_000)


@dataclass(frozen=True)
class CurrentVersion:
    payload: str
    info: os.stat_result

    @property
    def created_ns(self):
        return birthtime_ns(self.info)

    @property
    def modified_ns(self):
        return self.info.st_mtime_ns


def current_version(path):
    parent = os.path.dirname(path)
    if os.path.realpath(parent) != parent:
        return None
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISDIR(info.st_mode):
        return None
    return CurrentVersion(path, info)


def describe(entry, available, *, short_id=True):
    if isinstance(entry, CurrentVersion):
        return (f"Current on disk (keep it)  created {timestamp(entry.created_ns)}  "
                f"modified {timestamp(entry.modified_ns)}")
    state = "" if available else " (volume unavailable)"
    identifier = f"{entry.id[:10]}  " if short_id else ""
    event = "snapshotted" if entry.snapshot else "removed"
    return (
        f"{identifier}{event} {timestamp(entry.removed_ns)}  "
        f"created {timestamp(entry.created_ns)}  modified {timestamp(entry.modified_ns)}{state}"
    )


def printable(raw):
    text = raw.decode("utf-8", errors="replace")
    return "".join(character if character.isprintable() or character in "\n\t"
                   else repr(character)[1:-1] for character in text)


def read_regular_file(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            return None
        return stream.read(limit + 1)


def preview(entry, *, limit=PREVIEW_LIMIT):
    path = entry.payload
    mode = os.lstat(path).st_mode
    if stat.S_ISLNK(mode):
        return f"Symbolic link to {os.readlink(path)!r}"
    if stat.S_ISDIR(mode):
        return "Directory"
    if not stat.S_ISREG(mode):
        return "Special file"
    content = read_regular_file(path, limit)
    if content is None:
        return "Special file"
    if binary_sample(content, final=len(content) <= limit):
        return f"Binary file · {os.lstat(path).st_size:,} bytes"
    if not content:
        return "Empty file"
    return printable(content[:limit]) + ("\n[preview truncated]" if len(content) > limit else "")


def difference(first, second):
    for entry in (first, second):
        info = os.lstat(entry.payload)
        if not stat.S_ISREG(info.st_mode) or info.st_size > DIFF_FILE_LIMIT:
            return "Diff is available for regular files up to 2 MB."
    git = shutil.which("git")
    if git is None:
        return "Git is required to view a diff."
    command = [
        git, "--no-pager", "diff", "--no-index", "--no-color", "--no-ext-diff",
        "--no-textconv", "--unified=3", "--", first.payload, second.payload,
    ]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return printable(result.stdout) or (
        "No differences." if result.returncode == 0 else "Git could not compare these versions."
    )


def pick_line(path, choices):
    print(f"Multiple versions of {path!r}", file=sys.stderr)
    for index, (entry, available) in enumerate(choices, start=1):
        print(f"  {index}. {describe(entry, available)}", file=sys.stderr)
    while True:
        print("Number to restore, v NUMBER to view, d FIRST SECOND to diff, or q to skip: ",
              end="", file=sys.stderr, flush=True)
        response = sys.stdin.readline()
        if not response or response.strip().lower() in ("q", ""):
            return None
        words = response.lower().split()
        try:
            if len(words) == 2 and words[0] == "v":
                selected = indices(words[1:], choices)[0]
                print(preview(selected), file=sys.stderr)
            elif len(words) == 3 and words[0] == "d":
                first, second = indices(words[1:], choices)
                print(difference(first, second), file=sys.stderr)
            elif len(words) == 1:
                return indices(words, choices)[0]
            else:
                print("Enter a version number or command.", file=sys.stderr)
        except (ValueError, OSError) as error:
            print(error_message(error), file=sys.stderr)


def indices(numbers, choices):
    entries = []
    for number in numbers:
        if not number.isdecimal() or not 1 <= int(number) <= len(choices):
            raise ValueError("Choose a number from the list.")
        entry, available = choices[int(number) - 1]
        if not available:
            raise ValueError("That version's volume is unavailable.")
        entries.append(entry)
    return entries


def picker_preview(entry, available):
    if not available:
        return ["That version's volume is unavailable."]
    try:
        return preview(entry, limit=DIFF_FILE_LIMIT).splitlines()
    except OSError as error:
        return [error_message(error)]


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
DIFF_TOKEN = re.compile(r"\w+|\s+|[^\w\s]")

# Light fills sampled from the reference diff.
LIGHT_DIFF_RGB = {
    "remove": ((32, 35, 40), (252, 236, 234)),
    "remove_accent": ((32, 35, 40), (247, 208, 204)),
    "add": ((32, 35, 40), (224, 250, 227)),
    "add_accent": ((32, 35, 40), (186, 236, 191)),
    "hunk": ((91, 99, 109), (225, 243, 254)),
    "hunk_accent": ((91, 99, 109), (191, 226, 252)),
}
DARK_DIFF_RGB = {
    "remove": ((255, 224, 229), (81, 34, 50)),
    "remove_accent": ((255, 224, 229), (143, 48, 68)),
    "add": ((219, 255, 229), (21, 61, 36)),
    "add_accent": ((219, 255, 229), (36, 107, 60)),
    "hunk": ((197, 230, 255), (24, 57, 83)),
    "hunk_accent": ((197, 230, 255), (42, 91, 131)),
}
OSC_BACKGROUND = re.compile(r"\x1b\]11;rgb:([\da-f]{1,4})/([\da-f]{1,4})/([\da-f]{1,4})(?:\x07|\x1b\\)", re.I)


def diff_rows(patch):
    old = new = None
    for text in patch.splitlines():
        hunk = HUNK.match(text)
        if hunk:
            old, new = int(hunk[1]), int(hunk[3])
            yield ("hunk", None, None, text)
        elif old is not None and text.startswith("-"):
            yield ("remove", old, None, text)
            old += 1
        elif new is not None and text.startswith("+"):
            yield ("add", None, new, text)
            new += 1
        elif old is not None and text.startswith(" "):
            yield ("context", old, new, text)
            old += 1
            new += 1
        elif text.startswith(("Binary files ", "Binary file ")):
            yield ("context", None, None, "Binary files differ.")
        elif not text.startswith(("diff --git ", "index ", "--- ", "+++ ")):
            yield ("context", None, None, text)


def changed_spans(before, after):
    words = [list(DIFF_TOKEN.finditer(text)) for text in (before, after)]
    if max(map(len, words)) > 512:
        return (), ()
    match = difflib.SequenceMatcher(None, *(tuple(word[0] for word in side) for side in words))
    if match.ratio() < 0.5:
        return (), ()
    left, right = [], []
    for kind, i, j, k, l in match.get_opcodes():
        if kind == "equal":
            continue
        if i < j:
            left.append((words[0][i].start(), words[0][j - 1].end()))
        if k < l:
            right.append((words[1][k].start(), words[1][l - 1].end()))
    return left, right


def diff_accents(rows):
    accents = {}
    for changed, group in groupby(enumerate(rows), key=lambda item: item[1][0] in ("add", "remove")):
        if not changed:
            continue
        block = list(group)
        removed = [(index, text) for index, (kind, _, _, text) in block if kind == "remove"]
        added = [(index, text) for index, (kind, _, _, text) in block if kind == "add"]
        for (old, before), (new, after) in zip(removed, added):
            accents[old], accents[new] = changed_spans(before[1:], after[1:])
    return accents


def line_numbers(old, new, digits):
    return f" {old or '':>{digits}} {new or '':>{digits}} "


def format_diff(rows, digits):
    accents = diff_accents(rows)
    for index, (kind, old, new, text) in enumerate(rows):
        parts = []
        if old is not None or new is not None:
            gutter = line_numbers(old, new, digits)
            parts.append((gutter, f"{kind}_accent" if kind != "context" else kind))
        parts.append(("  ", kind))
        start = 0
        for left, right in accents.get(index, ()):
            parts.append((text[start:left + 1], kind))
            parts.append((text[left + 1:right + 1], f"{kind}_accent"))
            start = right + 1
        parts.append((text[start:], kind))
        yield parts


@dataclass
class PreviewSection:
    title: str | None = None
    rows: list = field(default_factory=list)
    gap: tuple[int, int, int] | None = None
    expanded: bool = True


@dataclass
class Comparison:
    sections: list[PreviewSection]
    file_lines: list[str] = field(default_factory=list)
    digits: int = 2
    image: ImageComparison | None = None


def unchanged_section(old, new, count):
    label = f"{count} unchanged {'line' if count == 1 else 'lines'}"
    return PreviewSection(label, gap=(old, new, count), expanded=False)


def split_comparison(rows, file_lines):
    largest = max(max(old or 0, new or 0) for _, old, new, _ in rows)
    digits = max(2, len(str(largest + len(file_lines))))
    sections = []
    start_old = start_new = 1
    pending = []
    section = PreviewSection()
    for row in rows:
        kind, _, _, text = row
        if kind != "hunk":
            pending.append(row)
            continue
        if section.title is not None or pending:
            section.rows = list(format_diff(pending, digits))
            sections.append(section)
        hunk = HUNK.match(text)
        old, new = int(hunk[1]), int(hunk[3])
        old_count, new_count = int(hunk[2] or "1"), int(hunk[4] or "1")
        old += old_count == 0
        new += new_count == 0
        if start_new < new and new <= len(file_lines) + 1:
            sections.append(unchanged_section(start_old, start_new, new - start_new))
        start_old, start_new = old + old_count, new + new_count
        section = PreviewSection(text)
        pending = []
    if section.title is not None or pending:
        section.rows = list(format_diff(pending, digits))
        sections.append(section)
    if start_new <= len(file_lines):
        sections.append(unchanged_section(start_old, start_new, len(file_lines) - start_new + 1))
    return Comparison(sections, file_lines, digits)


def media_for(entry, available):
    if available:
        try:
            return inspect_media(entry.payload)
        except (OSError, ValueError):
            pass
    return None


def cell_width(character):
    if unicodedata.category(character) in ("Mn", "Me"):
        return 0
    return 2 if unicodedata.east_asian_width(character) in ("W", "F") else 1


def clip_cells(text, width):
    used = 0
    for index, character in enumerate(text):
        cells = cell_width(character)
        if used + cells > width:
            return text[:index], used
        used += cells
    return text, used


def fit_cells(text, width):
    visible, used = clip_cells(text, width)
    return visible + " " * (width - used)


def text_width(text):
    return sum(map(cell_width, text))


def truncate_cells(text, width):
    visible, _ = clip_cells(text, width)
    if visible == text:
        return visible
    visible, _ = clip_cells(text, width - 1)
    return visible + "…"


def wrap_cells(text, width):
    while text:
        visible, _ = clip_cells(text, width)
        yield visible
        text = text[len(visible):]


def expunge_label(path, entry, now, width):
    return f"{fit_cells(truncate_cells(path, width), width)}  {picker_age(entry.removed_ns, now)}"


def version_details(entry, now):
    if isinstance(entry, CurrentVersion):
        removed = "removed  on disk"
    else:
        event = "snapshot" if entry.snapshot else "removed "
        removed = f"{event} {picker_timestamp(entry.removed_ns, now)}"
    return [removed, f"modified {picker_timestamp(entry.modified_ns, now)}",
            f"created  {picker_timestamp(entry.created_ns, now)}"]


def expunge_preview(choice):
    entry, available = choice
    if entry.directory and available:
        rows = []
        try:
            device = os.lstat(entry.payload).st_dev
            for directory, children, files in os.walk(entry.payload, onerror=lambda error: rows.append(error_message(error))):
                for name in sorted(children + files):
                    path = os.path.join(directory, name)
                    relative = os.path.relpath(path, entry.payload)
                    info = os.lstat(path)
                    if name in children and info.st_dev != device:
                        children.remove(name)
                        rows.append(f"{relative!r} (mount point)")
                    else:
                        rows.append(repr(relative + ("/" if stat.S_ISDIR(info.st_mode) else "")))
        except OSError as error:
            rows.append(error_message(error))
        section = PreviewSection(rows=[[(" " + line, "context")] for line in rows or ["Empty directory"]])
        return "Archived directory", Comparison([section])
    try:
        live = current_version(entry.path) if available else None
    except OSError:
        live = None
    if live is not None:
        return "Current → archived", picker_diff([(live, True), choice], 0, 1)
    return "Archived preview", picker_diff([choice], 0, 0)


def wrap_diff(parts, width):
    if sum(len(text) for text, _ in parts) <= width and all(
        text.isascii() and "\t" not in text for text, _ in parts
    ):
        yield parts
        return

    row, used = [], 0
    for text, role in parts:
        fragment = []
        for character in text:
            characters = " " * (4 - used % 4) if character == "\t" else character
            for char in characters:
                cells = cell_width(char)
                if used + cells > width:
                    if fragment:
                        row.append(("".join(fragment), role))
                    row.append(("", parts[-1][1]))
                    yield row
                    row, fragment, used = [], [], 0
                fragment.append(char)
                used += cells
        if fragment:
            row.append(("".join(fragment), role))
    row.append(("", parts[-1][1]))
    yield row


def preview_layout(comparison, width):
    rows, headers = [], []
    for index, section in enumerate(comparison.sections):
        if section.title is not None:
            headers.append((len(rows), index))
            rows.append((index, None))
        if not section.expanded:
            continue
        if section.gap is None:
            parts = section.rows
        else:
            old, new, count = section.gap
            parts = (
                [(line_numbers(old + i, new + i, comparison.digits) + "   ", "context"),
                 (comparison.file_lines[new + i - 1], "context")]
                for i in range(count)
            )
        for line in parts:
            rows.extend((None, part) for part in wrap_diff(line, width))
    return rows, headers


def section_heading(comparison, index, active):
    section = comparison.sections[index]
    marker = "▼" if section.expanded else "▶"
    cursor = "›" if active else " "
    gutter = f"{cursor} {marker}".ljust(2 * comparison.digits + 3)
    return [(gutter, "hunk_accent"), ("  ", "hunk"), (section.title, "hunk")]


def diff_cells(parts, width):
    column = 0
    for text, role in parts:
        tab_start = column % 4
        expanded = (" " * tab_start + text).expandtabs(4)[tab_start:]
        visible, cells = clip_cells(expanded, width - column)
        if visible:
            yield column, visible, role
        column += cells
        if column == width or visible != expanded:
            break
    if column < width:
        yield column, " " * (width - column), parts[-1][1]


def truecolor_terminal():
    return (
        os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")
        or "ghostty" in os.environ.get("TERM", "").lower()
        or os.environ.get("TERM_PROGRAM", "").lower() == "ghostty"
        or curses.tigetflag("RGB") == 1
    )


def query_dark_background(screen):
    """Ask for the terminal background and put any keystrokes back in order."""
    keys = []
    text = ""
    original_delay = curses.get_escdelay()
    curses.set_escdelay(20)
    try:
        sys.stdout.write("\x1b]11;?\x1b\\")
        sys.stdout.flush()
        deadline = time.monotonic() + 0.15
        while len(keys) < 64:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            screen.timeout(max(1, math.ceil(remaining * 1000)))
            key = screen.getch()
            if key == -1:
                break
            keys.append(key)
            text += chr(key) if 0 <= key <= 127 else "\ufffd"
            match = OSC_BACKGROUND.search(text)
            if match:
                del keys[match.start():match.end()]
                red, green, blue = (int(value, 16) / (16 ** len(value) - 1) for value in match.groups())
                return 0.2126 * red + 0.7152 * green + 0.0722 * blue < 0.5
        # An incomplete terminal reply is never a quit keystroke.
        if "\x1b]11;" in text:
            del keys[text.index("\x1b]11;"):]
    finally:
        screen.timeout(-1)
        curses.set_escdelay(original_delay)
        for key in reversed(keys):
            curses.ungetch(key)
    return None


def dark_terminal(screen, truecolor):
    reported = query_dark_background(screen) if truecolor else None
    if reported is not None:
        return reported
    fields = os.environ.get("COLORFGBG", "").split(";")
    return len(fields) > 1 and fields[-1] in ("0", "1", "2", "4", "5", "8", "9", "12", "13")


def rgb_cell_output(row, column, text, colors):
    foreground, background = colors
    fg = ";".join(map(str, foreground))
    bg = ";".join(map(str, background))
    return f"\x1b[{row + 1};{column + 1}H\x1b[38;2;{fg};48;2;{bg}m{text}"


def paint_rgb(output):
    if output:
        sys.stdout.write("\x1b7" + "".join(output) + "\x1b[0m\x1b8")
        sys.stdout.flush()


def draw_image(screen, raster, top, available_rows, available_width, rgb_output):
    width, height, pixels = raster
    rows = (height + 1) // 2
    top += (available_rows - rows) // 2
    left = 1 + (available_width - width) // 2
    pitch = width * 3
    shades = " .:-=+*#%@"
    for row in range(rows):
        start = row * pitch * 2
        upper = pixels[start : start + pitch]
        lower = pixels[start + pitch : start + 2 * pitch] or bytes(pitch)
        pairs = [(tuple(upper[x : x + 3]), tuple(lower[x : x + 3])) for x in range(0, pitch, 3)]
        text = "".join(shades[(sum(first) + sum(second)) * (len(shades) - 1) // (6 * 255)]
                       for first, second in pairs)
        screen.addstr(top + row, left, text)
        if rgb_output is not None:
            column = left
            for colors, run in groupby(pairs):
                length = sum(1 for _ in run)
                rgb_output.append(rgb_cell_output(top + row, column, "▀" * length, colors))
                column += length


def open_version(entry, available):
    if not available:
        raise ValueError("That version's volume is unavailable.")
    if isinstance(entry, CurrentVersion):
        with open_regular(entry.payload):
            pass
        launch_associated(entry.payload)
        return "Opening current file"
    opened = read_only_copy(entry.payload, entry.path)
    try:
        launch_associated(opened)
    except OSError:
        opened.unlink(missing_ok=True)
        opened.parent.rmdir()
        raise
    return "Opening read-only copy"


def select(path, choices, plain):
    if len(choices) == 1:
        return choices[0][0]
    if not plain and sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM") not in (None, "dumb"):
        try:
            return curses.wrapper(pick_screen, path, choices)
        except curses.error:
            pass
    if sys.stdin.isatty():
        return pick_line(path, choices)
    raise ValueError(f"multiple versions of {path!r}. Use --list and --id to choose a version.")


# @implements s-pi3age
# @tested-by #ut-piaged
def picker_timestamp(value, now):
    if value is None:
        return "unknown"
    seconds, _ = divmod(value, 1_000_000_000)
    local = datetime.datetime.fromtimestamp(seconds).astimezone()
    clock = local.strftime("%I:%M:%S %p").lstrip("0")
    return f"{picker_age(value, now):<{AGE_WIDTH}} ({local:%Y-%m-%d} {clock:>11})"


# @implements s-pi8dif
# @implements s-pi9bin
# @tested-by #ut-pitext
# @tested-by #ut-pibyte
def picker_diff(choices, marked, selected):
    first, first_available = choices[marked]
    second, second_available = choices[selected]
    focus = media_for(second, second_available)
    reference = media_for(first, first_available) if marked != selected else None
    if focus is not None and focus.image is not None:
        image = ImageComparison(focus.image, reference.image if reference is not None else None)
        return Comparison([], image=image)
    if focus is not None and (focus.binary or (reference is not None and reference.binary)):
        lines = [f"Size: {focus.size:,} bytes"]
        if reference is not None:
            label = "Live" if isinstance(first, CurrentVersion) else "Marked"
            lines.extend([f"{label}: {reference.size:,} bytes",
                          f"Difference: {focus.size - reference.size:+,} bytes"])
        return Comparison([PreviewSection(rows=[[(" " + line, "context")] for line in lines])])
    if marked == selected:
        return Comparison([PreviewSection(rows=[[(" " + text, "context")]
                                                for text in picker_preview(second, second_available)])])
    if not first_available or not second_available:
        text = "A comparison volume is unavailable."
    else:
        try:
            text = difference(first, second)
        except OSError as error:
            text = error_message(error)
    rows = list(diff_rows(text)) or [("context", None, None, "No differences.")]
    if not any(kind == "hunk" for kind, _, _, _ in rows):
        formatted = list(format_diff(rows, 2))
        if second_available:
            formatted.extend([(" " + line, "context")] for line in picker_preview(second, True))
        return Comparison([PreviewSection(rows=formatted)])
    try:
        raw = read_regular_file(second.payload, DIFF_FILE_LIMIT)
    except OSError:
        raw = None
    file_lines = printable(raw).splitlines() if raw is not None and len(raw) <= DIFF_FILE_LIMIT else []
    return split_comparison(rows, file_lines)


# @implements s-pi6drk
# @tested-by #ut-pipal8
def picker_colors(dark):
    styles = {
        "selected": curses.A_REVERSE, "marked": curses.A_BOLD, "context": 0,
        "add": curses.A_BOLD, "remove": curses.A_BOLD, "hunk": curses.A_DIM,
        "expunge": curses.A_REVERSE | curses.A_BOLD, "expunge_focus": curses.A_REVERSE,
        "modal_background": curses.A_DIM,
    }
    if not curses.has_colors() or curses.COLORS < 8 or curses.COLOR_PAIRS < 6:
        return styles
    if curses.COLORS >= 256:
        if dark:
            palette = ((0, 24), (194, 22), (224, 52), (153, 17))
            accents = ((194, 29), (224, 88), (153, 24))
        else:
            palette = ((0, 24), (0, 157), (0, 224), (0, 153))
            accents = ((0, 151), (0, 217), (0, 117))
        marked_foreground = 130
    else:
        diff_text = curses.COLOR_WHITE if dark else curses.COLOR_BLACK
        palette = (
            (curses.COLOR_BLACK, curses.COLOR_BLUE),
            (diff_text, curses.COLOR_GREEN), (diff_text, curses.COLOR_MAGENTA),
            (diff_text, curses.COLOR_CYAN),
        )
        accents = ()
        marked_foreground = curses.COLOR_YELLOW
    roles = ("selected", "add", "remove", "hunk")
    for index, (role, pair) in enumerate(zip(roles, palette), 1):
        curses.init_pair(index, *pair)
        styles[role] = curses.color_pair(index)
    try:
        curses.use_default_colors()
        curses.init_pair(5, marked_foreground, -1)
        styles["marked"] = curses.color_pair(5) | curses.A_BOLD
    except curses.error:
        pass
    if curses.COLOR_PAIRS >= 9:
        for index, (role, pair) in enumerate(zip(roles[1:], accents), 6):
            curses.init_pair(index, *pair)
            styles[f"{role}_accent"] = curses.color_pair(index)
    if curses.COLOR_PAIRS >= 10:
        fg, bg = (231, 196) if curses.COLORS >= 256 else (curses.COLOR_WHITE, curses.COLOR_RED)
        curses.init_pair(9, fg, bg)
        styles["expunge"] = curses.color_pair(9)
    if curses.COLOR_PAIRS >= 11:
        fg, bg = (0, 217) if curses.COLORS >= 256 else (curses.COLOR_BLACK, curses.COLOR_YELLOW)
        curses.init_pair(10, fg, bg)
        styles["expunge_focus"] = curses.color_pair(10)
    if curses.COLORS >= 256 and curses.COLOR_PAIRS >= 12:
        try:
            curses.init_pair(11, 244, -1)
            styles["modal_background"] = curses.color_pair(11)
        except curses.error:
            pass
    return styles


# @implements s-pi3rel
# @tested-by #ut-pirelp
def expunge_paths(entries):
    entries = list(entries)
    root = os.path.commonpath([os.path.dirname(entry.path) for entry in entries])

    def display(path):
        return "".join(char if char.isprintable() and char != "\\" else repr(char)[1:-1] for char in path)

    paths = [display(os.path.relpath(entry.path, root)) + ("/" if entry.directory else "") for entry in entries]
    return f"From {display(root.rstrip('/') + '/')}", paths


# @implements s-pi7chk
# @tested-by #ut-pib0xs
def version_rows(choices, selected, marked, capacity, now, checked=None, blocked=(), *, paths=(), path_width=0):
    start = max(0, min(selected - capacity + 1, len(choices) - capacity))
    if checked is None and abs(marked - selected) < capacity:
        start = max(max(marked, selected) - capacity + 1, min(start, marked, selected))
    rows = []
    for index in range(start, start + capacity):
        entry, available = choices[index]
        if checked is not None:
            arrow = "› " if selected == index else "  "
            checkbox = "[x]" if index in checked else "[ ]" if available and index not in blocked else "[-]"
            label = expunge_label(paths[index], entry, now, path_width)
            rows.append((index, arrow, f"{arrow}{checkbox} {label}"))
            continue
        arrow = "━━▶ " if marked == index else "    "
        if isinstance(entry, CurrentVersion):
            description = "Current Version"
        else:
            state = "" if available else " (volume unavailable)"
            event = "Snapshot" if entry.snapshot else "Removed"
            description = f"{event} {picker_age(entry.removed_ns, now)}{state}"
        rows.append((index, arrow, arrow + description))
    return rows


# @implements s-pi8mdl
# @implements s-pi5scr
# @implements s-pi4cnt
# @tested-by #ut-pic0nf
def confirm_expunge(screen, entries, colors, truecolor):
    count = str(len(entries))
    noun = "entries" if any(entry.directory for entry in entries) else "files"
    collective = f"There are {count} {noun}"
    if len(entries) == 1:
        collective = "There is 1 " + ("entry" if noun == "entries" else "file")
    prompt = (f"{collective} marked to be expunged. Please type '{count}' to confirm "
              "you want to permanently remove them.")
    heading, paths = expunge_paths(entries)
    longest_path = max(map(text_width, paths))
    now = datetime.datetime.now().astimezone()
    response, status, offset = "", "", 0
    size = None
    while True:
        height, width = screen.getmaxyx()
        if height < 12 or width < 40:
            return False
        if size != (height, width):
            for row in range(height):
                screen.chgat(row, 0, colors["modal_background"])
            size = (height, width)
            box_width = min(74, width - 4)
            inner = box_width - 4
            room = height - 2
            instructions = textwrap.wrap(prompt, width=inner)
            if len(instructions) > room - 8:
                instructions = [f"Expunge {count} {noun}?", f"Type '{count}' to confirm."]
            root_lines = list(wrap_cells(heading, inner))
            path_width = min(longest_path, inner - AGE_WIDTH - 2)
            review = root_lines[1:]
            for entry, path in zip(entries, paths):
                wrapped_path = list(wrap_cells(path, path_width))
                review.extend(wrapped_path[:-1])
                review.append(expunge_label(wrapped_path[-1], entry, now, path_width))
            fixed_height = 7 + len(instructions)
            visible = min(len(review), 7, room - fixed_height)
            box_height = visible + fixed_height
            top, left = (height - box_height) // 2, (width - box_width) // 2
        dialog = curses.newwin(box_height, box_width, top, left)
        dialog.keypad(True)
        dialog.box()
        dialog.addstr(0, 2, " Confirm permanent expunge ", curses.A_BOLD)
        dialog.addstr(1, 2, root_lines[0], curses.A_BOLD)
        offset = min(offset, max(0, len(review) - visible))
        for row, label in enumerate(review[offset : offset + visible], 2):
            dialog.addstr(row, 2, fit_cells(label, inner))
        if len(review) > visible:
            scroll = f"↑/↓ scroll   {offset + 1}–{offset + visible} of {len(review)}"
            dialog.addstr(visible + 2, 2, fit_cells(scroll, inner))
        dialog.addstr(visible + 3, 0, "├" + "─" * (box_width - 2) + "┤")
        prompt_rows = [*instructions, f"> {response}_", status or "Enter confirm   Esc back"]
        rgb_output = []
        for row, text in enumerate(prompt_rows, visible + 4):
            text = " " + fit_cells(text, inner) + " "
            dialog.addstr(row, 1, text, colors["expunge"])
            if truecolor:
                rgb_output.append(rgb_cell_output(top + row, left + 1, text, EXPUNGE_RGB["expunge"]))

        screen.touchwin()
        screen.noutrefresh()
        dialog.noutrefresh()
        curses.doupdate()
        paint_rgb(rgb_output)

        key = dialog.getch()
        if key in (27, ord("q")):
            return False
        if key in (10, 13, curses.KEY_ENTER):
            if response == count:
                return True
            response = ""
            status = "Count did not match. Try again."
        elif ord("0") <= key <= ord("9") and len(response) < 64:
            response += chr(key)
            status = ""
        elif key in (8, 127, curses.KEY_BACKSPACE):
            response = response[:-1]
        elif key in (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE):
            step = visible if key in (curses.KEY_PPAGE, curses.KEY_NPAGE) else 1
            offset = max(0, offset + (step if key in (curses.KEY_DOWN, curses.KEY_NPAGE) else -step))


# @implements s-pi5tim
# @implements s-pi2hlg
# @implements s-pi2ins
# @implements s-pi5fcs
# @implements s-pi4img
# @implements s-pi4mod
# @implements s-pi6mrk
# @tested-by #ut-pifrm7
# @tested-by #ut-pifold
# @tested-by #ut-piimky
# @tested-by #ut-pimark
def pick_screen(screen, path, choices, *, expunge=False, initially_checked=(), blocked=None):
    selected = 0
    marked = 0
    truecolor = truecolor_terminal()
    dark = dark_terminal(screen, truecolor)
    colors = picker_colors(dark)
    diff_rgb = DARK_DIFF_RGB if dark else LIGHT_DIFF_RGB
    checked = set(initially_checked) if expunge else None
    blocked = blocked or {}
    if expunge:
        selected = min(checked, default=0)
        heading, paths = expunge_paths(entry for entry, _ in choices)
        longest_path = max(map(text_width, paths))
        comparison_title, comparison = expunge_preview(choices[selected])
    else:
        heading, paths, longest_path = f"Recover {path!r}", (), 0
        comparison = picker_diff(choices, marked, selected)
    preview_focus = False
    active = 0
    offset = 0
    layout_width = None
    image_key = None
    image_exponent, absolute_image = -1, False
    status = ""
    while True:
        height, width = screen.getmaxyx()
        if height < 12 or width < 40:
            raise curses.error("terminal is too small")

        inside = width - 3
        rgb_output = []

        def line(row, text, style=0, column=1, span=inside, *, rgb=None):
            visible = fit_cells(text.expandtabs(4), span)
            screen.addstr(row, column, visible, style)
            if rgb and truecolor:
                rgb_output.append(rgb_cell_output(row, column, visible, rgb))

        def frame(top, bottom, title, focused):
            tl, tr, bl, br, horizontal, vertical = "┏┓┗┛━┃" if focused else "┌┐└┘─│"
            style = curses.A_BOLD if focused else curses.A_DIM
            label = f"{horizontal} {title} "
            screen.addstr(top, 0, tl + label + horizontal * (inside - len(label)) + tr, style)
            for row in range(top + 1, bottom):
                screen.addstr(row, 0, vertical, style)
                screen.addstr(row, width - 2, vertical, style)
            screen.addstr(bottom, 0, bl + horizontal * inside + br, style)

        now = datetime.datetime.now().astimezone()
        screen.erase()
        capacity = min(len(choices), (height - 10) // 2)
        entry, available = choices[selected]
        title = truncate_cells(heading, width - 1) if expunge else heading
        line(0, title, curses.A_BOLD, column=0, span=width - 1)
        path_width = min(longest_path, inside - AGE_WIDTH - 12)
        versions = version_rows(
            choices, selected, marked, capacity, now, checked, blocked, paths=paths, path_width=path_width,
        )
        details = version_details(entry, now)
        if expunge and entry.directory:
            details[0] = "Directory contents included"
        if not available and expunge:
            details[0] = "Volume unavailable"
        elif selected in blocked:
            details[0] = blocked[selected]
        detail_width = max(map(text_width, details))
        widest_version = max(text_width(text) for _, _, text in versions)
        gap = EXPUNGE_PANEL_GAP if expunge else 0
        beside = widest_version + detail_width + gap + 4 <= inside
        if not beside:
            wrapped = [part for text in details for part in textwrap.wrap(
                text, width=inside - 2, subsequent_indent="    ",
            )]
            if len(wrapped) <= height - 9:
                details = wrapped
            capacity = min(capacity, height - 8 - len(details))
            if capacity != len(versions):
                versions = version_rows(
                    choices, selected, marked, capacity, now, checked, blocked, paths=paths, path_width=path_width,
                )
            detail_width = min(inside - 2, max(map(text_width, details)))
        list_bottom = 2 + capacity
        selected_row = 2 + selected - versions[0][0]
        if beside:
            detail_row = max(2, min(selected_row - len(details) // 2, list_bottom - len(details)))
        else:
            detail_row = list_bottom
        panel_width = detail_width + 2
        detail_column = inside - panel_width + 1
        connector_column = inside - 3
        version_width = detail_column - gap - 1 if beside else inside - 1
        versions_bottom = max(list_bottom, detail_row + len(details))
        preview_top = versions_bottom + 1
        preview_bottom = height - 3
        list_title = f"Dumpster ({len(checked)} marked)" if expunge else "Versions"
        frame(1, versions_bottom, list_title, not preview_focus)
        image = comparison.image
        if image is not None and image.marked is not None:
            mode = "b" if absolute_image else "a"
            title = f"Image diff {mode} · scale {2 ** image_exponent:g}"
        elif image is not None:
            title = f"Image · {image.focused.original_width} × {image.focused.original_height}"
        elif expunge:
            title = comparison_title
        elif selected == marked:
            title = f"Version #{selected + 1} (marked)"
        else:
            title = f"Diff #{marked + 1} → #{selected + 1}"
        frame(preview_top, preview_bottom, title, preview_focus)
        selected_role = "expunge_focus" if expunge else "selected"
        for row, (index, arrow, text) in enumerate(versions, start=2):
            if selected == index:
                role = selected_role
            elif expunge and index in checked:
                role = "expunge"
            else:
                role = "marked" if not expunge and marked == index else "context"
            style = colors[role]
            span = version_width
            if row == selected_row:
                span = detail_column - 1 if beside else inside
            elif not beside and row > selected_row:
                span = connector_column - 1
            line(row, text, style, span=span, rgb=EXPUNGE_RGB.get(role))
            if not expunge and selected == marked == index:
                line(row, arrow, colors["marked"], span=4)
        highlight = colors[selected_role]
        highlight_rgb = EXPUNGE_RGB.get(selected_role)
        if not beside:
            for row in range(selected_row + 1, detail_row):
                line(row, " ", highlight, column=connector_column, span=1, rgb=highlight_rgb)
        for row, text in enumerate(details, start=detail_row):
            padded = f" {fit_cells(text, detail_width)} "
            line(row, padded, highlight, column=detail_column, span=panel_width, rgb=highlight_rgb)
        visible_rows = preview_bottom - preview_top - 1
        if image is not None and visible_rows > 0:
            key = inside, visible_rows, image_exponent, absolute_image
            if key != image_key:
                raster = image.pixels(inside, visible_rows * 2, 2 ** image_exponent, absolute_image)
                image_key = key
            draw_image(screen, raster, preview_top + 1, visible_rows, inside, rgb_output if truecolor else None)
        if image is None and layout_width != inside:
            rows, headers = preview_layout(comparison, inside)
            positions = [position for position, _ in headers]
            active = min(active, max(0, len(headers) - 1))
            layout_width = inside
        if image is None:
            maximum = max(0, len(rows) - visible_rows)
            offset = min(offset, maximum)
            target = headers[active][1] if headers and preview_focus else None
            for row, (index, parts) in enumerate(rows[offset : offset + visible_rows], start=preview_top + 1):
                if index is not None:
                    parts = section_heading(comparison, index, index == target)
                for column, text, role in diff_cells(parts, inside):
                    style = colors.get(role, colors[role.removesuffix("_accent")])
                    screen.addstr(row, column + 1, text, style)
                    if truecolor and role in diff_rgb:
                        rgb_output.append(rgb_cell_output(row, column + 1, text, diff_rgb[role]))
        if preview_focus:
            list_label = "entries" if expunge else "versions"
            action = "cancel" if expunge else "skip"
            if image is not None:
                controls = "  ↑/↓ scale  ←/→ mode" if image.marked is not None else ""
                line(height - 2, f"Tab {list_label}{controls}")
                line(height - 1, status or f"o open  q {action}")
            else:
                line(height - 2, f"Tab {list_label}  ↑/↓ scroll  ←/→ section")
                line(height - 1, status or f"Space/Enter fold  o open  q {action}")
        else:
            line(height - 2, "Tab preview  ↑/← previous  ↓/→ next  o open")
            footer = "Space check  Enter review  q cancel" if expunge else "Space mark  Enter restore  q skip"
            line(height - 1, status or footer)
        if rgb_output:
            # Let curses lay out the screen, then repaint the RGB colors.
            screen.refresh()
            paint_rgb(rgb_output)
        key = screen.getch()
        status = ""
        if key in (ord("q"), 27):
            return None
        if key == ord("o"):
            try:
                status = open_version(entry, available)
            except (OSError, ValueError) as error:
                status = error_message(error)
            continue
        if key == 9:
            preview_focus = not preview_focus
            continue
        enter = key in (10, 13, curses.KEY_ENTER)
        if preview_focus:
            if image is not None:
                if image.marked is not None:
                    if key == curses.KEY_UP:
                        image_exponent = min(8, image_exponent + 1)
                    elif key == curses.KEY_DOWN:
                        image_exponent = max(-8, image_exponent - 1)
                    elif key in (curses.KEY_LEFT, curses.KEY_RIGHT):
                        absolute_image = not absolute_image
                continue
            if key in (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE):
                step = visible_rows if key in (curses.KEY_PPAGE, curses.KEY_NPAGE) else 1
                direction = 1 if key in (curses.KEY_DOWN, curses.KEY_NPAGE) else -1
                offset = min(maximum, max(0, offset + direction * step))
                active = max(0, bisect_right(positions, offset) - 1)
            elif headers and key in (curses.KEY_LEFT, curses.KEY_RIGHT):
                direction = 1 if key == curses.KEY_RIGHT else -1
                active = min(len(headers) - 1, max(0, active + direction))
                offset = positions[active]
            elif headers and (enter or key == ord(" ")):
                section = comparison.sections[headers[active][1]]
                section.expanded = not section.expanded
                offset = positions[active]
                layout_width = None
            continue

        if expunge and enter:
            if checked:
                selected_indices = sorted(checked)
                if confirm_expunge(screen, [choices[index][0] for index in selected_indices], colors, truecolor):
                    return selected_indices
                screen.clearok(True)
            continue
        if expunge and key == ord(" "):
            if available and selected not in blocked:
                checked.symmetric_difference_update((selected,))
            continue
        if not expunge and enter and available:
            return entry
        if key in (curses.KEY_UP, curses.KEY_LEFT, curses.KEY_DOWN, curses.KEY_RIGHT):
            direction = 1 if key in (curses.KEY_DOWN, curses.KEY_RIGHT) else -1
            next_selection = min(len(choices) - 1, max(0, selected + direction))
            if next_selection == selected:
                continue
            selected = next_selection
        elif not expunge and key in (ord(" "), ord("m")):
            marked = selected
        else:
            continue
        if expunge:
            comparison_title, comparison = expunge_preview(choices[selected])
        else:
            comparison = picker_diff(choices, marked, selected)
        if image is not None or comparison.image is not None:
            screen.clearok(True)
        image_key = None
        layout_width = None
        offset = active = 0
