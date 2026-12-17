"""Work bounds for the Library and Recently downloaded paths, without timing assertions."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt

import download_queue
import library_db
import v3_app
import v3_library


class LibraryPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = v3_app.create_app()

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"TUNELAB_LIBRARY_DB": str(self.folder / "test.db")}))
        self.enterContext(patch.object(download_queue, "HISTORY_FILE", str(self.folder / "test.json")))
        self.enterContext(patch.object(library_db, "_migration_checked", False))

    def test_legacy_folder_index_prefers_unique_id_and_rejects_ambiguity(self):
        for name in ("Alpha.mp3", "Other [unique].mp4", "A [dup].wav", "B [dup].ogg", "A [dup].mp3"):
            (self.folder / name).touch()
        folders = {}

        def resolve(video_id, title="Alpha"):
            entry = dict(url=f"https://example.org/?v={video_id}", title=title, filepath=str(self.folder))
            return v3_library._resolve(entry, folders, {})

        with patch.object(v3_library, "_index_folder", wraps=v3_library._index_folder) as index:
            match = resolve("unique")
            self.assertEqual(match["filepath"], str(self.folder / "Other [unique].mp4"))
            self.assertTrue(match["is_video"])
            self.assertEqual(resolve("dup")["filepath"], str(self.folder))
            self.assertEqual(resolve("other", "A [dup]")["filepath"], str(self.folder))
            self.assertEqual(resolve("other", "ALPHA.MP3")["filepath"], str(self.folder / "Alpha.mp3"))
            index.assert_called_once()

    def test_recent_decodes_only_enough_rows_for_100_successes(self):
        conn = library_db._connect()
        try:
            with conn:
                for i in range(140):
                    row = dict(url=f"https://example.org/{i}", completed_at=i)
                    if i >= 135:
                        row["status"] = "failed"
                    library_db.write_entry(conn, row)
        finally:
            conn.close()
        with patch.object(library_db, "_row_to_entry", wraps=library_db._row_to_entry) as decode:
            recent = v3_library._read_history(recent=True)
            self.assertEqual(decode.call_count, 105)
        self.assertEqual([row["completed_at"] for row in recent], list(range(134, 34, -1)))
        self.assertEqual(len(v3_library._read_history()), 140)
        fallback = [{"url": "failed", "status": "failed"}, *recent, {"url": "old"}]
        with patch.object(library_db, "entries", return_value=None), \
                patch.object(download_queue, "_read_json_file", return_value=fallback):
            self.assertEqual(v3_library._read_history(recent=True), recent)

    def test_shared_paths_rechecked_once_per_refresh_and_views_reuse_rows(self):
        path = self.folder / "song.mp3"
        for i in range(3):
            self.assertTrue(library_db.record(dict(url=f"https://example.org/{i}", filepath=str(path))))
        library = v3_library.Library()
        self.addCleanup(library.close)
        library.setAttribute(Qt.WA_DontShowOnScreen)
        library.show()
        self.assertEqual(len(library.missing), 3)
        path.touch()
        with patch.object(v3_library, "_file_mode", wraps=v3_library._file_mode) as mode:
            library.refresh()
            mode.assert_called_once()
        self.assertFalse(library.missing)
        selected = library.files.topLevelItem(1)
        library.files.setCurrentItem(selected)
        library.hide()
        library.show()
        library.toggle_view.click()
        self.assertTrue(library.grid.isVisible())
        self.assertIs(library.files.currentItem(), selected)
        library.hide()
        library.colors = ("#ffffff", "#dddddd", "#ff1493", "#000000")
        library.show()
        self.assertEqual(library._rendered_accent, "#ff1493")
        path.unlink()
        library.refresh()
        self.assertEqual(len(library.missing), 3)
