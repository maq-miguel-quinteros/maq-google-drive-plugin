# maq-google-drive-plugin

Omarchy bar widget that keeps local folders and Google Drive folders in sync in
both directions with `rclone bisync`. It handles the Google sign-in from the
panel, so you do not need to create an rclone remote by hand.

> First functional release (`v1.0.2`).

## Screenshots

| | |
| --- | --- |
| ![Google Drive Sync panel](screenshots/panel-1.png) | ![Google Drive Sync panel](screenshots/panel-2.png) |
| ![Google Drive Sync panel](screenshots/panel-3.png) | ![Google Drive Sync panel](screenshots/panel-4.png) |

## Requirements

- Omarchy 4.5 / 4.6+ with the shell plugin system (Quickshell).
- `rclone` 1.66 or newer. If it is missing, the panel offers an **Install
  rclone** button that installs it with `pacman` (asks for your password via
  polkit); you can also install it yourself with `sudo pacman -S rclone`.
- Python 3 (the sync engine) and, only for running the tests, Node.js.
- A Google account you can authorize in a browser. The plugin creates/reuses
  the `gdrive:` remote in your rclone config during sign-in.

Check rclone before installing:

```sh
rclone version
```

## Installation

From the marketplace (once listed):

```sh
omarchy plugin add https://github.com/maq-miguel-quinteros/maq-google-drive-plugin.git --enable
omarchy bar put io.github.maq-miguel-quinteros.maq-google-drive-plugin right
```

If the icon does not appear, reload the shell:

```sh
omarchy-restart-shell
```

The plugin lives in
`~/.config/omarchy/plugins/io.github.maq-miguel-quinteros.maq-google-drive-plugin`.

## First use

1. Click the Drive icon in the bar. With no account connected, the panel shows
   only **Sign in with Google**.
2. Complete the OAuth flow in the browser. If the browser does not open, the
   panel shows the authorization link and a **Copy link** button so you can
   paste it into your browser yourself. Clicking **Sign in with Google** again
   cancels the pending attempt and starts a fresh one.
3. Click **Add folder** and choose a local folder and its Drive folder (for
   example `~/GoogleDrive` and `gdrive:Backup`).
4. Nothing syncs yet. Click **Start sync** for the first merge.

The first pass uses `--resync`: it creates folders if needed, merges files from
both sides and resolves conflicts with the chosen mode:

- **Merge** (`--resync-mode newer`, default): newest modification wins.
- **Prefer local** (`path1`): the local folder wins.
- **Prefer Drive** (`path2`): Google Drive wins.

Deletions are not propagated in that first pass. From the second pass on,
deletions propagate in both directions.

## Multiple folders

You can point several local folders to their own Drive folders. Each entry has
its own interval, merge mode, delete limit and state, and is synced
automatically only when enabled and already initialized.

```sh
PLUGIN=~/.config/omarchy/plugins/io.github.maq-miguel-quinteros.maq-google-drive-plugin
python3 "$PLUGIN/gdrive_sync.py" entries add \
  --local ~/Documents/Work --remote gdrive:Projects --interval 300 --mode newer
```

In **Settings**, **Disconnect Google account** removes all folders from the app,
deletes the Drive remotes from rclone (including remotes used by other apps)
and returns to the sign-in screen. Your local files and Drive files are not
deleted.

## Behavior and safety

- A normal `rclone bisync` with `--resilient` and `--recover` runs every
  `intervalSec` (300 s by default) per enabled folder.
- `--max-delete 50` aborts a pass that would delete more than 50% of the
  files; the panel offers a **Force deletes** action.
- `--drive-use-trash=true` sends Drive deletions to the trash.
- Conflicts are preserved by rclone with conflict suffixes, never silently
  overwritten.
- Common temporary files are excluded (`.DS_Store`, `Thumbs.db`, `*.tmp`,
  `*.partial`, LibreOffice/Office locks).
- Native Google Docs/Sheets/Slides are skipped (`--drive-skip-gdocs`): they
  cannot be edited locally, and touching their exported copies could delete
  the original in Drive. Open them in the browser instead.
  **Migration note:** if a folder synced before this change contains exported
  copies (`.docx`/`.xlsx`/`.pptx` produced from Google-native files), delete
  those local copies and run a resync; otherwise bisync would upload them as
  new plain files next to the originals.
- A global lock at `~/.local/state/maq-gdrive-sync/sync.lock` prevents two
  bisync runs on the same folders at the same time. Do not run another tool
  against the same folders at the same time.

## Panel shortcuts

| Key | Action |
| --- | --- |
| `s` | Sync all folders now |
| `r` | Refresh status |
| `e` | Pause/resume all folders |
| `o` | Open the active local folder |
| `a` | Add a folder (only after sign-in) |
| `Esc` | Close the panel or current form |

The panel is translated to English, Spanish and Brazilian Portuguese and
follows the language configured in Omarchy.

## CLI

```sh
PLUGIN=~/.config/omarchy/plugins/io.github.maq-miguel-quinteros.maq-google-drive-plugin

python3 "$PLUGIN/gdrive_sync.py" status
python3 "$PLUGIN/gdrive_sync.py" install-rclone
python3 "$PLUGIN/gdrive_sync.py" entries list
python3 "$PLUGIN/gdrive_sync.py" entries add --local <folder> --remote gdrive:<folder>
python3 "$PLUGIN/gdrive_sync.py" entries remove --id entry-0
python3 "$PLUGIN/gdrive_sync.py" sync --entry entry-0
python3 "$PLUGIN/gdrive_sync.py" resync --entry entry-0 --enable
python3 "$PLUGIN/gdrive_sync.py" login --remote gdrive
python3 "$PLUGIN/gdrive_sync.py" disconnect
python3 "$PLUGIN/gdrive_sync.py" stop
```

Exit codes: `0` success, `2` invalid config, `3` resync required, `4` sync
already running, `5` rclone failed.

## Data locations

| Data | Path |
| --- | --- |
| Config | `~/.config/maq-gdrive-sync/config.json` |
| State, log and lock | `~/.local/state/maq-gdrive-sync/` |
| Bisync state | `~/.local/state/maq-gdrive-sync/bisync/` |
| rclone config | `~/.config/rclone/rclone.conf` (or `$RCLONE_CONFIG`) |

## Tests

```sh
python3 tests/test_engine.py   # uses a local rclone remote, never real Drive
node tests/test_model.js       # panel helpers
```

The engine tests use a temporary local rclone remote and do not touch Google
Drive.

## Removal

```sh
omarchy bar remove io.github.maq-miguel-quinteros.maq-google-drive-plugin
omarchy plugin remove io.github.maq-miguel-quinteros.maq-google-drive-plugin --yes
```

The data in `~/.config/maq-gdrive-sync` and `~/.local/state/maq-gdrive-sync` is
kept; delete those directories if you want to start clean. Removing the plugin
does not remove your rclone configuration or your files.

## Development note

All code in this plugin was written with the assistance of an AI coding
assistant (OpenCode). The behavior, security fixes, and release were reviewed
and validated by the author before publishing.

## Support

maq-google-drive-plugin is free and open source. If it is useful to you, you can
support its development with a donation:

[![Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/maq_miguel_quinteros)

## License

MIT — see [LICENSE](LICENSE).
