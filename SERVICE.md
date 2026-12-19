# UniFA local session API v1

The existing CLI opens one explicitly assigned Linux directory, runs one operation and releases the journal lock. Keep one serial queue per root. Paths are relative, outputs are JSON lines unless documented otherwise. The caller must enforce the account and volume boundary. This is an unprivileged user process.

* `touch PATH` and `put PATH BYTES` publish a new file without replacement. For put, send exactly BYTES on stdin, then EOF. The editor limit is 256 MiB.
* `transfer FROM TO` copies a file or directory into private staging. Consume progress records (`bytes`), then `committed`. SIGTERM requests cancellation before publication. A racing commit can succeed. Use undo for completed items. Space checks are advisory and write errors are authoritative.
* `mark PATH 0|1 TAG` changes the favorite flag and a UTF-8 tag. An empty tag and 0 remove both. `marks` enumerates visible marked objects by identity. `space DIR` totals visible regular file bytes and returns free bytes on this volume.
* `index` then `exact QUERY` matches a case-sensitive literal substring of a basename. The existing `find` expands selected Russian categories and dates. Text indexing remains explicit.
* `handoff PATH SOCKET_FD` accepts an inherited same-user Unix seqpacket socket and passes a single read-only descriptor via SCM_RIGHTS with the record `V1 TYPE`. Only recognized viewer routes are allowed. The consumer must still validate formats, bound decoding and close the descriptor. The record grants no execute or overwrite permission.

The root must be protected from concurrent changes by other principals. Revalidation narrows rename races but cannot exclude all same-UID mutations between syscalls. This is not a multitenant service. No persistent background watcher is required.

## Workspace operations (v1, additive)

- `query DIR JSON` searches current metadata under DIR. Mode is exact (literal basename substring, case-sensitive, no rewriting) or smart (existing local search). Limit 1–500, Offset 0–1000000. Optional Type, Extension, Tag, Min/Max bytes, Since inclusive and Before exclusive Unix nanoseconds, Hidden, Recursive, Favorite. Zero disables a numeric filter. Each page ends in {"More":bool}. Concurrent edits can shift pages.
- `rename-if FROM TO KEY` binds a same-directory rename to a previously selected object key. Destinations must be absent. Each move has its own undo entry. A batch stops on error without rolling back earlier moves.
- `pack DEST.zip JSON` accepts an array of 1–256 {Path,Key} records from the destination directory. Regular files and directory trees. ZIP STORE, no replacement, 256 MiB/member, 1 GiB total. Private staging plus publication requires temporary space for two copies. The JSON argument is capped at 65536 UTF-8 bytes.

The full-volume duplicates report contains pairs of paths and the shared SHA-256. It never authorizes deletion. Review current objects before changing them.

- `unpack ARCHIVE DEST` streams a ZIP, TAR or gzip-compressed TAR into a new private tree. The existing member, total size and archive limits apply. At most 64 components per entry and 4095 created directories. Names, file types and collision policy are enforced before publication. Existing destinations are refused. One undo record covers the published directory. Ownership, modes, links and executable bits from the archive are never restored.

- `pack DEST.pak JSON` uses an experimental interoperable ZIP STORE profile with directory index, sizes, CRC32 and archive comment `IOMMU-PAK/1 ZIP-STORE`. Unknown versions of this marker are refused. This private engineering choice is provisional pending D-027 format qualification. It provides no authenticity, encryption or package installation.
- `versions PATH` lists the original and latest available private snapshots for the current identity. Use `snapshot PATH` on a regular file up to 16 MiB and `recover PATH original|latest NEWPATH` for a new copy.
- `restore-as TOKEN NEWPATH` restores a trash item under another permitted path, refusing overwrite. `template DEST project|media|study` creates one new tree with four preset subfolders, undoable as a unit.
- Marked records in `list` also report Favorite and Tag. Unmarked records retain the old schema.

## Local session additions

* `home` prepares Desktop, Documents, Downloads, Pictures, Music, Videos and Apps inside the assigned account folder. It lists only usable directories. It never replaces existing files or traverses aliases. Initialization is separate from undo.
* `copy-if FROM TO KEY`, `move-if FROM TO KEY`, `trash-if FROM KEY` and `transfer FROM TO KEY` reject stale selection keys from a previous list. Keys do not grant rights and are not content hashes. The older two-argument transfer is retained for existing clients.
* `annotate PATH KEY JSON` replaces personal metadata. Fields are Favorite (boolean), Tags (up to 12 comma-free labels of up to 96 bytes each), Note (up to 2048 bytes) and Color (red, amber, green, blue, violet, or empty). An empty object clears the annotation. Legacy Tag is the display string. Use query with Favorite for favorites only, marks for all annotated objects.
* `pack` now accepts selected directory trees, including empty directories. Archives share the reader's limits (4096 entries, 64 levels, 256 MiB per file, 1 GiB total). A child forbidden by policy aborts the operation. Explicit file and folder permissions in the archive are private. The desktop never requests a shell or passes process commands.
* `transfer-controlled FROM TO KEY` is the scheduler protocol. The client holds stdin open and sends P to pause and R to resume. EOF or any other byte cancels. The worker checks control between chunks, on tree traversal and before publication. A paused operation retains the volume lock. The initial total is an estimate based on a policy-checked traversal. Speed samples are local and exclude long stalls. Only committed confirms publication after verification.
* `observe DIR` uses a private pipe held open by the client on stdin. The one-byte ready signal R follows release of the volume lock. Each C invalidates the directory listing. Names and content are never sent. Any input or owner disconnect stops observation. A directory move, removal or queue overflow closes the stream. Acquire a new watch and fresh listing after revalidation.

## Granted mounts

The trusted system provider mounts personal directories below the root-owned, non-user-writable directory `/run/unifa-volumes/UID`. Each grant must be a distinct mount. IDs are usb-NAME, net-NAME or cloud-NAME, optionally prefixed by rw- to allow verified export. NAME starts with an ASCII letter or digit and contains up to 48 ASCII letters, digits, dots, underscores or hyphens. The provider owns authentication, credentials, mounting and revocation. Never grant the system root, profile folders or another account. Mount grants with nodev, nosuid and noexec.

* `volumes` returns ID, Kind, Generation and Writable. Unmounted placeholders, aliases and unrecognized names are excluded.
* `volume-list ID GENERATION DIR` reads one relative folder. The grant root is a dot. Nested mounts and symlinks are inaccessible.
* `volume-import ID GENERATION FROM TO KEY` copies a selected item into Files with undo and redo. Export with `volume-export` reverses direction, requires a writable grant and never loads metadata from an external .unifa directory. Publishing requires private 0700 staging, reliable file identity, sync and no-replace rename support. Export does not retain an undo journal on external media. The mount and source identity are rechecked before publication.
