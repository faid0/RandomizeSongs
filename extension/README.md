# RandomizeSongs Extension

Cross-browser (Firefox & Chrome) Manifest V3 extension that adds randomize & exclude controls to YouTube Music, auto-continues playing random songs when a track ends, and lets you configure discovery filters and permanent song exclusions from the popup.

## Features

- **In-page controls** on `https://music.youtube.com` (dice button + permanent exclude/skip button) and keyboard shortcut `Alt+Shift+R`.
- **Auto-continue**: once you click Randomize, automatically picks another random song when the current track ends (toggleable in the popup; pauses if you manually pick a song).
- **Rich filters**: genres/moods, min/max views, minimum like ratio (via Return YouTube Dislike), min/max duration, release year range, video types, explicit filter, and repeat cooldown.
- **Permanent exclusions**: exclude songs from all future sessions and restore them anytime in the **Excluded** tab.
- **Auto-start backend**: uses Native Messaging to automatically start the local Python backend when needed.

## Load Locally

1. Run the one-time backend setup (see `../backend/README.md`):
   ```bash
   cd ../backend
   uv sync
   python3 install_native_host.py
   ```
2. Load the extension:
   - **Firefox**: open `about:debugging#/runtime/this-firefox` -> **Load Temporary Add-on** -> select `manifest.json`.
   - **Chrome**: open `chrome://extensions` -> enable **Developer mode** -> **Load unpacked** -> select `extension/`, then run `python3 ../backend/install_native_host.py --chrome-id <your-id>`.
