# saferemove

`saferemove` uses the macOS `rm` command line and moves removed files into a private dumpster. `safesnapshot` copies live files into the same dumpster. `saferecover` finds and restores archived versions, and `safexpunge` permanently removes selected versions. The command names `saferm` and `safeexpunge` also work.

## Setup

Requires macOS and Python 3.10 or newer. From the checkout, run the shell installer and open a new shell session.

```sh
./install-shell --apply
./install-shell --shell fish --dry-run
./install-shell --apply --shell zsh --bin-dir "$HOME/.local/bin"
```

The installer detects the calling shell and falls back to `$SHELL`. It supports zsh, Bash, fish, tcsh, csh, ksh, ksh93, mksh, sh, dash, and ash. Use `--shell NAME` to choose a shell explicitly. The aliases use the programs in this checkout by default. Use `--bin-dir` to use an existing installation, or `--dry-run` to see where the installer would make changes.

The installer adds a managed block to each applicable startup file and saves a private `.saferm.bak` next to each existing file it changes for the first time. Re-running the installer updates its own block. Use `man -M "$PWD/man" install-shell` for startup locations, including the `ENV` setup for POSIX sh.

| Default alias | Command |
| --- | --- |
| `rm` | `saferemove` |
| `unrm`, `undel` | `saferecover` |
| `ss` | `safesnapshot` |
| `expunge` | `safexpunge` |
| `delete` | `/bin/rm` for permanent removal |

`rm draft*` and `ss draft*` use the shell's usual filename expansion for live files. The zsh and tcsh/csh aliases pass archive globs through directly, so `undel draft*` and `expunge draft*` work there. In Bash, fish, ksh, and POSIX shells, quote archive globs as in `undel 'draft*'` and `expunge 'draft*'`.

Run a command with no arguments or with `--help` for a short usage summary. For the full reference, run `man COMMAND` or use `man -M "$PWD/man" COMMAND` from the checkout.

## Move items to the dumpster

```sh
rm notes.txt
rm -ri old-tree
rm -- -draft
```

Each move gets its own recovery ID, even for repeated moves from the same path. An ordinary symlink is moved as a link. A trailing slash requires a directory and follows a final symlink. The filesystem root, `.` and `..`, and dumpster paths and their ancestors are protected.

| Option | Behavior |
| --- | --- |
| `-d` | Allow empty directories. |
| `-f` | Skip per-item prompts and ignore missing operands. Overrides an earlier `-i`. |
| `-i` | Prompt before each move and before entering recursive directories. Overrides an earlier `-f`. |
| `-I` | Prompt once for four or more existing operands or any recursive directory operand. Can be combined with `-f` or `-i`. |
| `-R`, `-r` | Move a directory tree recursively. |
| `-v` | Print each path moved. |
| `-x` | Stay on the starting filesystem of each recursive operand. |
| `-P` | Accepted for macOS compatibility. Has no effect. |
| `-W` | Use the native filesystem whiteout operation for nonrecursive operands. Ignored with `-r` or `-R`. |
| `--` | End options, for example before a filename beginning with a dash. |
| `--help` | Show the short usage summary. |

With neither `-f` nor `-i`, an interactive terminal prompts for write-protected items other than symlinks. `saferemove` exits with `0` on success, `1` on a removal error or declined `-I` prompt, `64` for invalid usage, or `130` on keyboard interruption.

## Save a snapshot

```sh
ss notes.txt
ss draft.txt outline.txt
safesnapshot -- -draft
undel --list notes.txt
```

Each snapshot adds an independent version to the dumpster with its own recovery ID. The original stays at its path, and edits to it leave earlier snapshots intact. Regular files and symbolic links are supported. A symbolic link is copied as a link, including a dangling link. Directories and other file types are rejected. The command tries each operand and reports any failures.

Snapshots appear alongside removed versions in `undel`. Choose a snapshot to restore it, or pass its ID to `undel --id`. When a file already exists at that path, recovery saves the live file in the dumpster before restoring the chosen snapshot.

## Recover files

```sh
rm -- foo
undel foo                     # restore the only version
undel fo*                     # search names in the current directory
undel *                       # restore unique matches and pick among duplicates
undel --list 'fo*'            # show matching versions and IDs
undel --list --anywhere foo   # search all original directories by basename
undel --id ID                 # choose a version by ID or unique ID prefix
undel --literal 'todo[1]'     # treat brackets as part of the name
```

Quote globs when running `saferecover` directly or when using a shell whose recovery alias leaves wildcard expansion enabled. Matching is case-sensitive. A glob matches within one path component and includes dotfiles. Relative paths start in the working directory, and absolute paths match their original location. `--anywhere` searches by basename across all original directories. `--literal` disables wildcard matching. Use `--` before a leading dash.

When several versions match the same path, the terminal picker starts with the live file selected and marked, or the most recently deleted version if the file is absent. Select the live file to keep it, or choose an older version to move the live file to the dumpster before restoring the chosen version. The saved file can then be recovered like any other version. `--id` makes the same replacement when you select an archived version explicitly.

The selected row uses black text on blue. An orange arrow and text identify the marked row on the terminal's default background. The lower pane shows a Git-style unified diff from marked to selected, with old and new line numbers. Deleted lines are pink, added lines are green, and unchanged lines use the terminal's default colors. The number gutters and changed words use stronger shades of the same colors. Light backgrounds use the reference palette. Dark backgrounds use more saturated fills with light text. The picker uses the reported terminal background or checks `COLORFGBG` when no report is available. When the selected version is also marked, the pane shows the file itself.

The Versions list shows the live file and each archived version's relative removal age. Numbers align on the right and units on the left, with one decimal place. The details box repeats the selected version's removal age and shows its modified and created ages, each followed by a full local timestamp such as `2026-12-28  9:15:28 AM`. The box follows the selection on the right, centered on the selected row where space permits. The row's highlight joins directly to the box. In a narrow terminal the box moves below the list, with a blue strip inset from the right edge connecting the two.

The heavier frame shows which area has keyboard focus. Press Tab to switch between the version list and the file or diff. Blue headers fold change hunks or reveal the unchanged lines between them. Long lines wrap, and the picker displays the entire diff within the file size limit.

| Picker key | Version list | File or diff |
| --- | --- | --- |
| ↑ / ↓ | Select the previous or next version. | Scroll one display line. |
| ← / → | Select the previous or next version. | Jump to the previous or next blue section. |
| Space | Mark the selected version. | Toggle the focused blue section. |
| Enter | Restore the selected archive or keep the live file. | Toggle the focused blue section. |
| Page Up / Page Down | | Scroll a page. |

In the version list, `m` also marks the selected version. Press `q` or Esc from either frame to skip the path.

The framed text preview displays up to 2 MB. Text diffs require Git and two regular files up to 2 MB each. The picker also displays [images and binary sizes](#image-and-binary-previews). Use `--plain` for the numbered picker. Enter a version number to select it, `v NUMBER` to preview up to 12,000 bytes, `d FIRST SECOND` to compare, or `q` to skip. Without an interactive terminal, use `--list` and `--id` to choose one version of an ambiguous path. `--list` shows archived versions and full timestamps with the UTC offset. Without a pattern, it defaults to `*`. You can combine `--list` and `--id` to inspect one entry.

An existing directory blocks replacement. Restoring a removed directory also restores the descendants removed with that version. To recover an individual entry whose parent is missing, restore the parent or create its directory first. `saferecover` returns `0` on success, `1` for no match, an ambiguous noninteractive selection or a recovery error, `2` for invalid usage, or `130` on keyboard interruption.

## Expunge archived versions

With no arguments, `expunge` prints help and exits. Run `expunge --all` in an interactive terminal to browse the entire dumpster, including snapshots. With `--all` and no patterns, every row starts unchecked. Each row represents one archived version. Disconnected volumes appear as unavailable. Live files stay in place.

```sh
expunge --all
expunge draft*
expunge -rv old-tree
safexpunge 'draft*' '/path/to/notes.txt'
```

Patterns limit the picker to matching original paths and check their eligible versions. Use `--all` with patterns to browse everything with only the matches checked. Use absolute paths or paths relative to the current directory. Globs are case-sensitive, match within a single path component, and include dotfiles. Quote globs when calling `safexpunge` directly or when using a shell whose `expunge` alias leaves wildcard expansion enabled. Use `--` before a leading dash.

| Option | Behavior |
| --- | --- |
| `-r`, `-R` | Allow nonempty archived directories. A matching directory brings in its descendants from the same removal. |
| `-d` | Allow empty archived directories. |
| `-f` | Ignore unmatched patterns. Overrides an earlier `-i`. |
| `-i` | Start with every row unchecked for individual review. Overrides an earlier `-f`. |
| `-I` | Use the batch confirmation required for every expunge. |
| `-v` | Print the original path and ID of each expunged archive. |
| `-x` | Stay on the starting filesystem when expanding a recursive match. |
| `-P` | Accepted for macOS compatibility. Has no effect. |

The picker shows original paths relative to the common directory in the `From` heading. The focused row and its timestamp panel share a pink highlight. Checked rows outside the focus use white text on red. In a wide terminal, the pink highlight runs across the gap from the focused row to its timestamps. In a narrow terminal, the timestamps sit below the list and connect through an inset pink strip.

The lower pane compares the selected archive with the live file while the live file exists. It shows a unified diff for eligible text files, or uses the image and binary previews below. With no live file, it previews the selected archive itself.

| Picker key | Entry list | File or diff |
| --- | --- | --- |
| Tab | Focus the preview. | Focus the list. |
| ↑ / ↓ | Select the previous or next entry. | Scroll one display line. |
| ← / → | Select the previous or next entry. | Jump to the previous or next blue section. |
| Space | Check or uncheck the selected entry. | Toggle the focused blue section. |
| Enter | Review the checked entries. | Toggle the focused blue section. |
| Page Up / Page Down | | Scroll a page. |

The centered confirmation dialog dims the picker behind it. The top panel lists checked entries relative to their common directory. Use the arrow keys or Page Up and Page Down to scroll. The red panel below asks you to type the exact count and press Enter to expunge them. The count is required even with `-f`. Esc returns to the picker with the same checks. From the picker, press `q` or Esc to cancel.

An archived directory includes any contents stored inside that entry. Each separately archived child has its own check and counts as one entry. Expunged entries are gone from the dumpster and can no longer be restored with `undel`.

### Image and binary previews

Both pickers display images decoded by macOS ImageIO, including PNG, JPEG, GIF, and HEIC. The preview uses the first frame. If both versions are images, they share one fit scale, keep their aspect ratios, and line up at the top left. Black fills pixels outside the smaller image.

Press Tab to focus the preview. Up doubles the image diff scale and Down halves it, starting at ½. Left or Right switches between the two modes. Each output channel is clipped to the range 0–255.

- Mode a shows `scale × (focused − marked) + 127`.
- Mode b shows `2 × scale × abs(focused − marked)`.

Other binary previews show the focused file size in bytes. A comparison also shows the reference size and the signed difference, focused minus reference.

Press `o` to open the focused regular file in its associated application. The live version opens at its original path. An archived version opens from a private read-only temporary copy with its original filename. The copy can stay open after you exit the picker, and the archive retains its original permissions and hard links.

## Dumpster

The index and file contents live in `~/.local/share/saferm` by default. Set `SAFERM_DUMPSTER` to use a different private directory or set `XDG_DATA_HOME` to change the default data directory.

Moves keep the original filesystem objects. A file on another volume is stored in a private `.saferm-<uid>` directory on that volume, with an entry in the main index. If the volume offers no writable private location or cannot perform an exclusive rename, removal fails for that item. Reconnect a detached volume at its original mount point to recover its files.

Hard links and open file handles keep referring to the same filesystem objects after a move.

## Migrate an old dumpster

```sh
./migrate-legacy-dumpster --from "$HOME/.dumpster"   # preview ~/.dumpster
./migrate-legacy-dumpster --legacy-absolute         # preview the old zsh absolute-path convention
./migrate-legacy-dumpster --apply                   # move the valid payloads
```

Use `--from DIRECTORY` for another legacy location. If the preview with `--legacy-absolute` shows the correct target paths, pass that option with `--apply`. The importer leaves missing or ambiguous records in the legacy directory and reports them. After a successful move it removes the corresponding sidecar. A preview or import with skipped records exits with status `1`. See `man -M "$PWD/man" migrate-legacy-dumpster` for the full reference. You can remove the migration script after the import.

## Tests

On Apple Silicon, use Tart 2.43 or newer and run the suite in a disposable macOS guest.

```sh
python3 tests/run-vm.py
```

The runner copies the test sources into a fresh guest through the Tart guest agent. It gives the guest no shared host folders or disks and drops its Ethernet traffic. The first run downloads the Tahoe base image. The image cache and boot logs live under `./tmp/saferm-vm-tools`, and the runner discards the guest after the suite.

Inside the VM, the runner attaches two disposable APFS volumes. A macOS sandbox limits filesystem writes to those volumes and puts the test home, temporary files, and dumpster on them. Before running the suite, it checks that both the test process and a child can write inside the fixture and that attempts to delete or rename sacrificial files outside it fail. The suite requires a verified macOS guest and a passing containment check.

With Concord and `uv` installed, run `make spec-coverage` to measure Python runtime coverage. The target stages the Python test dependencies under `./tmp`, runs pytest in the same disposable guest, and returns coverage and test attribution to Concord. Run `make spec-coverage ARGS=--report` to read the latest measurement and `make validate` to check the gate.
