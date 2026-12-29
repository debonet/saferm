"""Set up the saferemove aliases in an interactive shell."""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from modules.commands._cli import UsageParser


PROJECT = Path(__file__).resolve().parents[2]
SUPPORTED = ("zsh", "bash", "fish", "tcsh", "csh", "ksh", "ksh93", "mksh", "sh", "dash", "ash")
COMMANDS = ("saferemove", "saferecover", "safesnapshot", "safexpunge")


def shell_name(value):
    return Path(value).name.lstrip("-")


def current_shell():
    try:
        caller = subprocess.run(
            ["/bin/ps", "-p", str(os.getppid()), "-o", "comm="],
            capture_output=True, text=True, check=True, timeout=2,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        caller = ""
    name = shell_name(caller)
    return name if name in SUPPORTED else shell_name(os.environ.get("SHELL", ""))


def env_startup(default):
    value = os.environ.get("ENV")
    if not value:
        return default
    value = os.path.expandvars(value)
    if any(char in value for char in "$`"):
        raise ValueError("ENV contains a shell expression. Set it to a startup file path for this install.")
    return Path(value).expanduser().absolute()


def startup_files(shell, home):
    if shell == "zsh":
        config = Path(os.environ.get("ZDOTDIR") or home).expanduser()
        return [config / ".zshrc"], "zsh", False
    if shell == "bash":
        profiles = [home / name for name in (".bash_profile", ".bash_login", ".profile")]
        login = next((path for path in profiles if os.path.lexists(path)), profiles[0])
        return [home / ".bashrc", login], "sh", False
    if shell == "fish":
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config").expanduser()
        return [config / "fish" / "config.fish"], "fish", False
    if shell in ("tcsh", "csh"):
        tcsh = home / ".tcshrc"
        csh = home / ".cshrc"
        if os.path.lexists(tcsh) and (shell == "tcsh" or sys.platform == "darwin"):
            return [tcsh], "tcsh", False
        return [csh if shell == "csh" or os.path.lexists(csh) else tcsh], "tcsh", False
    if shell in ("ksh", "ksh93", "mksh"):
        filename = ".mkshrc" if shell == "mksh" else ".kshrc"
        return [env_startup(home / filename)], "sh", False
    return [env_startup(home / ".shrc")], "sh", not os.environ.get("ENV")


def integration(syntax, bin_dir):
    template = PROJECT / "shell" / f"aliases.{syntax}"
    aliases = [line for line in template.read_text().splitlines()
               if not line.lstrip().startswith("#")]
    path = shlex.quote(str(bin_dir))
    if syntax == "fish":
        # Inside fish single quotes, apostrophes and backslashes can be escaped.
        path = "'" + str(bin_dir).replace("\\", "\\\\").replace("'", "\\'") + "'"
        return [
            "if status is-interactive",
            f"    contains -- {path} $PATH; or set -gx PATH {path} $PATH",
            *("    " + alias for alias in aliases),
            "end",
        ]
    if syntax == "tcsh":
        path = shlex.quote(str(bin_dir).replace("!", "\\!"))
        return [
            "if ( $?prompt ) then",
            f'    if ( ":${{PATH}}:" !~ *:{path}:* ) then',
            f"        set path = ( {path} $path:q )",
            "    endif",
            *("    " + alias for alias in aliases),
            "endif",
        ]
    return [
        "case $- in",
        "    *i*)",
        '        case ":${PATH-}:" in',
        f"            *:{path}:*) ;;",
        f'            *) export PATH={path}${{PATH:+:"$PATH"}} ;;',
        "        esac",
        *("        " + alias for alias in aliases),
        "        ;;",
        "esac",
    ]


def with_block(original, tag, body):
    start, end = (f"# {marker} saferm shell setup ({tag}) {marker}".encode()
                  for marker in (">>>", "<<<"))
    lines = original.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.rstrip(b"\r\n") == start]
    ends = [i for i, line in enumerate(lines) if line.rstrip(b"\r\n") == end]
    newline = b"\r\n" if lines and lines[0].endswith(b"\r\n") else b"\n"
    block = newline.join([start, *(os.fsencode(line) for line in body), end, b""])
    if not starts and not ends:
        separator = b"" if not original or original.endswith(newline * 2) else newline
        if original and not original.endswith(newline):
            separator = newline * 2
        return original + separator + block
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise ValueError(f"malformed managed shell block for {tag}")
    return b"".join(lines[:starts[0]]) + block + b"".join(lines[ends[0] + 1:])


def main():
    parser = UsageParser(
        "install-shell", usage="%(prog)s (--apply | --dry-run) [--shell NAME] [--bin-dir DIRECTORY]",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    parser.add_argument("--shell", metavar="NAME")
    parser.add_argument("--bin-dir", type=Path, default=PROJECT)
    options = parser.parse_args()

    shell = shell_name(options.shell) if options.shell else current_shell()
    if shell not in SUPPORTED:
        parser.error(f"unsupported shell {shell!r}. Use --shell with one of {', '.join(SUPPORTED)}")

    try:
        bin_dir = options.bin_dir.expanduser().resolve(strict=True)
        if any(char in str(bin_dir) for char in "\r\n:"):
            raise ValueError("the command directory cannot contain a colon or line break")
        for name in COMMANDS:
            command = bin_dir / name
            if not command.is_file() or not os.access(command, os.X_OK):
                raise ValueError(f"command is missing or not executable at {command}")

        home = Path.home()
        files, syntax, needs_env = startup_files(shell, home)
        tag = "bash" if shell == "bash" else syntax
        body = integration(syntax, bin_dir)
        for path in dict.fromkeys(path.absolute() for path in files):
            edit_startup(path, tag, body, dry_run=options.dry_run)
        if needs_env:
            edit_startup(home / ".profile", "POSIX ENV", [
                'case "${0##*/}" in',
                '    sh|-sh|dash|-dash|ash|-ash) export ENV=${ENV:-"$HOME/.shrc"} ;;',
                "esac",
            ], dry_run=options.dry_run)
    except (OSError, ValueError) as error:
        print(f"{parser.prog}: {error}", file=sys.stderr)
        return 1
    if not options.dry_run:
        print(f"Start a new {shell} session to load the settings.")
    return 0


# @implements s-d9xr4q
# @implements s-v7pk2m
# @implements s-j5gn8c
# @implements s-p6wq9r
# @implements s-m2nv8k
# @implements s-x7tf4v
# @tested-by #ut-iy7w9m
# #im-c113a022
def edit_startup(path, tag, body, *, dry_run):
    if path.is_symlink() and not path.exists():
        raise ValueError(f"startup file is a broken symlink at {path}")
    target = path.resolve()
    if target.exists() and not target.is_file():
        raise ValueError(f"startup file is not a regular file at {target}")
    existing = target.exists()
    original = target.read_bytes() if existing else b""
    changed = with_block(original, tag, body)
    if changed == original:
        print(f"Already configured {path}")
        return
    if dry_run:
        print(f"Would update {path}")
        return

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{target.name}.saferm-", dir=target.parent) as directory:
        stage = Path(directory) / "startup"
        fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(changed)
            stream.flush()
            os.fsync(stream.fileno())
        if existing:
            shutil.copystat(target, stage)
            os.utime(stage)
            # Startup files can contain credentials. Keep the first backup private.
            backup = target.with_name(target.name + ".saferm.bak")
            try:
                fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as saved:
                    saved.write(original)
                print(f"Backed up {path} to {backup}")
        if target.exists() != existing or (existing and target.read_bytes() != original):
            raise OSError(f"startup file changed during installation at {target}")
        os.replace(stage, target)
    print(f"Updated {path}")
