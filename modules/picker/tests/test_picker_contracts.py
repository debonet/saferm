import curses
import datetime as dt
import io
import stat
import unittest
from contextlib import nullcontext
from pathlib import PurePosixPath
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from modules.picker import _media, _picker


class Screen:
    def __init__(self, keys, height=25, width=110):
        self.keys = iter(keys)
        self.height = height
        self.width = width
        self.frames = []

    def getmaxyx(self):
        return self.height, self.width

    def erase(self):
        self.cells = {}

    def addstr(self, row, column, text, style=0):
        for index, character in enumerate(text, column):
            self.cells[row, index] = character, style

    def getch(self):
        self.frames.append(self.cells)
        return next(self.keys)

    def text(self, frame, row):
        return "".join(
            frame.get((row, column), (" ", 0))[0]
            for column in range(self.width)
        )


def archive(name="draft", relative="one"):
    return SimpleNamespace(
        path=f"/project/{relative}/{name}", payload=f"/archive/{name}",
        directory=False, snapshot=False, removed_ns=1_767_959_700_000_000_000,
        modified_ns=1_767_959_700_000_000_000,
        created_ns=1_767_959_700_000_000_000,
    )


class PickerContracts(unittest.TestCase):
    def render(self, screen, comparison, *, choices=None):
        if choices is None:
            choices = [(archive("reference"), True), (archive("focus"), True)]
        palette = {"selected": 42, "marked": 43, "context": 0, "hunk": 0}
        with patch.multiple(
            _picker, truecolor_terminal=Mock(return_value=False),
            picker_colors=Mock(return_value=palette), picker_diff=comparison,
        ):
            _picker.pick_screen(screen, "draft", choices)

    # @proves s-pi3age
    def test_timestamp_includes_padded_age_and_local_time(self):  # {#ut-piaged}
        local = dt.datetime(2026, 1, 9, 9, 30)
        now = dt.datetime(2026, 1, 9, 12).astimezone()
        nanoseconds = int(local.timestamp()) * 1_000_000_000
        self.assertEqual(
            _picker.picker_timestamp(nanoseconds, now),
            "  2.5 hours   ago (2026-01-09  9:30:00 AM)",
        )

    # @proves s-pi7chk
    def test_review_checks_only_marked_archives(self):  # {#ut-pib0xs}
        choices = [
            (archive(name), True) for name in ("first", "second", "third")
        ]
        rows = _picker.version_rows(
            choices, 0, 0, 3, dt.datetime.now().astimezone(), checked={1, 2},
            paths=("first", "second", "third"), path_width=6,
        )
        self.assertEqual(
            [line[2:5] for _, _, line in rows],
            ["[ ]", "[x]", "[x]"],
        )

    # @proves s-pi3rel
    def test_review_paths_are_relative_to_the_heading(self):  # {#ut-pirelp}
        entries = [archive("first"), archive("second", "two")]
        self.assertEqual(
            _picker.expunge_paths(entries),
            ("From /project/", ["one/first", "two/second"]),
        )

    # @proves s-pi8mdl
    # @proves s-pi5scr
    # @proves s-pi4cnt
    def test_expunge_dialog_centers_scrolls_and_counts(self):  # {#ut-pic0nf}
        keys = iter((curses.KEY_NPAGE, ord("8"), 10, ord("9"), 10))
        windows = []

        def new_window(*bounds):
            window = Mock()
            window.getch.side_effect = lambda: next(keys)
            windows.append((bounds, window))
            return window

        screen = Mock()
        screen.getmaxyx.return_value = 30, 100
        entries = [archive(f"draft-{number}") for number in range(1, 10)]
        palette = {"modal_background": 1, "expunge": 2}
        with patch.multiple(
            curses, newwin=new_window, doupdate=Mock(),
        ):
            self.assertTrue(
                _picker.confirm_expunge(screen, entries, palette, False)
            )

        frames = []
        for (height, width, top, left), window in windows:
            self.assertEqual(
                (top, left), ((30 - height) // 2, (100 - width) // 2),
            )
            frames.append(" ".join(
                call.args[2] for call in window.addstr.call_args_list
            ))
        self.assertEqual(len(frames), 5)
        self.assertNotIn("draft-9", frames[0])
        self.assertIn("draft-9", frames[1])
        self.assertIn("Count did not match. Try again.", frames[3])
        self.assertIn("> 9_", frames[4])

    # @proves s-pi8dif
    def test_text_diff_runs_from_marked_to_focused(self):  # {#ut-pitext}
        first, second = archive("before"), archive("after")
        hunk = "@@ -1 +1 @@"
        with patch.multiple(
            _picker, media_for=Mock(return_value=None),
            difference=Mock(return_value=f"{hunk}\n-obsolete\n+replacement\n"),
            read_regular_file=Mock(return_value=b"replacement\n"),
        ):
            comparison = _picker.picker_diff(
                [(first, True), (second, True)], 0, 1,
            )
            _picker.difference.assert_called_once_with(first, second)
        section, = comparison.sections
        self.assertEqual(section.title, hunk)
        removed, added = [
            "".join(fragment for fragment, _ in row).strip()
            for row in section.rows
        ]
        self.assertTrue(removed.endswith("-obsolete"))
        self.assertTrue(added.endswith("+replacement"))

    # @proves s-pi9bin
    def test_binary_preview_reports_signed_size_delta(self):  # {#ut-pibyte}
        choices = [(archive("reference"), True), (archive("focus"), True)]
        cases = ((1000, 1234, "-234"), (1234, 1000, "+234"))
        for focus, reference, expected in cases:
            with self.subTest(focus=focus), patch.object(
                _picker, "media_for", side_effect=[
                    _media.FileMedia(focus, True, None),
                    _media.FileMedia(reference, True, None),
                ],
            ):
                comparison = _picker.picker_diff(choices, 0, 1)
                section, = comparison.sections
                self.assertIn(
                    [(f" Difference: {expected} bytes", "context")],
                    section.rows,
                )

    # @proves s-pi6drk
    def test_dark_palette_uses_light_text_on_color(self):  # {#ut-pipal8}
        init_pair = Mock()
        with patch.multiple(
            curses, has_colors=Mock(return_value=True), COLORS=256,
            COLOR_PAIRS=12, init_pair=init_pair, color_pair=lambda index: index,
            use_default_colors=Mock(), create=True,
        ):
            styles = _picker.picker_colors(True)
        pairs = {index: (fg, bg) for index, fg, bg in (
            call.args for call in init_pair.call_args_list
        )}
        self.assertEqual(pairs[styles["add"]], (194, 22))
        self.assertEqual(pairs[styles["remove"]], (224, 52))

    # @proves s-pi7pig
    # @proves s-pi7pik
    def test_identical_images_have_uniform_diff_values(self):  # {#ut-piidim}
        rgba = bytes((255, 72, 45, 255, 4, 23, 99, 255))
        image = _media.Raster(2, 1, 2, 1, rgba)
        comparison = _media.ImageComparison(image, image)
        for exponent in range(-8, 9):
            with self.subTest(exponent=exponent):
                signed = comparison.pixels(2, 1, 2 ** exponent, False)
                absolute = comparison.pixels(2, 1, 2 ** exponent, True)
                self.assertEqual(signed, (2, 1, b"\x7f" * 6))
                self.assertEqual(absolute, (2, 1, bytes(6)))

    # @proves s-pi4opn
    def test_archive_view_opens_a_read_only_copy(self):  # {#ut-pic0py}
        entry = archive("report.pdf")
        directory = MagicMock()
        target = Mock()
        directory.__truediv__.return_value = target
        output = io.BytesIO()
        target.open.return_value = nullcontext(output)
        with patch.multiple(
            _media,
            Path=Mock(side_effect=[PurePosixPath(entry.path), directory]),
            open_regular=Mock(return_value=io.BytesIO(b"archive content")),
        ), patch.object(
            _media.tempfile, "mkdtemp", return_value="/viewer",
        ), patch.object(_picker, "launch_associated") as launch:
            self.assertEqual(
                _picker.open_version(entry, True), "Opening read-only copy",
            )
            _media.open_regular.assert_called_once_with(entry.payload)
            launch.assert_called_once_with(target)
        directory.__truediv__.assert_called_once_with("report.pdf")
        self.assertEqual(output.getvalue(), b"archive content")
        target.open.assert_called_once_with("xb")
        target.chmod.assert_called_once_with(stat.S_IRUSR)

    # @proves s-pi5tim
    # @proves s-pi2hlg
    # @proves s-pi2ins
    def test_details_connect_to_focus_at_both_widths(self):  # {#ut-pifrm7}
        choices = [(archive(str(number)), True) for number in range(6)]
        for width, detail_row in ((110, 2), (60, 8)):
            with self.subTest(width=width):
                screen = Screen((curses.KEY_DOWN, ord("q")), width=width)
                self.render(
                    screen, Mock(return_value=_picker.Comparison([])),
                    choices=choices,
                )
                frame = screen.frames[-1]
                column = screen.text(frame, detail_row).index("removed")
                right = width - 3
                self.assertTrue(
                    all(frame[3, x][1] == 42 for x in range(1, right + 1))
                )
                self.assertTrue(
                    all(frame[detail_row, x][1] == 42
                        for x in range(column - 1, right + 1))
                )
                if width == 60:
                    connector = right - 3
                    for row in range(4, detail_row):
                        self.assertEqual(frame[row, connector], (" ", 42))
                        self.assertNotEqual(frame.get((row, right)), (" ", 42))

    # @proves s-pi6mrk
    def test_space_marks_the_focused_version(self):  # {#ut-pimark}
        screen = Screen((curses.KEY_DOWN, ord(" "), ord("q")))
        comparison = Mock(return_value=_picker.Comparison([]))
        self.render(screen, comparison)
        self.assertEqual(
            [call.args[1:] for call in comparison.call_args_list],
            [(0, 0), (0, 1), (1, 1)],
        )

    # @proves s-pi5fcs
    def test_enter_expands_then_folds_the_active_section(self):  # {#ut-pifold}
        section = _picker.PreviewSection(
            "1 unchanged line", gap=(1, 1, 1), expanded=False,
        )
        comparison = Mock(
            return_value=_picker.Comparison([section], ["hidden"]),
        )
        screen = Screen((9, 10, 10, ord("q")))
        self.render(screen, comparison)
        self.assertEqual(
            [
                any("hidden" in screen.text(frame, row)
                    for row in range(screen.height))
                for frame in screen.frames
            ],
            [False, False, True, False],
        )

    # @proves s-pi4img
    # @proves s-pi4mod
    def test_image_keys_scale_and_switch_modes(self):  # {#ut-piimky}
        image = Mock(marked=object())
        image.pixels.return_value = (1, 1, b"\x7f" * 3)
        comparison = Mock(return_value=_picker.Comparison([], image=image))
        screen = Screen((
            9, curses.KEY_UP, curses.KEY_DOWN, curses.KEY_LEFT,
            curses.KEY_RIGHT, ord("q"),
        ))
        self.render(screen, comparison)
        self.assertEqual(
            [call.args[2:] for call in image.pixels.call_args_list],
            [(0.5, False), (1, False), (0.5, False), (0.5, True), (0.5, False)],
        )
