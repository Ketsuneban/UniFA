# UniFA local session API v1

The existing CLI opens one explicitly assigned Linux directory, runs one operation and releases the journal lock. Keep one serial queue per root. Paths are relative, outputs are JSON lines unless documented otherwise. The caller must enforce the account and volume boundary. This is an unprivileged user process.

* `touch PATH` and `put PATH BYTES` publish a new file without replacement. For put, send exactly BYTES on stdin, then EOF. The editor limit is 256 MiB.
* `transfer FROM TO` copies a file or directory into private staging. Consume progress records (`bytes`), then `committed`. SIGTERM requests cancellation before publication. A racing commit can succeed. Use undo for completed items. Space checks are advisory and write errors are authoritative.
* `mark PATH 0|1 TAG` changes the favorite flag and a UTF-8 tag. An empty tag and 0 remove both. `marks` enumerates visible marked objects by identity. `space DIR` totals visible regular file bytes and returns free bytes on this volume.
* `index` then `exact QUERY` matches a case-sensitive literal substring of a basename. The existing `find` expands selected Russian categories and dates. Text indexing remains explicit.
* `handoff PATH SOCKET_FD` accepts an inherited same-user Unix seqpacket socket and passes a single read-only descriptor via SCM_RIGHTS with the record `V1 TYPE`. Only recognized viewer routes are allowed. The consumer must still validate formats, bound decoding and close the descriptor. The record grants no execute or overwrite permission.

The root must be protected from concurrent changes by other principals. Revalidation narrows rename races but cannot exclude all same-UID mutations between syscalls. This is not a multitenant service. No persistent background watcher is required.
