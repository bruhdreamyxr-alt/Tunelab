# Changelog

## 3.0.0 — 2026-12-17

### Desktop
- Replaced the classic Tk interface with a single PySide6 desktop. Existing
  `python ui.py` shortcuts and launches with `--classic` open the new app.
- Added a compact sidebar, a command palette, page shortcuts, a shared player,
  custom accent colors and settings import and export.
- Reworked navigation, control spacing, long titles and theme rendering across
  Download, Library, Studio, Converter, Settings and Updates.

### Downloads and Library
- Combined link entry, audio and video previews, presets, YouTube and
  SoundCloud discovery, the queue and recent downloads on one page.
- Persist queue order, errors, format, quality and destination in SQLite.
  Import earlier pending jobs once and keep the original queue file intact.
- Added list and artwork views, search, sorting, favorites, collections,
  shared-file and missing-file filters, tag editing and playback.
- Added individual removal, bulk missing-entry cleanup, file relocation,
  source link reuse and a shortcut to open audio in Studio.
- Reuse unchanged Library views, index old folder records once per refresh
  and stop decoding recent history after 100 completed downloads.

### Studio and Converter
- Added a waveform, trimming, presets, undo, independent or linked speed and
  pitch, EQ, fades, gain, normalization, reverse and reverb.
- Stream preview audio through a bounded buffer. Speed, pitch, reverb, gain
  and fade edits apply during playback. Trim, EQ, normalization and reverse
  take effect on the next preview. Export the full selection to a new file.
- Updated batch audio, video, AEP and FFX conversion. Added compatibility
  warnings and an optional best-effort AEP header rewrite for version changes.

### Reliability and packaging
- Split the downloader into audio, video, platform, engine, option and file
  modules. Stop retries and fallback searches on cancellation.
- Isolate transfers in temporary folders, avoid overwriting existing files,
  reject empty or unrelated audio outputs and tag the verified output.
- Commit queue completion and Library insertion together. Keep failed work
  available for retry and prevent engine updates during active transfers.
- Point update checks to the renamed TuneLab repository. Keep app and
  downloader engine updates, release notes and skip controls in Updates.
- Removed Tk dependencies and old UI tooling from the Windows build.
  Added Qt navigation and theme checks, Studio audio tests, migration and
  failure recovery tests, and Linux display and audio setup for CI.

## 2.10.1 — 2026-12-06

### Improved
- New pages slide over the current view, while Windows sidebar resizing avoids
  repeated content reflow.
- Queue, History, Studio, and settings pages reveal only after the navigation
  shell has selected them.
- Downloader search, queue controls, tag editing, and startup behavior are
  more reliable.

### Fixed
- Prevented page builders from exposing incomplete views during navigation.
- Kept global link pasting reliable while an outgoing page remains mapped
  under an active page transition.
- Corrected a cross-platform AEP picker test to use host-native paths.

## 2.10.0 — 2026-11-06

### Added
- YouTube and SoundCloud track suggestions on the Downloader page.
- After Effects project and preset targets for 2020-2022, extending support
  through 2026.
- A clearer empty-queue action and selection-aware queue controls.

### Improved
- Redesigned the update banner with release notes and clearer install guidance.
- Refined Downloader, History, Studio, and settings layouts and status states.
- Deferred `urllib.request` imports until a network request is made, reducing
  downloader import work during startup.

### Fixed
- Prevented known-unsafe After Effects relabels across project-layout changes
  and explained compatibility limits before conversion.
- Kept downloader status and suggestions in sync with URL edits and active
  downloads.
- Removed the obsolete Google Drive manifest step from the release workflow.

## 2.9.6 — 2026-10-27

### Fixed
- Removed legacy Google Drive manifest step from release workflow.

## 2.9.5 — 2026-10-27

### Full changelog (2.9.2 → 2.9.5)

#### Added
- Add-to-Queue (MP3) and (MP4) buttons; queue no longer auto-starts on add.
- Select All / Deselect All in the queue page.
- DownloaderPageMixin extraction (handlers moved out of ui.py).
- README with run/test/build instructions.

#### Fixed
- MP4 queue items no longer skipped due to prior MP3 history.
- Queue add button overlap and double-add.
- Scrollbar hover reveal and transparent scroll-well canvas color.
- Crimson theme hover contrast.
- AEP target-year radio chips wrap so 2026 is visible.
- Queue toolbar split into two rows; bottom padding increased.
- Tooltips disabled by default for cleaner UI.
- Engine card spacing in Performance page.
- Inno Setup install step PowerShell syntax in release workflow.
- Simplified Inno Setup install step in release workflow.

#### Changed
- Queue toolbar simplified.
- Renamed repository to Tunelab.

## 2.9.4 — 2026-10-27

### Fixed
- Simplified Inno Setup install step in release workflow.

## 2.9.3 — 2026-10-27

### Fixed
- Inno Setup install step PowerShell syntax in release workflow.

## 2.9.2 — 2026-10-27

### Added
- Add-to-Queue (MP3) and (MP4) buttons; queue no longer auto-starts on add.
- Select All / Deselect All in the queue page.
- DownloaderPageMixin extraction (handlers moved out of ui.py).
- README with run/test/build instructions.

### Fixed
- MP4 queue items no longer skipped due to prior MP3 history.
- Queue add button overlap and double-add.
- Scrollbar hover reveal and transparent scroll-well canvas color.
- Crimson theme hover contrast.
- AEP target-year radio chips wrap so 2026 is visible.
- Queue toolbar split into two rows; bottom padding increased.
- Tooltips disabled by default for cleaner UI.
- Engine card spacing in Performance page.

### Changed
- Queue toolbar simplified.
- Renamed repository to Tunelab.

## 2.9.1 — 2026-10-23

### Fixed
- Reverted `downloader.py` and `ui.py` to the stable v2.8.0 state, undoing the 2.9.0 regressions:
  - `success_callback` now passes the actual produced file path (not the folder), so the UI opens the correct file after download
  - `open_in_file_manager` uses `os.startfile` on Windows before `explorer.exe`, fixing Explorer failing to open download folders
  - Removed the black square that appeared on the clear button
- Declared the missing `history_view` preference (`"list"`) in `_default_prefs()` so the history tab's list/gallery choice persists across restarts

### Changed
- `version.py` bumped from 2.9.0 to 2.9.1

### CI
- `release.yml`: cache pip dependencies, shallow clone, cache Inno Setup, skip redundant test re-run on tag pushes, combined artifact upload
