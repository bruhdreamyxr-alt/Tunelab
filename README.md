# TuneLab 3.0

Run `python main.py` to open TuneLab's PySide6 desktop. The previous
interface has been retired. Existing downloads and preferences stay on disk.

## Desktop

- **Download** accepts one URL per line. Choose a format and destination,
  save a preset, then start or queue the batch. Discover searches YouTube and
  SoundCloud. Choose a result or recent item to load its original link.
- **Library** supports list and artwork views, filters, favorites, collections,
  tag editing and playback. Choose Locate to reconnect a moved file. Right-click
  an audio file to open it in Studio.
- **Studio** loads local audio, displays its waveform, and lets you trim, change
  speed and pitch, adjust tone, add fades and reverb, normalize, reverse,
  undo, preview up to 20 seconds, and export a copy.
  Turn on **Link speed and pitch** for record-style playback. The slowed
  preset enables this automatically. Leave it off to set speed and pitch
  independently. During preview, speed, pitch, reverb, gain and fade changes
  are audible as you adjust them. Trim, EQ, normalization and reverse apply
  at the next preview. Export uses the current settings for the full selection.
- **Converter** processes batches of audio, video, AEP projects or FFX presets.
  An After Effects version change does not migrate incompatible project features.
- **Settings** controls the theme, accent, sidebar, link inspection, transfer
  tuning, and settings export and import. Link inspection requests metadata
  from the source site when you paste a link. Disable it to skip that request.
- **Updates** checks GitHub releases and the downloader engine. The packaged
  Windows build can install an available update.

Use Ctrl+K for commands, Ctrl+1 through Ctrl+6 for pages, Ctrl+L for links,
Ctrl+F for search, and Ctrl+Enter to start a batch from Download.

The desktop saves preferences in `desktop-v3.json`, pending jobs in a
separate table in `library.sqlite3`, and library organization in
`library.sqlite3.ini`. On first launch it imports pending jobs from earlier
versions without clearing the original queue.
Transfers run one at a time. Cancel keeps the job queued for a fresh start.

Run `python tools/shoot_v3.py` to render all six pages at 960 × 640 in
`_shots/v3`. The images include your local media titles and folder names.

## Run from source

Use Python 3.14 on Windows. Studio and media conversion use FFmpeg and
FFprobe. Put the executables in the project directory or on your PATH.

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

## Tests

```
.venv\Scripts\python -m unittest discover -s tests
.venv\Scripts\python tools/probe_theme_follow.py
.venv\Scripts\python tools/audit_contrast.py
```

## Build

See `UniversalAudioStudio.spec`, `installer_200.iss`, and `.github/workflows/release.yml`.

## Data location

Runtime data (history, queue, prefs, caches) lives in `%APPDATA%/AudioDownloader`.
