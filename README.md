# TuneLab 3.0 desktop preview

Run `python main.py` to open the PySide6 desktop or `python main.py --classic`
to use the previous CustomTkinter interface. Close the running window before
switching interfaces. An existing installation is unaffected by a source run.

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
`library.sqlite3.ini`. On first launch it imports the classic pending queue
without clearing it. Avoid starting the same pending job in both interfaces.
Transfers run one at a time. Cancel keeps the job queued for a fresh start.

Run `python tools/shoot_v3.py` to render all six pages at 960 × 640 in
`_shots/v3`. The images include your local media titles and folder names.

## Classic interface

TuneLab is a Windows desktop app for downloading audio and video from the web,
managing a download queue and history, editing media tags, remixing audio
(slowed + reverb), converting After Effects projects/presets across versions,
and keeping itself up to date.

### Features

- **Downloader**: paste a URL or search text; download audio (MP3) or video (MP4);
  inline status, progress in the taskbar, embedded preview, cancel.
- **Queue**: batch downloads with reorder/skip/retry, persisted across restarts.
- **History**: SQLite-backed, searchable, sortable, list/gallery views, re-download,
  prune missing files.
- **Studio**: slowed + reverb remix with speed/reverb sliders and export.
- **AEP Converter**: convert `.aep` projects and `.ffx` presets for After
  Effects 2020–2026. A best-effort option can attempt otherwise-blocked
  project version stamps, but newer structures are not migrated and the
  resulting copy may not open in the target release; the original is preserved.
- **Update Center**: app updates (GitHub releases), yt-dlp engine updates,
  skip/undo skip, release notes browser.
- **Appearance & Performance**: color themes (incl. custom palette), sidebar/motion
  prefs, aria2 tuning, fragment concurrency, cache clearing.

## Run from source

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

## Tests

```
.venv\Scripts\python -m pytest -q
```

## Build

See `UniversalAudioStudio.spec`, `installer_200.iss`, and `.github/workflows/release.yml`.

## Data location

Runtime data (history, queue, prefs, caches) lives in `%APPDATA%/AudioDownloader`.
