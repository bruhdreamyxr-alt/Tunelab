"""Offline checks for TuneLab's public download entry points and retries."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

import downloader as dl


class DownloadRoutingTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(dl, "get_download_folder", return_value=str(self.folder)))
        self.enterContext(patch.object(dl, "_last_dl_metadata", {}))
        self.enterContext(patch.object(dl, "clear_network_block"))
        self.enterContext(patch.object(dl, "_report_mp3_artwork_status"))
        self.engine = MagicMock()
        self.enterContext(patch.object(dl, "_mod_yt_dlp", return_value=self.engine))
        self.options = {}
        self.enterContext(patch.object(dl, "build_fast_yt_dlp_options", return_value=self.options))
        build = self.enterContext(patch.object(dl, "_build_youtube_dl"))
        self.download = build.return_value.__enter__.return_value.download
        self.page = self.enterContext(patch.object(dl, "_urlopen"))
        self.search = self.enterContext(patch.object(dl, "_search_and_download_best"))
        self.cli = self.enterContext(patch.object(dl, "_fallback_download_with_ytdlp_exe"))
        self.status, self.success, self.error = Mock(), Mock(), Mock()

    def assert_cancelled(self, download):
        with self.assertRaises(dl.DownloadCancelled):
            download("https://example.org/song", self.status, self.success, self.error)
        self.success.assert_not_called()
        self.error.assert_not_called()
        self.search.assert_not_called()
        self.page.assert_not_called()
        self.engine.YoutubeDL.assert_not_called()

    def test_cancelling_audio_never_starts_an_alternative_search(self):
        self.download.side_effect = dl.DownloadCancelled()
        self.assert_cancelled(dl.download_track)
        self.download.assert_called_once()

    def test_cancelling_cli_audio_never_starts_a_second_process(self):
        with patch.object(dl, "_mod_yt_dlp", return_value=None):
            self.cli.side_effect = dl.DownloadCancelled()
            self.assert_cancelled(dl.download_track)
        self.cli.assert_called_once()

    def test_cancelling_a_video_retry_stops_all_further_attempts(self):
        self.options["external_downloader"] = "aria2c"
        self.download.side_effect = [RuntimeError("HTTP Error 403: Forbidden"),
                                     dl.DownloadCancelled(), None]
        self.assert_cancelled(dl.download_video_mp4)
        self.assertEqual(self.download.call_count, 2)

    def _check_metadata_search(self, link, builder, **kwargs):
        def store_track(*args, **kwargs):
            (self.folder / "track.mp3").write_bytes(b"audio")
            return {"title": "Track"}

        self.search.side_effect = store_track
        query = "ytsearch1:Artist Track official audio"
        with patch.object(dl, builder, return_value=query) as metadata:
            dl.download_track(link, self.status, self.success, self.error, **kwargs)
        metadata.assert_called_once_with(link)
        self.search.assert_called_once()
        self.assertEqual(self.search.call_args.args[0], query)
        self.download.assert_not_called()
        self.cli.assert_not_called()
        self.error.assert_not_called()
        self.success.assert_called_once_with(str(self.folder))

    def test_spotify_track_uses_metadata_for_search(self):
        self._check_metadata_search("https://open.spotify.com/track/12345",
                                    "_build_spotify_search_query")

    def test_metadata_alone_does_not_count_as_a_completed_download(self):
        self.search.return_value = {"title": "Track"}
        with patch.object(dl, "_build_spotify_search_query", return_value="Artist Track"):
            dl.download_track("https://open.spotify.com/track/12345", self.status,
                              self.success, self.error)
        self.success.assert_not_called()
        self.error.assert_called_once()
        self.assertIn("no media file", self.error.call_args.args[0].lower())

    def test_soundcloud_respects_direct_download_preference(self):
        self._check_metadata_search("https://soundcloud.com/artist/track",
                                    "_build_soundcloud_search_query",
                                    soundcloud_direct_first=False)

    def test_soundcloud_set_never_starts_a_bulk_download(self):
        self._check_metadata_search("https://soundcloud.com/artist/sets/album",
                                    "_build_soundcloud_search_query")
