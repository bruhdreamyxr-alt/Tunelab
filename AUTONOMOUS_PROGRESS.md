# TuneLab Autonomous Progress

## Current status

The worktree is stable and all changes remain uncommitted. No branch was
created because the repository already contained unrelated in-progress work.
Do not reset or discard existing changes.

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

## Remaining work / resume point

1. Review the silent callback/snapshot exception paths in `download_queue.py`
   (`_notify` and `_snapshot`) and their worker consequences before deciding
   whether to log or propagate failures.
2. Triage existing Pylance diagnostics only after checking the actual
   CustomTkinter signatures and runtime behavior; do not change slider values
   merely to silence a type warning.
3. Keep the queue/tag-editor flow and all prior work intact. Re-run the focused
   tests and full suite after additional behavior changes.
4. Update this file with new changes, verification, remaining issues, and the
   exact next resume point before pausing again.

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
- `ui.py`
- `ui_motion.py`
- `ui_widgets.py`
- `AUTONOMOUS_PROGRESS.md` (this file)
