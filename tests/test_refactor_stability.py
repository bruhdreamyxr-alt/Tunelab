"""Offline download boundaries for the desktop."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import downloader as dl


class AudioTransferSafetyTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(dl, "get_download_folder", return_value=str(self.folder)))
        self.enterContext(patch.object(dl, "get_audio_extension", return_value=".mp3"))
        self.enterContext(patch.object(dl, "_last_dl_metadata", {}))
        self.enterContext(patch.object(dl, "_ACTIVE_CANCEL", threading.Event()))
        self.enterContext(patch.object(dl, "clear_network_block"))
        self.enterContext(patch.object(dl, "cached_network_block", return_value=""))
        self.enterContext(patch.object(dl, "_mod_yt_dlp", return_value=Mock()))
        self.enterContext(patch.object(dl, "build_fast_yt_dlp_options", return_value={}))
        engine = self.enterContext(patch.object(dl, "_build_youtube_dl"))
        self.ydl = engine.return_value.__enter__.return_value
        self.artwork = self.enterContext(patch.object(dl, "_report_mp3_artwork_status"))
        self.status, self.success, self.error = Mock(), Mock(), Mock()

    def test_cancel_during_search_stops_before_next_query_or_download(self):
        self.ydl.extract_info.side_effect = dl.DownloadCancelled()
        with self.assertRaises(dl.DownloadCancelled):
            dl.download_track("Artist Track", self.status, self.success, self.error)
        self.ydl.extract_info.assert_called_once()
        self.ydl.download.assert_not_called()
        self.success.assert_not_called()
        self.error.assert_not_called()

    def test_cancel_while_search_is_waiting_wins_over_an_empty_response(self):
        def delayed_response(*args, **kwargs):
            dl.request_cancel_download()
            return {"entries": []}

        self.ydl.extract_info.side_effect = delayed_response
        with self.assertRaises(dl.DownloadCancelled):
            dl.download_track("Artist Track", self.status, self.success, self.error)
        self.ydl.extract_info.assert_called_once()
        self.ydl.download.assert_not_called()

    def test_metadata_without_audio_does_not_tag_an_unrelated_song(self):
        old = self.folder / "Other song.mp3"
        old.write_bytes(b"original")
        with patch.object(dl, "_build_spotify_search_query", return_value="Artist Track"), \
                patch.object(dl, "_search_and_download_best", return_value={"title": "Track"}):
            dl.download_track("https://open.spotify.com/track/12345", self.status,
                              self.success, self.error)
        self.success.assert_not_called()
        self.error.assert_called_once()
        self.artwork.assert_not_called()
        self.assertEqual(old.read_bytes(), b"original")

    def test_zero_byte_file_is_not_a_completed_track(self):
        self.ydl.download.side_effect = lambda urls: (self.folder / "Song.mp3").touch()
        dl.download_track("https://example.org/song", self.status, self.success, self.error)
        self.success.assert_not_called()
        self.error.assert_called_once()
        self.artwork.assert_not_called()

    def test_redownload_can_overwrite_its_own_file(self):
        song = self.folder / "Song.mp3"
        song.write_bytes(b"old")
        self.ydl.download.side_effect = lambda urls: song.write_bytes(b"updated audio")
        dl.download_track("https://example.org/song", self.status, self.success, self.error)
        self.error.assert_not_called()
        self.success.assert_called_once_with(str(self.folder))
        self.assertEqual(song.read_bytes(), b"updated audio")
