# RandomizeSongs Backend

FastAPI backend powered by `sqlmodel` (SQLite), `ytmusicapi`, and Return YouTube Dislike ratings.

## Setup

```bash
cd backend
uv sync
```

## Let the Extension Start the Backend Automatically (One-Time Setup)

Browsers do not allow extensions to spawn arbitrary local processes directly. Register the included Native Messaging host once so the extension can start the backend on demand:

```bash
# Firefox
python3 install_native_host.py

# Firefox + Chrome/Chromium (copy your extension ID from chrome://extensions)
python3 install_native_host.py --chrome-id <your-chrome-extension-id>
```

### Alternative: Run Automatically on Login (systemd user service)

```bash
mkdir -p ~/.config/systemd/user
cp randomizesongs.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now randomizesongs.service
```

### Manual Run

```bash
uv run backend
```

## Endpoints

- `GET /api/random` — returns a random verified song matching filters (`installation_id`, `min_views`, `max_views`, `min_like_ratio`, `min_duration`, `max_duration`, `min_year`, `max_year`, `genres`, `video_types`, `exclude_explicit`, `history_days`).
- `POST /api/sync` — discovers and verifies tracks via `ytmusicapi` (supports `query`, `genres`, `country`, `limit`, `include_moods`, `fetch_ratings`).
- `GET /api/genres` — lists available mood/genre tags.
- `POST /api/exclude` — permanently excludes a song (`song_id` or `youtube_video_id`) for an `installation_id`.
- `GET /api/excluded` — lists excluded songs for an `installation_id`.
- `DELETE /api/excluded/{song_id}` — removes a song from the exclusion list.
- `GET /api/stats` — returns catalog and exclusion counts.
- `POST /api/history/cleanup` — deletes old selection history entries.
