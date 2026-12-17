"""Isolated failure and recovery tests for both TuneLab queues."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QLineEdit
import download_queue as legacy
import downloader as dl
import library_db
import v3_app
import v3_queue
from v3_library import Library, _read_history


URL = "https://example.invalid/track"


class QueueStabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.database = self.folder / "library.db"
        self.enterContext(patch.dict(os.environ, TUNELAB_LIBRARY_DB=str(self.database)))
        self.enterContext(patch.object(legacy, "HISTORY_FILE", str(self.folder/"history.json")))
        self.enterContext(patch.object(legacy, "QUEUE_FILE", str(self.folder/"queue.json")))
        self.enterContext(patch.object(legacy, "_HISTORY_SINK", None))
        self.enterContext(patch.object(library_db, "_migration_checked", False))
        self.enterContext(patch.dict(dl.performance_config))
        self.enterContext(patch.object(dl, "_ACTIVE_CANCEL", threading.Event()))
        self.enterContext(patch.object(dl, "_last_dl_metadata", {}))
        self.enterContext(patch.object(dl, "_DOWNLOAD_FOLDER_OVERRIDE", ""))
        self.enterContext(patch.object(dl, "_CURRENT_AUDIO_FORMAT", "mp3_vbr"))
        self.download = self.enterContext(patch.object(dl, "download_track"))

    def panel(self):
        panel = v3_queue.QueuePanel()
        self.addCleanup(panel.shutdown)
        return panel

    def test_previous_queue_imports_once_and_does_not_resurrect_removed_items(self):
        pending = [{"url": URL, "is_video": True}, {"url": URL + "2", "is_video": False}]
        legacy._write_json_file(legacy.QUEUE_FILE, pending)
        original = Path(legacy.QUEUE_FILE).read_bytes()
        panel = self.panel()
        self.assertEqual(panel.items.count(), 2)
        self.assertEqual(panel._selected()["url"], URL)
        self.assertTrue(panel._selected()["video"])
        panel.remove.click()
        panel.shutdown()
        reopened = self.panel()
        self.assertEqual(reopened.items.count(), 1)
        self.assertEqual(reopened._selected()["url"], URL + "2")
        self.assertFalse(reopened._selected()["video"])
        self.assertEqual(Path(legacy.QUEUE_FILE).read_bytes(), original)
        self.download.assert_not_called()

    def test_packaged_preferences_use_old_values_until_desktop_settings_exist(self):
        previous = self.folder / "ui_prefs.json"
        current = self.folder / "desktop-v3.json"
        previous.write_text('{"audio_format":"flac"}', encoding="utf-8")
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(v3_app, "DATA", self.folder), \
                patch.object(v3_app, "PREF_FILE", current):
            self.assertEqual(v3_app.preferences(), {"audio_format": "flac"})
            current.write_text('{"audio_format":"wav"}', encoding="utf-8")
            self.assertEqual(v3_app.preferences(), {"audio_format": "wav"})
        self.assertEqual(previous.read_text(encoding="utf-8"), '{"audio_format":"flac"}')

    def drain(self, panel):
        until = time.monotonic() + 5
        while panel.busy() and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.005)
        self.assertFalse(panel.busy(), "Transfer remained stuck after worker exit")

    @staticmethod
    def successful_download(url, status, success, error, progress_callback):
        path = Path(dl.get_download_folder()) / "track.wav"
        path.write_bytes(b"new")
        progress_callback(1)
        success(str(path))

    def test_empty_result_is_retryable_and_retry_preserves_existing_file(self):
        original = self.folder / "track.wav"
        original.write_bytes(b"original")
        panel = self.panel()

        def empty(url, status, success, error, progress_callback):
            path = Path(dl.get_download_folder()) / "track.wav"
            path.touch()
            success(str(path))

        self.download.side_effect = empty
        panel.enqueue([URL], False, "wav", str(self.folder), start=True)
        self.drain(panel)
        self.assertTrue(panel._selected()["error"])
        self.assertEqual(library_db.count(), 0)
        panel.shutdown()
        recovered = self.panel()
        self.download.side_effect = self.successful_download
        recovered.retry.click()
        self.drain(recovered)
        self.assertEqual(original.read_bytes(), b"original")
        self.assertEqual((self.folder/"track (2).wav").read_bytes(), b"new")
        self.assertEqual(library_db.entries()[0]["filepath"], str(self.folder/"track (2).wav"))
        self.assertEqual(recovered.items.count(), 0)
        self.assertEqual(dl._DOWNLOAD_FOLDER_OVERRIDE, "")
        self.assertEqual(dl.get_audio_format(), "mp3_vbr")

    def test_cancel_and_enqueue_during_stop_leaves_both_jobs_waiting(self):
        panel = self.panel()
        release = threading.Event()

        def interrupted(*args, **kwargs):
            release.wait(2)
            raise dl.DownloadCancelled()

        self.download.side_effect = interrupted
        panel.enqueue([URL], False, "wav", str(self.folder), True)
        panel.toggle.click()
        panel.enqueue([URL+"2"], False, "flac", str(self.folder), True)
        release.set()
        self.drain(panel)
        self.assertEqual(self.download.call_count, 1)
        panel.shutdown()
        recovered = self.panel()
        self.assertEqual(recovered.items.count(), 2)
        self.assertFalse(recovered._selected()["error"])
        self.assertEqual(library_db.count(), 0)

    def test_failed_database_completion_keeps_saved_file_and_pending_job(self):
        panel = self.panel()
        self.download.side_effect = self.successful_download
        panel._db.execute("""CREATE TRIGGER fail_update BEFORE DELETE ON transfer_queue
            BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        with self.assertLogs(level="ERROR"):
            panel.enqueue([URL], False, "wav", str(self.folder), True)
            self.drain(panel)
        self.assertIn("File saved", panel.empty_text.text())
        self.assertEqual(library_db.count(), 0)
        self.assertEqual((self.folder/"track.wav").read_bytes(), b"new")
        self.assertEqual(self.panel().items.count(), 1)

    def test_damaged_database_keeps_legacy_history_and_declines_new_work(self):
        self.database.write_bytes(b"not a database")
        legacy._write_json_file(legacy.HISTORY_FILE, [{"url": URL}])
        with self.assertLogs(level="ERROR"):
            panel = self.panel()
        self.assertIsNone(panel.enqueue([URL], False, "wav", str(self.folder), True))
        self.assertEqual(_read_history(), [{"url": URL}])
        self.assertEqual(self.database.read_bytes(), b"not a database")
        self.download.assert_not_called()

    def test_removal_keeps_a_newer_legacy_record_for_the_same_url(self):
        original = dict(url=URL, filepath="first.mp3", completed_at=1)
        newer = dict(url=URL, filepath="second.mp3", completed_at=2)
        library_db.record(original)
        legacy._write_json_file(legacy.HISTORY_FILE, [newer])
        self.assertEqual(library_db.remove_entries({URL:("first.mp3", 1)}), {URL})
        self.assertEqual(legacy._read_json_file(legacy.HISTORY_FILE), [newer])

    def test_tag_edits_update_recent_downloads(self):
        path = self.folder / "example.mp3"
        path.write_bytes(b"mock audio")
        library_db.record(dict(url=URL, filepath=str(path), title="Old"))
        library = Library()
        updates = []
        library.historyChanged.connect(lambda: updates.extend(_read_history()))

        def save(dialog):
            fields = dialog.findChildren(QLineEdit)
            fields[0].setText("New")
            fields[1].setText("Artist")
            return QDialog.Accepted

        with patch("mutagen.File") as media, patch.object(QDialog, "exec", save):
            media.return_value.tags = {"title": ["Old"]}
            library._edit()
            media.return_value.save.assert_called_once()
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["title"], "New")
        self.assertEqual(updates[0]["artist"], "Artist")
        library.close()

    def test_invalid_legacy_fields_do_not_hide_valid_downloads(self):
        rows = [None, {"url": 42}, {"url": URL, "title": ["bad"], "filepath": 123}]
        legacy._write_json_file(legacy.HISTORY_FILE, rows)
        self.assertEqual(_read_history(), [{"url": URL}])
        self.assertEqual(legacy._read_json_file(legacy.HISTORY_FILE), rows)

    def test_classic_download_errors_are_not_recorded_as_success(self):
        def fail(url, status, success, error, progress_callback):
            error("Cannot download this file")

        queue = legacy.DownloadQueue(fail, fail, lambda: None, lambda: str(self.folder))
        queue.add([URL], skip_existing=False)
        queue._process_queue()
        self.assertEqual(queue.items[0].status, "failed")
        self.assertEqual(queue.items[0].error, "Cannot download this file")
