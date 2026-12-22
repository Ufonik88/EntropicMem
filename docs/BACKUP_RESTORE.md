# EntropicMem Backup & Restore

## Encryption at rest (`entropicmem security enable`)

`security enable` encrypts the whole store directory, not only `memory.db`:

1. It checkpoints `memory.db`'s WAL (so committed WAL pages travel inside the
   ciphertext) and stages ciphertexts for `memory.db` (+ `-wal`/`-shm` when
   present), every regular file under the configured vault path (not only the
   default `<db dir>/vault`), and every file under `backups/`.
2. Only after the ciphertexts, `.salt` and `.encrypted` marker are durable does
   it remove the plaintext originals and delete the derived `index.db` (with
   its `-wal`/`-shm`). The index is rebuilt with `entropicmem index refresh`
   after decryption.
3. It prints what was covered: database, vault path/file count, backup
   file count, and whether `index.db` was removed.
4. A failure before the marker is committed leaves the originals untouched.

While the `.encrypted` marker exists, `store_kind`, `MemoryEngine`/`open_db`
and the MCP `build_provider` refuse to open or create the store with one clear
error. The Hermes provider still initializes but fails soft: one WARNING, no
memory, no new plaintext database. **Note:** this means an encrypted store
must be decrypted (`security disable`) before any provider or CLI command can
use it.

`security disable` validates the passphrase before touching anything. If a
plaintext `memory.db` already exists beside the ciphertext, it stops and tells
you rather than overwriting it — move that file aside and retry. A successful
disable restores the database, vault and backup files and removes the marker.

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

`security enable` encrypts the files under `backups/` along with the live
store; `security disable` restores them. A snapshot taken before encryption or
after decryption is plaintext and is protected only by directory permissions
(mode 0700/0600).

## Game day checklist

- [ ] Decrypt succeeds with the backup key
- [ ] `PRAGMA integrity_check` = ok
- [ ] Fact count within expected range
- [ ] Vault note sample opens
- [ ] `python3 ~/.hermes/plugins/entropicmem/scripts/entropicmem.py memory stats` OK after cutover
