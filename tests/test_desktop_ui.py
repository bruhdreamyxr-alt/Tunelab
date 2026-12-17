"""Qt interaction checks, isolated from the user's downloads and settings."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest

import download_queue
import downloader
import library_db
from ui_theme import _contrast, _mix
import v3_app
import v3_design
import v3_home
import v3_queue


class DesktopUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = v3_app.create_app()

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"TUNELAB_LIBRARY_DB": str(Path(folder)/"test.db")}))
        self.enterContext(patch.object(download_queue, "HISTORY_FILE", str(Path(folder)/"history.json")))
        self.enterContext(patch.object(download_queue, "set_history_sink"))
        self.enterContext(patch.object(library_db, "_migration_checked", False))
        self.enterContext(patch.object(v3_queue, "load_pending_queue", return_value=[]))
        self.enterContext(patch.object(v3_app, "preferences", return_value={
            "inspect_links": False, "save_folder": folder,
        }))
        self.enterContext(patch.dict(downloader.performance_config))
        self.enterContext(patch.object(downloader, "_DOWNLOAD_FOLDER_OVERRIDE", ""))
        self.enterContext(patch.object(downloader, "_CURRENT_AUDIO_FORMAT", "mp3_vbr"))
        self.enterContext(patch.dict(v3_design.COLOR_THEMES))
        self.window = v3_app.Window(capture=True)
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.show()
        self.addCleanup(self.window.close)
        self.home = self.window.home
        self.app.processEvents()

    def test_minimum_size_with_player_and_long_title(self):
        self.window.resize(940, 610)
        self.window.player.show()
        self.home.show_track("A lengthy song title " * 10, "Publisher " * 10, None)
        for compact in (False, True):
            self.window.collapse(compact)
            self.app.processEvents()
            self.assertLessEqual(self.home.minimumSizeHint().height(), self.window.stack.height())
            self.assertEqual(self.window.nav["Download"].accessibleName(), "Download")

    def test_reused_queries_ignore_delayed_results_and_skip_duplicate_requests(self):
        with patch.object(self.window, "run_job") as job:
            self.home.search.setText("demo")
            self.home.find()
            stale = job.call_args.args[1]
            self.home.find()
            self.assertEqual(job.call_count, 1)
            self.home.search.clear()
            self.home.search.setText("demo")
            self.home.find()
            job.call_args.args[1]([dict(url="https://example.org/new", title="New")])
            stale([dict(url="https://example.org/old", title="Old")])
            self.assertEqual(self.home.tracks.item(0).text(), "New")

    def test_theme_preserves_results_and_recent_items_without_disk_reads(self):
        self.home.history = [dict(url="https://example.org/recent", title="Recently saved")]
        self.home.show_tracks(self.home.history, "")
        self.home.tracks.setCurrentRow(0)
        with patch.object(v3_home, "_read_history") as read:
            self.window.apply_theme("Serika Light")
            self.assertEqual(self.home.tracks.currentRow(), 0)
            self.assertEqual(self.home.search.palette().color(QPalette.PlaceholderText).alpha(), 255)
            self.home.search.setText("Find this")
            self.home.delay.stop()
            self.home.show_tracks([dict(url="https://example.org/search", title="A result")], "")
            self.home.tracks.setCurrentRow(0)
            QTest.keyClick(self.home.tracks, Qt.Key_Return)
            self.assertEqual(self.home.links(), ["https://example.org/search"])
            self.assertEqual(self.home.tracks.item(0).text(), "Recently saved")
            read.assert_not_called()

    def test_stop_playback_cancels_studio_and_pending_network_preview(self):
        studio = self.window.page("Studio")
        self.home.source.setPlainText("https://example.org/a")
        with patch.object(self.window, "run_job") as job, patch.object(studio, "stop") as stop, \
                patch.object(self.window.player, "stream") as stream:
            self.home.preview(False)
            self.window.stop_playback()
            job.call_args.args[1]("https://example.org/audio")
            stream.assert_not_called()
            stop.assert_called_once()

    def test_selected_text_contrast_on_light_dark_and_custom_themes(self):
        for p in [*v3_design.COLOR_THEMES.values(), dict(accent="#ff0000", surface="#191c22")]:
            tint = _mix(p["surface"], p["accent"], .13)
            self.assertGreaterEqual(_contrast(v3_design._readable(p["accent"], tint), tint), 4.5)

    def test_queue_failure_does_not_report_duplicate(self):
        self.home.source.setPlainText("https://example.org/video")
        with patch.object(self.home.queue, "enqueue", return_value=None):
            self.home.submit(False)
        self.assertIn("unavailable", self.home.note.text())
