# Dumpster storage

Statement ids: complete

## Archiving

* {#s-b8vs5z <m-k9w3v2} Each successful removal creates a distinct recovery entry for its archived payload.
* {#s-m3hz5b <m-k9w3v2} When the dumpster cannot establish a private location for a removal, the source remains at its original path.
* {#s-z5fm3c <m-k9w3v2} A payload on a volume other than the main dumpster volume is archived on its own volume.

## Recovery

* {#s-h7t4zk <m-k9w3v2} A successful replacement during recovery saves the displaced live file as a recoverable version.
* {#s-c8q4yx <m-k9w3v2} A failed replacement leaves the live file at its original path and the chosen version in the dumpster.
* {#s-u7j4mv <m-k9w3v2} Restoring an archived directory preserves its inode.
* {#s-v6n2gq <m-k9w3v2} An archived child can be restored into its existing original parent directory.
* {#s-t3pv8r <m-k9w3v2} Literal recovery treats wildcard characters in an original filename as ordinary characters.
* {#s-y7md6c <m-k9w3v2} Recovery refuses to restore through a symbolic link that replaced the original parent directory.

## Snapshots

* {#s-q6fs2k <m-k9w3v2} A snapshot preserves the captured file contents when the live file is edited later.
* {#s-p8wb4t <m-k9w3v2} Taking a snapshot leaves the live file's inode in place.
* {#s-j5cs8v <m-k9w3v2} A snapshot of a symbolic link preserves its target text, including a dangling target.

## Permanent removal

* {#s-f3tn7p <m-k9w3v2} Expunge refuses an archived payload whose filesystem identity differs from the selected payload.
* {#s-w7cd4r <m-k9w3v2} Expunging a nonempty archived directory requires recursive removal permission.
* {#s-k6qs3x <m-k9w3v2} Expunging an archived directory leaves the targets of symbolic links inside it untouched.
