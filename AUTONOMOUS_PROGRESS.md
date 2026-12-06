# TuneLab Autonomous Progress

## Current status

TuneLab `v2.10.1` is published. The release tag points to `2be732f`; the
cross-platform test workflow and Windows build/release workflow both passed.
GitHub published the installer and in-app updater ZIP. The latest local change
was verified on Windows with the complete unittest suite and UI audits.

## Completed work

### Earlier improvements in this worktree

- Split search/metadata and artwork/tagging helpers from `downloader.py` into
  `download_search.py` and `download_artwork.py`, retaining compatibility
  exports from `downloader.py`.
- Moved the existing-instance check ahead of the UI import in `main.py`, and
  added startup regression coverage.
- Implemented cancelable, eased page-slide motion in `ui_motion.py` and wired
  it to navigation preferences.
- Preserved earlier UI, performance, history-loading, and multi-file AEP
  improvements and their regression tests.

### Latest improvement: tag editing

- Added an **Edit tags** action to the queue toolbar. It is disabled until the
  last downloaded file exists, and the adjacent caption identifies its target.
- Centralized tag-button/caption updates in `_refresh_tag_target`; direct
  downloads clear the target while starting, and queue completion refreshes it
  without relying on the previously missing button.
- Fixed tag-save failures that previously could look successful: unsupported
  files and write errors now show an error, keep the editor open, and do not
  invoke the success callback.
- Added regressions for queue wiring, tag-target state, and unsupported tag
  files.

### Startup race follow-up

- The Windows single-instance check now briefly retries window discovery when
  the mutex exists but the first process has not created its window yet. The
  wait is bounded; if no window appears, the existing fail-open behavior is
  preserved.
- Added tests for eventual discovery and the bounded timeout.

### Smooth page transitions without exposing redraw gaps

- Incoming page cards now slide over the still-visible outgoing card instead
  of entering over an empty/transparent strip. The outgoing page is removed
  only after the animation completes.
- Rapid navigation cancels and settles an in-flight transition before starting
  the next one, preventing stale callbacks or partially placed pages.
- Windows sidebar resizing snaps to its final width rather than repeatedly
  reflowing the main content area; page slides and the navigation indicator
  remain enabled by the existing preference.
- Fixed a separate visibility leak: lazy page builders had been placing their
  own top-level frames while they were still being built, bypassing the
  navigation shell. Page visibility is now controlled only by `show_frame`.
- Added focused motion-helper tests and wiring guards for page stacking,
  builder visibility, and Windows sidebar behavior.
- The installed UI remained visually stable during observation, but the
  available UI interaction did not successfully switch pages, so the flicker
  itself was not reproduced. A live UI regression test verifies the outgoing
  page remains mapped under the incoming card until the transition is settled;
  visual confirmation against a rebuilt app remains useful.

### Release preparation

- Bumped `version.py` to `2.10.1` and updated the changelog and release notes
  for the improvements since `v2.10.0`.
- Made the multi-file AEP picker test use host-native paths, correcting its
  basename assertion on Ubuntu without changing application behavior.
- Updated the release-pipeline test to validate the current release-note title.
- Fixed global link pasting during transitions by recognizing whether a
  focused input belongs to the selected page, rather than treating any mapped
  input on the outgoing page as active.
- Added a regression test for a focused URL field remaining mapped under the
  incoming page.
- The complete local unittest suite passes: **652 tests**.

## Verification

- `python -m pytest -q`: **646 passed, 38 subtests passed** after the startup
  retry follow-up.
- `python tools\audit_layout.py`: **0 findings**.
- `python tools\audit_contrast.py`: **462 checks, 0 below target**.
- `python tools\probe_theme_follow.py`: passed on a clean rerun.
- `python -m py_compile` on `main.py`, `tests/test_main.py`, and the changed UI
  and tag-editor modules: passed.
- `git diff --check`: passed.
- Pylance confirmed the missing tag target is no longer reported. A new
  `_open_tag_editor` mixin annotation was added; remaining diagnostics are
  existing CustomTkinter slider typing and page-mixin/widget annotations.
- The latest `main.py` diagnostics contain no new errors; only a statically
  excluded Windows branch and the expected unused Win32 callback parameter are
  reported.
- `pyflakes` was not available in the active Python environment
  (`No module named pyflakes`); no package was installed.
- `python -m unittest discover -s tests -p test_ui_motion.py`: **7 tests
  passed** for incoming-page motion and cancellation.
- `python -m unittest discover -s tests -p test_ui_wiring.py`: **318 tests
  passed**, including a live UI test for the page-over-page transition.
- `python -m unittest discover -s tests`: **652 tests passed**.
- `python -m unittest tests.test_ui_wiring.PasteAnywhereTests`: **15 tests
  passed** after the transition-focus fix.
- `python -m py_compile ui.py ui_motion.py pages\history.py pages\queue.py
  tests\test_ui_motion.py tests\test_ui_wiring.py` and `git diff --check`:
  passed.
- GitHub Actions run `47665116569`: **passed** on Windows and Ubuntu, including
  tests, UI probes, and contrast checks.
- GitHub Actions run `47665368468`: **passed**, built the Windows installer and
  updater ZIP, and published release `v2.10.1`.
- Verified published assets: `mysetup2101.exe` and
  `UniversalAudioStudio_2.10.1_update.zip`.

## Remaining work / resume point

1. If page flicker persists after installing the release, capture the affected
   transition and investigate any remaining non-motion redraw paths; a visual
   reproduction was not available during this session.
2. As future, independent maintenance, review `download_queue.py` callback /
   snapshot error paths and existing Pylance diagnostics.

## Modified and added files

- `downloader.py`
- `download_artwork.py` (new)
- `download_search.py` (new)
- `main.py`
- `pages/downloader.py`
- `pages/history.py`
- `pages/queue.py`
- `pages/updates.py`
- `tag_editor.py`
- `tests/test_main.py` (new)
- `tests/test_ui_motion.py` (new)
- `tests/test_ui_wiring.py`
- `tests/test_release_pipeline.py`
- `ui.py`
- `ui_motion.py`
- `ui_widgets.py`
- `version.py`
- `CHANGELOG.md`
- `RELEASE_NOTES.md`
- `AUTONOMOUS_PROGRESS.md` (this file)
