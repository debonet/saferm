# Command behavior

Statement ids: complete

## Removal

* {#s-8w3fm2 <m-k9w3v2} When both `-f` and `-i` are supplied to `saferemove`, the last of those options controls per-item prompting.
* {#s-k3sj7v <m-k9w3v2} With effective `-f`, `saferemove` skips missing operands without a removal error.
* {#s-q8x2mv <m-k9w3v2} The `-d` option permits `saferemove` to archive an empty directory.
* {#s-6qr8jh <m-k9w3v2} With `-I` and at least four existing operands, `saferemove` requests one batch confirmation before processing the operands.
* {#s-t7p2mn <m-k9w3v2} With `-I` and a recursive directory operand, `saferemove` requests batch confirmation even when fewer than four operands exist.
* {#s-j4km8q <m-k9w3v2} With `-v`, `saferemove` prints the path of each successfully archived item.
* {#s-d7zm3q <m-k9w3v2} `saferemove` refuses the filesystem root, including when a trailing slash follows a symbolic link to that root.
* {#s-v2hk8z <m-k9w3v2} `saferemove` refuses operands whose final path component is `.` or `..`.
* {#s-w6q2dx <m-k9w3v2} When `saferemove` refuses a protected operand, it still attempts ordinary operands in the same invocation.

## Recovery and command names

* {#s-x5nk7q <m-k9w3v2} `saferemove` and `saferecover` treat leading-dash names after `--`, including `--help`, as path operands.
* {#s-d3mv7k <m-k9w3v2} Recovery patterns match archived original paths even when no matching file is live.
* {#s-m8gx3r <m-k9w3v2} Command help identifies the invoked basename in its usage line, including when invoked through a symbolic link.
* {#s-u4cp6n <m-k9w3v2} Command help refers to the canonical manual page when invoked through a different basename.
* {#s-g9vn2x <m-k9w3v2} Command-line error diagnostics use the invoked basename as their prefix.

## Expunge

* {#s-h3xb8q <m-k9w3v2} When invoked with a pattern outside an interactive terminal, `safexpunge` reports that a terminal is required and exits with status 2.
* {#s-n6kw4r <m-k9w3v2} In recursive mode, a matched directory version selects its archived descendants from the same removal.
* {#s-f2vp7m <m-k9w3v2} The `-d` option makes an empty archived directory eligible for expunge.
* {#s-p8zn4k <m-k9w3v2} An archived nonempty directory requires recursive mode for expunge even when `-d` is supplied.
* {#s-y5mc3q <m-k9w3v2} If `-i` follows `-f`, the expunge picker starts with every version unchecked.
* {#s-b6xt9m <m-k9w3v2} If `-f` follows `-i`, the expunge picker starts with eligible matching versions checked.
* {#s-c8jr2w <m-k9w3v2} With effective `-f`, expunge ignores unmatched patterns.
* {#s-r4vn7k <m-k9w3v2} Without effective `-f`, expunge reports unmatched patterns as errors.

## Shell installation

* {#s-d9xr4q <m-k9w3v2} The shell installer's dry run leaves the startup file and its backup untouched.
* {#s-v7pk2m <m-k9w3v2} Applying shell settings through a startup-file symbolic link updates its target while preserving the link.
* {#s-j5gn8c <m-k9w3v2} The shell installer preserves the existing startup file's permission bits when applying settings.
* {#s-p6wq9r <m-k9w3v2} On the first edit of an existing startup file, the shell installer saves its original bytes in the corresponding `.saferm.bak` file.
* {#s-m2nv8k <m-k9w3v2} The shell installer creates its backup with mode `0600`.
* {#s-x7tf4v <m-k9w3v2} Applying the same shell settings again leaves the configured startup content byte-for-byte identical.

## Legacy import

* {#s-f5qm8j <m-k9w3v2} Previewing a legacy import leaves the legacy payloads and destination dumpster unchanged.
* {#s-t8vx5n <m-k9w3v2} Applying a legacy import makes each successfully moved payload recoverable at its recorded original path.
* {#s-k7bm4p <m-k9w3v2} A successful legacy payload move removes that payload's legacy sidecar.
* {#s-w3jp8c <m-k9w3v2} Legacy import leaves a sidecar with no matching payload in the legacy directory.
* {#s-n4zk6r <m-k9w3v2} Legacy import returns status 1 when a record is skipped in preview or apply mode.
