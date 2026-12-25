# Data and privacy

## Where records are stored

The local Python server writes `tracker.json` in its data directory, outside the source repository by default. Keep using the same `--data-dir` when restarting, or the app will appear empty.

The default directory is `~/.mollychess`. On first launch, if no records exist there, MollyChess copies the old default `~/.woodpecker-tracker/tracker.json` and leaves the original untouched. Stop the old app before migration and avoid using it afterward. An existing MollyChess file is never overwritten, and custom data directories are not automatically migrated.

Records are local and unencrypted. Anyone who can access that directory or the local service may be able to read or change them. The service listens on the loopback interface and is not designed to be exposed publicly.

## Backups and exports

- **Export backup** downloads a JSON copy suitable for restoring the app state.
- **Export XLSX** creates a workbook containing all sets' cycles and exercises, Rapid games, and rating snapshots. The first sheet, **Recorded exercises**, contains rows with a solve time, score, maximum, or legacy note; **Exercises** also includes planned and empty rows. Cycle and exercise rows include the set ID and name. Exercise rows retain their original per-cycle notes and include the shared puzzle motifs as a JSON array, including any legacy fallback.
- **Restore backup** replaces current app data after confirmation. It accepts a JSON backup, not the XLSX export.

JSON backups include imported puzzle positions, cached recent games and PGNs, saved game reviews and notes, journal entries, and links between journal entries and reviewed positions. The XLSX export does not include recent game PGNs, puzzle positions, game reviews or journal entries.

Export filenames include the local date (`DDMMYY`), the selected cycle, and its scored exercise ranges in the selected set. For example, `E00010008` means Easy exercises 1–8; `I` and `A` identify Intermediate and Advanced exercises, and `X` denotes numbers outside the book's ranges. Separate ranges are listed individually; very long lists end in `more`. A score of zero counts as scored. If none are scored, the name says `no-scored`. The filename describes the selected set and cycle only: **both exports still include all sets and cycles**.

Save any unsaved cycle and exercise changes, and stop active timers, before exporting. Store backups in a safe location.

Existing single-set records and older JSON backups are migrated to a set without discarding training or Chess.com data.

If two tabs have the app open, a stale save is rejected rather than silently overwriting newer records. Copy any unsaved edits before reloading the stale tab.

## Network and hosting

The app contacts Chess.com automatically for a connected Rapid username at training milestones, and contacts Chess.com or Lichess when you manually refresh recent games for analysis. Training entries and review notes stay local and are not submitted to either platform.

There are no accounts or automatic cross-device synchronisation. A future hosted version would need separate authentication, authorisation, secure storage, and a deployment review; do not expose this local server to the internet.
