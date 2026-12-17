"""Desktop integration coverage. No user queue, library, or external network."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer, QThreadPool
from PySide6.QtWidgets import QMessageBox
import library_db
import v3_app
import v3_queue
import download_queue
import downloader


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = v3_app.create_app()

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.folder = folder
        self.enterContext(patch.dict(os.environ, {"TUNELAB_LIBRARY_DB": str(Path(folder)/"test.db")}))
        self.enterContext(patch.object(v3_queue,"load_pending_queue",return_value=[]))
        self.enterContext(patch.object(download_queue,"HISTORY_FILE",str(Path(folder)/"test.json")))
        self.enterContext(patch.object(library_db,"_migration_checked",False))
        self.enterContext(patch.object(v3_app,"preferences",return_value={"inspect_links":False,"save_folder":folder}))
        self.enterContext(patch.object(download_queue,"set_history_sink"))
        self.enterContext(patch.dict(downloader.performance_config))
        self.enterContext(patch.object(downloader,"_DOWNLOAD_FOLDER_OVERRIDE",""))
        self.enterContext(patch.object(downloader,"_CURRENT_AUDIO_FORMAT","mp3_vbr"))
        self.window = v3_app.Window(capture=True)
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.show()
        self.addCleanup(self.window.close)
        self.addCleanup(QThreadPool.globalInstance().waitForDone, 5000)
        self.home = self.window.home
        self.app.processEvents()

    def test_six_pages_fit_with_transport_and_both_sidebar_sizes(self):
        self.window.resize(960,640)
        self.window.player.show()
        for compact in (False,True):
            self.window.collapse(compact)
            for name in v3_app.PAGES:
                self.window.go(name)
                self.app.processEvents()
                self.assertEqual(self.window.width(),960,name)
                self.assertEqual(self.window.height(),640,name)
                page = self.window.pages[name]
                self.assertTrue(page.isVisible())
                self.assertLessEqual(page.minimumSizeHint().height(),self.window.stack.height(),name)
                self.assertLessEqual(page.minimumSizeHint().width(),self.window.stack.width(),name)

    def test_long_source_preview_fits_and_preserves_status(self):
        self.window.resize(960,640)
        self.window.player.show()
        self.home.source.setPlainText("https://example.org/watch")
        title = "Long video title " * 12
        self.home.show_track(title, "Publisher " * 15 + "3:30", None)
        self.app.processEvents()
        self.assertEqual(self.home.track_title.toolTip(), title)
        self.assertEqual(len(self.home.track_title.text().splitlines()), 2)
        self.assertTrue(self.home.note.text().endswith("3:30"))
        self.assertLessEqual(self.home.minimumSizeHint().height(),self.window.stack.height())
        self.home.note.setText("Preview ready")
        self.window.collapse(True)
        self.app.processEvents()
        self.assertEqual(self.home.note.text(), "Preview ready")
        self.home.source.clear()
        self.assertTrue(self.home.track_title.isHidden())

    def test_studio_link_speed_pitch_and_undo(self):
        self.window.go("Studio")
        studio = self.window.pages["Studio"]
        speed, pitch = studio.values[2], studio.values[8]
        speed.setValue(.9)
        pitch.setValue(1.1)
        studio.linked.click()
        self.assertEqual(pitch.value(), -1.82)
        self.assertFalse(pitch.isEnabled())
        speed.setValue(2)
        self.assertEqual(pitch.value(), 12)
        studio.undo.click()
        self.assertEqual(pitch.value(), -1.82)
        studio.undo.click()
        self.assertTrue(pitch.isEnabled())
        self.assertEqual(pitch.value(), 1.1)
        studio.redo.click()
        self.assertTrue(studio.linked.isChecked())
        studio.preset(.85, 40)
        self.assertEqual(pitch.value(), -2.81)
        studio.preset(1, 0)
        self.assertTrue(pitch.isEnabled())
        self.assertEqual(pitch.value(), 0)

    def test_studio_edits_update_one_player_and_stop_on_navigation(self):
        self.window.go("Studio")
        studio = self.window.pages["Studio"]
        studio.source = Path(self.folder) / "song.wav"
        studio.duration = 8
        studio.values[1].setMaximum(8)
        studio.values[1].setValue(8)
        with patch("v3_tools.QThreadPool") as pool:
            studio.preview.click()
            live = studio.player
            studio.values[2].setValue(.9)
            studio.values[8].setValue(1.1)
            studio.values[3].setValue(70)
            self.assertIs(studio.player, live)
            self.assertEqual((live.state[2],live.state[8],live.state[3]), (.9,1.1,70))
            studio.undo.click()
            self.assertEqual(live.state[3], 0)
            pool.globalInstance.return_value.start.assert_called_once()
            studio.preview.click()
            self.assertTrue(live.stopped.is_set())
            studio.preview.click()
            next_player = studio.player
            studio.preview_finished(live, "")
            self.assertIs(studio.player, next_player)
            self.window.go("Library")
            self.assertTrue(next_player.stopped.is_set())
            self.assertIsNone(studio.player)

    def test_reuse_original_link_across_formats(self):
        url = "https://example.org/test"
        for key in ("audio","video"):
            library_db.record({"url":url,"media_key":url+"#"+key,"title":"Song "+key,"status":"done"})
        self.home.refresh()
        self.assertEqual(self.home.tracks.count(),2)
        self.window.go("Library")
        library = self.window.pages["Library"]
        self.assertEqual(library.files.topLevelItemCount(),2)
        library.reuse.click()
        self.assertEqual(self.home.links(),[url])
        self.assertTrue(self.home.isVisible())

    def confirm_action(self, button, accept=True, during=None):
        def respond():
            dialog = self.app.activeModalWidget()
            if during:
                during()
            if accept:
                for option in dialog.buttons():
                    if dialog.buttonRole(option) == QMessageBox.DestructiveRole:
                        option.click()
                        return
            dialog.reject()
        original = QMessageBox.exec
        def hidden_exec(dialog):
            dialog.setAttribute(Qt.WA_DontShowOnScreen)
            QTimer.singleShot(0, respond)
            return original(dialog)
        with patch.object(QMessageBox, "exec", hidden_exec):
            button.click()

    def test_remove_one_preserves_file_and_other_format(self):
        file = Path(self.folder, "keep.mp3")
        file.write_bytes(b"media")
        for key in ("video", "audio"):
            library_db.record(dict(url="https://example.org/song", media_key=key,
                                   title=key, filepath=str(file), status="done"))
        self.home.refresh()
        self.window.go("Library")
        library = self.window.pages["Library"]
        library.toggle_view.click()
        selected = library.current()["media_key"]
        self.confirm_action(library.remove, accept=False)
        self.assertEqual(library_db.count(), 2)
        self.confirm_action(library.remove)
        self.assertEqual(library_db.count(), 1)
        self.assertNotEqual(library.current()["media_key"], selected)
        self.assertEqual(self.home.tracks.count(), 1)
        self.assertEqual(file.read_bytes(), b"media")
        self.assertFalse(library.clear_missing.isEnabled())

    def test_clear_missing_respects_filters_locate_and_reconnected_files(self):
        rows = [dict(url=f"https://example.org/{i}", title=f"Track {i}",
                     filepath=str(Path(self.folder, f"{i}.mp3"))) for i in range(5)]
        download_queue._write_json_file(download_queue.HISTORY_FILE, rows)
        for row in rows:
            library_db.record(row)
        self.window.go("Library")
        library = self.window.pages["Library"]
        found = Path(self.folder, "found.mp3")
        found.touch()
        library.groups[rows[1]["url"]] = dict(file=str(found), source=[rows[1]["filepath"], None])
        library.refresh()
        library.search.setText("Track 0")
        self.assertEqual(library.clear_missing.text(), "Clear missing (1)")
        self.confirm_action(library.clear_missing)
        self.assertEqual(library_db.count(), 4)
        library.search.clear()
        self.assertEqual(library.clear_missing.text(), "Clear missing (3)")
        self.confirm_action(library.clear_missing, during=lambda: Path(rows[2]["filepath"]).touch())
        self.assertEqual(library_db.count(), 2)
        self.assertEqual(self.home.tracks.count(), 2)
        self.assertEqual(download_queue._read_json_file(download_queue.HISTORY_FILE), rows[1:3])
        self.assertFalse(library.clear_missing.isEnabled())

    def test_empty_library_stays_empty_after_restart(self):
        row = dict(url="https://example.org/old", title="Old")
        download_queue._write_json_file(download_queue.HISTORY_FILE, [row])
        library_db.record(row)
        self.window.go("Library")
        library = self.window.pages["Library"]
        self.confirm_action(library.clear_missing)
        library_db._migration_checked = False
        self.home.refresh()
        self.assertEqual(self.home.tracks.count(), 0)
        self.assertFalse(library.remove.isEnabled())

    def test_removal_preserves_new_download_and_rolls_back_failed_history_write(self):
        row = dict(url="https://example.org/old", completed_at=2, filepath="new.mp3")
        download_queue._write_json_file(download_queue.HISTORY_FILE, [row])
        library_db.record(row)
        self.assertEqual(library_db.remove_entries({row["url"]: ("old.mp3", 1)}), set())
        with patch.object(download_queue, "_write_json_file", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                library_db.remove_entries({row["url"]: ("new.mp3", 2)})
        self.assertEqual(library_db.entries(), [row])
        self.assertEqual(download_queue._read_json_file(download_queue.HISTORY_FILE), [row])

    def test_batch_persists_and_uses_selected_format(self):
        self.home.apply_preset([1,"720p",self.folder])
        self.home.source.setPlainText("https://example.org/1\nhttps://example.org/2")
        self.home.submit(False)
        self.home.submit(False)
        self.assertEqual(self.home.queue.items.count(),2)
        conn = v3_queue._open_queue()
        try:
            saved = conn.execute("SELECT video,quality,folder FROM transfer_queue").fetchall()
            self.assertEqual([tuple(r) for r in saved],[(1,"720p",self.folder)]*2)
        finally:
            conn.close()

    def test_stale_discovery_and_reuse(self):
        with patch.object(self.window, "run_job") as job:
            self.home.search.setText("first")
            self.home.find()
            done = job.call_args.args[1]
            self.home.search.clear()
            done([{"title":"Stale","url":"https://example.org"}])
            self.assertEqual(self.home.tracks.count(),0)
            self.home.search.setText("second")
            self.home.find()
            job.call_args.args[1]([{"title":"Song","url":"https://example.org/song"}])
            self.home.load_row(self.home.tracks.item(0))
            self.assertEqual(self.home.links(),["https://example.org/song"])
