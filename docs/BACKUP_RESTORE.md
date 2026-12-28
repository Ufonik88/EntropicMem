# EntropicMem Backup & Restore

## Encryption at rest (`entropicmem security enable`)

`security enable` encrypts only files EntropicMem explicitly owns:

1. It checkpoints `memory.db`'s WAL (so committed WAL pages travel inside the
   ciphertext) and stages ciphertexts for `memory.db` (+ `-wal`/`-shm` when
   present), EntropicMem-owned vault files (the seeded root/template/Core files,
   generated domain `Index.md` maps, `Core/.history` snapshots, and Markdown
   notes carrying an `entropic_*` frontmatter key or an EntropicMem auto-section
   marker), and owned backups under `backups/` (BackupManager snapshots, legacy
   flat snapshot pairs, v2 `memory_<stamp>.db` copies and pre-migrate/pre-restore
   safety copies). Unrelated Markdown notes, foreign `*.enc` files and hand-made
   files in `backups/` are left untouched.
2. Every destination `.enc` path (and `.salt`/`.encrypted`) is collision-checked
   before the WAL is checkpointed or any file changes; an existing target refuses
   the whole run with nothing modified.
3. Only after the ciphertexts, `.salt` and a version-2 `.encrypted` marker that
   lists every encrypted file are durable does it remove the plaintext originals
   and delete the derived `index.db` (with its `-wal`/`-shm`). The index is
   rebuilt with `entropicmem index refresh` after decryption.
4. It prints what was covered: database, vault path/file count, backup
   file count, and whether `index.db` was removed.
5. A failure before the marker is committed leaves the originals untouched.
   Re-running enable on an already-encrypted store only removes plaintext
   remnants listed by the marker; unrelated plaintext/ciphertext pairs are never
   touched.

While the `.encrypted` marker exists, `store_kind`, `MemoryEngine`/`open_db`
and the MCP `build_provider` refuse to open or create the store with one clear
error. The Hermes provider still initializes but fails soft: one WARNING, no
memory, no new plaintext database. **Note:** this means an encrypted store
must be decrypted (`security disable`) before any provider or CLI command can
use it.

`security disable` validates the passphrase before touching anything, then
refuses if any plaintext restore target already exists (database, owned vault
file or owned backup file), naming the collisions and changing nothing — move
those files aside and retry. Decryption processes the files listed in a
version-2 marker; for legacy version-1 markers (3.0.4 through 3.1.0), which
recorded only a file count, it restores every vault/backup `*.enc` that
decrypts under the legacy key, including user-written notes from the old
encrypted set regardless of author, and leaves foreign `*.enc` files untouched.
Before removing the marker and salt it verifies the legacy marker's file count
is accounted for; if any file is missing, damaged or the marker has no count,
disable refuses and preserves `.encrypted`, `.salt` and every ciphertext for
recovery. With all legacy files accounted for it restores the database, vault
and backup files before removing the marker.

Capsule `export` includes only EntropicMem-owned vault files. Capsule `import`
accepts only owned vault members, refuses a vault member that is not
EntropicMem-owned, and refuses to overwrite an existing vault file with
different content before the pre-import backup or any replacement writes.

## Backup (encrypted)

A scheduled backup job runs the encryption + upload routine:

1. Tar `memory.db`, `index.db`, `vault/`
2. Encrypt with OpenSSL AES-256-CBC (pbkdf2, 200k iter) using key file `~/.hermes/entropicmem/.backup_key` (mode 600; auto-created)
3. Upload only `*.tar.gz.enc` via rclone
4. Keep last 7 local ciphertext archives; delete plaintext tars

Env:

| Var | Default |
|-----|---------|
| `HERMES_HOME` | `~/.hermes` |
| `ENTROPICMEM_BACKUP_KEY_FILE` | `$HERMES_HOME/entropicmem/.backup_key` |
| `RCLONE_REMOTE` | `your-remote` |
| `RCLONE_PATH` | `your/backup/path` |

> Set `RCLONE_REMOTE` and `RCLONE_PATH` to your own rclone remote and backup folder before running the backup job. The placeholders `your-remote` and `your/backup/path` are intentionally not real destinations.

## Restore drill

```bash
# 1. Fetch ciphertext (substitute your remote and path)
rclone copy your-remote:your/backup/path/entropicmem_YYYY-mm-dd_HHMMSS.tar.gz.enc /tmp/

# 2. Decrypt
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 \
  -in /tmp/entropicmem_....tar.gz.enc \
  -out /tmp/entropicmem_restore.tar.gz \
  -pass file:$HOME/.hermes/entropicmem/.backup_key

# 3. Extract to staging (never overwrite live without stop)
mkdir -p /tmp/em-restore && tar -xzf /tmp/entropicmem_restore.tar.gz -C /tmp/em-restore

# 4. Integrity
sqlite3 /tmp/em-restore/entropicmem/memory.db 'PRAGMA integrity_check;'

# 5. Cut over (stop agents first)
systemctl --user stop entropicmem-graph-server.service  # if running
# backup live, then:
# rsync -a /tmp/em-restore/entropicmem/ ~/.hermes/entropicmem/
chmod 700 ~/.hermes/entropicmem
chmod 600 ~/.hermes/entropicmem/*.db
```

## Engine snapshots (v3, `em.store.backup`)

The v3 store's own snapshots are the engine's, not this shell routine's. One
snapshot is a directory:

```
backups/
└── <reason>-<stamp>/
    ├── memory.db        # the fact store (verified, mode 0600)
    ├── index.db         # the vault index, when it exists
    └── manifest.json    # every file: role, sha256, size, counts, user_version
```

`snapshot(reason)` writes it and returns the directory; the pre-3.1 name
`create(reason)` does the same and returns the details. `verify()` re-hashes
every file and re-runs `PRAGMA integrity_check` on each one. Rotation keeps 7
routine plus 5 safety snapshots, counting this layout and the pre-3.1 flat files
(`<reason>-<stamp>.db` beside `<reason>-<stamp>.json`) in one policy; legacy
snapshots stay readable and restorable and are never rewritten.

Drill: `verify()` the snapshot you intend to restore, then `restore()` it. It
refuses a live path without `allow_live=True`, refuses while a provider or MCP
process is running, refuses a snapshot that fails verification, and keeps a
`pre-restore` snapshot of what it replaces. Live sessions are detected through
per-process locks under `<db dir>/live/<pid>-<random>.lock` (held from
`initialize` to `shutdown`; an unlocked file left by a killed process is
cleaned up by the next probe), with the legacy `<db>.lock` still probed.
Capsule `import` uses the same liveness check and removes a target database's
stale `-wal`/`-shm` before atomically replacing it, so a crash-left WAL cannot
replay old data over the imported store. Restore stages every file first and
swaps only when all of them verify, and it never touches an index database the
snapshot does not contain.

`security enable` encrypts owned backup files under `backups/` along with the
live store; `security disable` restores them. Unrelated files in `backups/` are
never encrypted, decrypted or cleaned up. A snapshot taken before encryption or
after decryption is plaintext and is protected only by directory permissions
(mode 0700/0600).

## Game day checklist

- [ ] Decrypt succeeds with the backup key
- [ ] `PRAGMA integrity_check` = ok
- [ ] Fact count within expected range
- [ ] Vault note sample opens
- [ ] `python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py memory stats` OK after cutover
