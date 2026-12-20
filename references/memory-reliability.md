# Memory backup, recovery, and consistency checks

Basic Memory is the default formal knowledge and research-decision source.
Keep evidence, applicable scope, and provenance linked to original results.
Wiki is an on-demand presentation and reading layer. Resolve conflicts or
unverified source versions against formal memory. Pause new Wiki creation,
including automatic creation during new-project onboarding, unless explicitly
authorized. Preserve existing Wiki content, history and access routes.

## Configure a private off-host target

The backup tools are Linux server-side tools in the checkout's
`tools/memory-reliability/` directory. They are not installed by copying the
standalone skill. Use the actual checkout and deployment configuration; the
examples below intentionally require operator-supplied values. Verify that the
target is truly independent storage, exists, is writable, and is not the source
filesystem. Target mount source/type/mountpoint are explicit, and NFS must be
hard mounted. `--state` is a private local state directory (its parent must
exist), holding an independent manifest digest and local backup lock. Never
publish runtime snapshots, manifests or private notes to a public repository.

```bash
python "$REPO_ROOT/tools/memory-reliability/memory_backup.py" backup \
  --source "$NOTE_ROOT" --scope all --target "$BACKUP_TARGET" \
  --state "$BACKUP_STATE" --mount-source "$BACKUP_EXPORT" \
  --mount-fstype "$BACKUP_FSTYPE" --mountpoint "$BACKUP_MOUNT"

python "$REPO_ROOT/tools/memory-reliability/history_db_backup.py" backup \
  --repo "$MEMORY_REPO" --database "$BASIC_MEMORY_DB" \
  --service-unit "$BASIC_MEMORY_UNIT" --application-version "$BASIC_MEMORY_VERSION" \
  --target "$BACKUP_TARGET" --state "$BACKUP_STATE" \
  --mount-source "$BACKUP_EXPORT" --mount-fstype "$BACKUP_FSTYPE" \
  --mountpoint "$BACKUP_MOUNT" --sqlite-extension "$SQLITE_EXTENSION"
```

The SQLite extension is required when the actual database depends on it. The
operator may omit the extension flag for an ordinary SQLite database. An NFS
numeric owner mapping can be specified with `--target-owner-uid` only after
the mount/permissions have been verified. The two tools share the local lock.
Each writes complete immutable generations, preserving previous generations on
failure. File snapshots include untracked/ignored formal note files and exclude
enumerated credential/runtime paths and Git internals. Any unknown symlink or
directory traversal failure aborts capture. Exclusions are recorded privately.
Backups do not delete older generations; configure retention and capacity review
separately.

SQLite uses the online backup API with a read-only live connection; never copy
an active WAL database or use immutable mode on the live source. The frozen
copy uses DELETE journal mode and carries its verified extension dependency.
Git captures reachable refs and linked worktree HEADs. Unreachable objects,
prior reflog entries, external LFS objects, and submodule repositories are
outside the bundle scope. Source files, Git, and DB captures are separate
points in time, not one cross-store transaction.

## Restore rehearsal

Use an independently recorded manifest SHA-256, never one newly calculated
from the same snapshot being checked. Restore into a fresh private directory,
ideally through an independent host/client. The tools verify the full manifest
and artifact set before publishing the new destination; they do not restore
into a live service or replace an existing directory.

```bash
python "$REPO_ROOT/tools/memory-reliability/memory_backup.py" restore \
  --snapshot "$FILE_SNAPSHOT" --destination "$NEW_FILE_RESTORE" \
  --manifest-sha256 "$FILE_MANIFEST_SHA" --target "$BACKUP_TARGET" \
  --mount-source "$BACKUP_EXPORT" --mount-fstype "$BACKUP_FSTYPE" --mountpoint "$BACKUP_MOUNT"

python "$REPO_ROOT/tools/memory-reliability/history_db_backup.py" restore \
  --snapshot "$HISTORY_SNAPSHOT" --destination "$NEW_HISTORY_RESTORE" \
  --manifest-sha256 "$HISTORY_MANIFEST_SHA" --target "$BACKUP_TARGET" \
  --mount-source "$BACKUP_EXPORT" --mount-fstype "$BACKUP_FSTYPE" --mountpoint "$BACKUP_MOUNT"
```

Current companion generations store the verified extension. Earlier generations
that record its hash without storing the binary require an explicit matching
`--sqlite-extension`. Check Git refs, reachable history and `fsck`, SQLite
integrity, project/table counts, and native Basic Memory readback using a
disposable project/database mapping with production paths inaccessible and
writeback/network disabled. A successful isolated restore is not authorization
to replace production data. Keep secret-bearing original application config out
of the published repository; recover required settings through the operator's
approved secure configuration process.

## Read-only consistency report

The checker requires Python and PyYAML. Supply the selected note directory and
its project prefix; optional native MCP readback uses the deployed project
UUID and explicit sample paths. Report directories must be private.

```bash
python "$REPO_ROOT/tools/memory-reliability/memory_check.py" \
  --root "$PROJECT_NOTE_ROOT" --project-prefix "projects/example" \
  --report-dir "$REPORT_DIR"
```

To opt into index readback, also supply `--mcp-url`, `--project-id`, and one
or more `--sample` relative note paths. No skipped or failed index check is
reported as verified. Orphan/unresolved-link and missing-metadata counts are
diagnostic leads only; never automatically rewrite or delete formal notes.

For a configured daily backup timer, verify its effective unit and schedule.
Manual service execution establishes the execution path only. A real natural
trigger needs an advancing timer `LastTriggerUSec`, a distinct invocation ID,
journal evidence of all steps and their success, independently matching
manifest records, and an actual restore rehearsal. Keep a pending status until
those conditions are observed. Do not automatically install or restart units.
