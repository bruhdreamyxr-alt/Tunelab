"""TuneLab release notes, update preferences and packaged update handoff."""
import os
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QMessageBox, QPlainTextEdit, QWidget

import downloader
import updater
from v3_design import box, button, card, label
from version import __version__


class Updates(QWidget):
    def __init__(self, window):
        super().__init__()
        self.shell = window
        self.busy = False
        self._checking = False
        self.release = None
        layout = box(self, gap=12)
        app, section = card()
        layout.addWidget(app)
        row = box(horizontal=True)
        section.addLayout(row)
        row.addWidget(label(f"TuneLab   {__version__}", "heading"), 1)
        self.skip = button("", self._skip, "ghost")
        self.install = button("Install and restart", self._install)
        self.check = button("Check for updates", self._check, "primary", "Updates")
        for widget in (self.skip, self.install, self.check):
            row.addWidget(widget)
        self.status = label("Packaged build" if updater.is_frozen() else "Running from source", "muted")
        section.addWidget(self.status)
        options = box(horizontal=True)
        section.addLayout(options)
        self.auto = self._pref("Check daily at startup", "auto_check_updates")
        options.addWidget(self.auto)
        options.addStretch()
        self.last = label("", "muted")
        options.addWidget(self.last)

        engine, section = card()
        layout.addWidget(engine)
        row = box(horizontal=True)
        section.addLayout(row)
        row.addWidget(label("Download engine", "heading"), 1)
        self.engine_button = button("Update yt-dlp", self._engine)
        row.addWidget(self.engine_button)
        self.engine_status = label("Check for updates to compare yt-dlp versions.", "muted")
        section.addWidget(self.engine_status)
        self.engine_auto = self._pref("Install engine updates automatically", "engine_auto_update")
        self.engine_auto.setVisible(updater.is_frozen())
        section.addWidget(self.engine_auto)

        notes, section = card()
        layout.addWidget(notes, 1)
        row = box(horizontal=True)
        section.addLayout(row)
        self.notes_title = label(f"What’s new   ·   v{__version__}", "heading")
        row.addWidget(self.notes_title, 1)
        row.addWidget(button("All releases ↗", self._releases, "ghost"))
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setMinimumHeight(52)
        self.notes.setPlainText(
            "Download\nQueue links with individual formats and folders. Restart TuneLab to pick up unfinished jobs.\n\n"
            "Library\nPlay saved tracks or send a link back to Download.\n\n"
            "Updates\nCheck for new releases here or let TuneLab check once a day at startup.")
        section.addWidget(self.notes, 1)
        self._sync()

    def _pref(self, caption, key):
        control = QCheckBox(caption)
        control.setChecked(bool(self.shell.prefs.get(key, True)))
        control.toggled.connect(lambda value: self.shell.save(key, value))
        return control

    def _sync(self):
        last = self.shell.prefs.get("last_update_check") or "Never"
        self.last.setText(f"Last checked   {last}")
        skip = self.shell.prefs.get("skipped_version")
        self.skip.setVisible(bool(skip or self.release))
        self.skip.setText(f"Undo skip v{skip}" if self._undoing_skip() else "Skip version")
        self.install.setVisible(bool(self.release and self.release["version"] != skip))
        if not updater.is_frozen() or not updater.self_update_supported():
            self.install.setText("View release ↗")
        for widget in (self.check, self.skip, self.install, self.engine_button):
            widget.setEnabled(not (self.busy or self._checking))

    def _undoing_skip(self):
        skip = self.shell.prefs.get("skipped_version")
        return bool(skip and (not self.release or self.release["version"] == skip))

    def _skip(self):
        value = "" if self._undoing_skip() else self.release["version"]
        self.shell.save("skipped_version", value)
        self._sync()

    def startup(self):
        last = str(self.shell.prefs.get("last_update_check") or "")
        if self.auto.isChecked() and not last.startswith(time.strftime("%Y-%m-%d")):
            self._check(automatic=True)

    def _job(self, task, done, status, checking=False):
        # A read-only probe can be abandoned safely when closing the window.
        self._checking = checking
        self.busy = not checking
        # The download form already checks busy, but Start and Retry in the
        # queue also launch the engine. Don't race an executable replacement.
        queue = self.shell.home.queue
        lock_queue = self.busy and queue.isEnabled()
        if lock_queue:
            queue.setEnabled(False)
        self._sync()

        def finish(result, failed=False):
            self._checking = self.busy = False
            if lock_queue:
                queue.setEnabled(True)
            if failed:
                status.setText("Update failed. Try again later.")
                status.setToolTip(str(result))
            else:
                done(result)
            self._sync()

        self.shell.run_job(task, finish, lambda error: finish(error, True))

    def _check(self, automatic=False):
        if self.busy or self._checking:
            return
        self.status.setText("Checking GitHub releases…")
        self.status.setToolTip("")

        def probe():
            packaged_windows = updater.is_frozen() and updater.self_update_supported()
            release = updater.get_remote_release(require_update_package=packaged_windows)
            return release, downloader.check_ytdlp_update_available()

        def show(result):
            release, engine = result
            self.release = None
            if release and release.get("version"):
                self.shell.save("last_update_check", time.strftime("%Y-%m-%d %H:%M"))
                version = release["version"]
                date = str(release.get("published_at") or "")[:10]
                self.notes_title.setText(f"Release notes   ·   v{version}   {date}")
                self.notes.setPlainText(release.get("body") or "No release notes were published.")
                if not updater.is_newer_version(version):
                    self.status.setText("You’re up to date.")
                elif updater.is_frozen() and not updater.available_update(release):
                    self.status.setText(f"Version {version} has no build for this platform.")
                else:
                    self.release = release
                    self.status.setText(f"Version {version} is available.")
                    if automatic and self.shell.prefs.get("skipped_version") != version:
                        tray = getattr(self.shell, "tray", None)
                        if tray and tray.isVisible():
                            tray.showMessage("TuneLab", f"Version {version} is available in Updates.")
            else:
                self.status.setText("Couldn’t reach GitHub. Check your connection and try again.")
            local = engine.get("local") or "version unknown"
            state = engine.get("status")
            detail = {"current": "Up to date", "update": f"{engine.get('latest')} available"}
            self.engine_status.setText(f"yt-dlp {local}   ·   {detail.get(state, 'Couldn’t check for updates')}")
            self.engine_status.setToolTip("")
            if (automatic and self.auto.isChecked() and state == "update" and updater.is_frozen()
                    and self.engine_auto.isChecked() and not self.shell.home.queue.busy()):
                self._engine()

        self._job(probe, show, self.status, checking=True)

    def _engine(self):
        if self.busy or self._checking:
            return
        if self.shell.home.queue.busy():
            self.engine_status.setText("Wait for downloads to finish before updating.")
            return
        if not updater.is_frozen() and QMessageBox.question(
                self, "Update yt-dlp", "Upgrade yt-dlp in this Python environment?") != QMessageBox.Yes:
            return
        self.engine_status.setText("Updating yt-dlp…")

        def report(message):
            first = message.strip().splitlines()[0] if message.strip() else "No result returned."
            self.engine_status.setText(first[:74])
            self.engine_status.setToolTip(message)
            if not updater.is_frozen() and first.startswith("Updated"):
                self.engine_status.setText("Engine updated. Restart TuneLab to use the new version.")

        self._job(downloader.update_ytdlp, report, self.engine_status)

    def _releases(self):
        QDesktopServices.openUrl(QUrl(f"https://github.com/{updater.GITHUB_REPO}/releases"))

    def _install(self):
        if self.busy or self._checking or not self.release:
            return
        if not updater.is_frozen() or not updater.self_update_supported():
            self._releases()
            return
        def working():
            return self.shell.home.queue.busy() or any(
                getattr(self.shell.pages.get(page), "busy", False) for page in ("Studio", "Converter"))

        if working():
            self.status.setText("Wait for active tasks to finish before installing.")
            return
        if QMessageBox.question(self, "Install update", "Download the update and restart TuneLab?"
                                "\nWindows may request administrator permission.") != QMessageBox.Yes:
            return
        url = updater.available_update(self.release)
        self.status.setText("Downloading update…")

        def fetch():
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as file:
                path = file.name
            try:
                if not updater.download_update(url, path):
                    raise OSError("Could not download the update.")
                return path
            except Exception:
                Path(path).unlink(missing_ok=True)
                raise

        def launch(path):
            if working():
                self.status.setText("Finish active tasks, then install again.")
            elif updater.launch_updater(sys.executable, path, os.getpid(), extra_args=[sys.executable]):
                self.shell.close()
                return
            else:
                self.status.setText("Installer could not start. Try again or open All releases.")
            Path(path).unlink(missing_ok=True)

        self._job(fetch, launch, self.status)
