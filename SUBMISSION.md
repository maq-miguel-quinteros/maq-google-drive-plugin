# Marketplace submission draft

Use this as the content for the Omarchy marketplace issue
**Submit a plugin** (`omacom/omarchy-plugin-marketplace`, template
`submit-plugin.yml`). Fill in the commit SHA after pushing.

**Title**

```
[Plugin]: maq-google-drive-plugin
```

**Repository URL**

```
https://github.com/maq-miguel-quinteros/maq-google-drive-plugin
```

**Category**

```
Productivity
```

**Tags** (two of three maximum)

```
bar, quickshell
```

**Suggested missing tag**

```
(leave empty)
```

**Maintainer notes**

```
Plugin id: io.github.maq-miguel-quinteros.maq-google-drive-plugin
Version: 1.0.2

A bar widget for two-way folder sync with Google Drive using rclone bisync.
External dependency: rclone >= 1.66 on PATH. Sign-in is done through the
browser via rclone's OAuth flow; the plugin also offers a copyable link when
the browser does not open, and a "Disconnect Google account" action that
removes the app's folders and the Drive remotes from rclone (with explicit
confirmation). No sudo, no secrets stored by the plugin, no privileged files,
no curl/wget pipe-to-shell. Data is kept under ~/.config/maq-gdrive-sync and
~/.local/state/maq-gdrive-sync. MIT licensed; README documents install,
usage, dependencies and removal.

All plugin code was written with the assistance of an AI coding assistant
(OpenCode) and reviewed/validated by the author.

Submitted commit SHA: <PASTE_SHA_AFTER_PUSH>
```

**Submission checklist**

- [x] The repository is public and contains installation and removal instructions.
- [x] I have documented the plugin license and any external dependencies.
- [x] I confirm that I own or have permission to submit this plugin and its preview assets.
- [x] The plugin does not overwrite user configuration without explicit consent.
- [x] I understand that approval is for listing and is not a security review.

## Before submitting

1. Create the public repository `maq-google-drive-plugin` under
   `https://github.com/maq-miguel-quinteros` and push this commit.
2. Replace `<PASTE_SHA_AFTER_PUSH>` above with the pushed commit SHA.
3. Optionally add a `preview.png` (up to 50 MB / 40 MP) to the repository root.
4. Open the issue with the fields above.
