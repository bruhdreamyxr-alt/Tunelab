"""One audio request, including provider-specific searches and retry policy."""

from pathlib import Path
from typing import Any, Callable, Optional

import downloader as dl
from download_options import without_aria2

_NO_MATCH = "Could not find any matching track. Please check the spelling and try again."


def _soundcloud_failure(exc: Exception) -> str:
    message = str(exc).lower()
    if 'drm' in message:
        return "DRM-protected"
    if '403' in message or 'forbidden' in message:
        return "blocked"
    if '429' in message or 'too many' in message:
        return "rate-limited"
    if any(term in message for term in ('timed out', 'timeout', 'getaddrinfo')):
        return "network timeout"
    return "unavailable"


def _soundcloud_error(reason: str, exc: Exception) -> str:
    """Keep both failure causes, particularly when YouTube refused the search."""
    refusal = dl._youtube_refusal_reason(exc)
    if refusal:
        dl.note_network_block(refusal)
        dl.logger.warning("SoundCloud fallback hit a YouTube refusal: %s", exc)
        if not reason:
            return refusal
        return (f"The SoundCloud copy could not be downloaded ({reason}), "
                f"and the YouTube fallback could not run.\n\n{refusal}")
    if not reason:
        return f"Could not process SoundCloud track info:\n{exc}"
    if reason == "DRM-protected":
        why = ("The SoundCloud upload is DRM-protected, which no downloader can decrypt, "
               "so it was searched for on YouTube instead, and nothing there matched.")
    else:
        why = (f"The SoundCloud copy could not be downloaded ({reason}), so it was "
               "searched for on YouTube instead, and nothing there matched.")
    return f"{_NO_MATCH}\n\n{why}"


def _alternative_query(url: str, module: Any) -> str:
    """Use page metadata when available, falling back to the URL slug."""
    title, artist = "", ""
    if module is not None:
        try:
            with module.YoutubeDL({'quiet': True}) as ydl:
                info = ydl.extract_info(url, download=False)
                title = info.get('title', '')
                artist = info.get('artist', info.get('uploader', ''))
        except dl.DownloadCancelled:
            raise
        except Exception:
            pass
    if not title:
        parts = [p for p in url.split('/') if p]
        if parts:
            title = parts[-1].replace('-', ' ').replace('_', ' ').split('?')[0]
            artist = parts[-2].replace('-', ' ').replace('_', ' ') if len(parts) > 2 else ""
    if not artist and 'soundcloud.com' in url.lower():
        page = dl._soundcloud_fallback_text(url)
        if page:
            return page
    return f"{artist} {title}".strip() or url


class AudioDownload:
    """Hold per-request callbacks, output paths and options across retries."""

    def __init__(
        self,
        raw_input: str,
        status_callback: Callable[[str, str], Any],
        success_callback: Callable[[str], Any],
        error_callback: Callable[[str], Any],
        progress_callback: Optional[Callable[[float], Any]],
        detail_callback: Optional[Callable[[str, str], Any]],
    ) -> None:
        self.status = status_callback
        self.success = success_callback
        self.error = error_callback
        self.detail = detail_callback
        self.folder = dl.get_download_folder()
        self.template = dl.media_output_template(self.folder, raw_input)
        self.before = dl._snapshot_download_files(self.folder)
        self.source = dl._normalize_spotify_url(raw_input)
        self.options = dl.build_fast_yt_dlp_options(dl.get_base_dir(), self.template, audio_only=True)
        dl._apply_platform_headers(self.options, self.source)
        self.module = dl._mod_yt_dlp()
        if progress_callback:
            self.options['progress_hooks'] = [dl.build_progress_hook(self.status, progress_callback)]

    def run(self, soundcloud_direct_first: bool) -> None:
        source = self.source.lower()
        if 'soundcloud.com/' in source or 'snd.sc/' in source:
            self._soundcloud(soundcloud_direct_first)
        elif 'spotify.com/' in source or 'spotify.link/' in source:
            self._from_metadata("Spotify", dl._build_spotify_search_query,
                                "Searching YouTube for Spotify track...")
        else:
            self._direct_or_search()

    def _download(self, query: str, *, native: bool = False,
                  referer: str = 'https://www.youtube.com/') -> None:
        if self.module is None:
            dl._fallback_download_with_ytdlp_exe(
                query, self.template, audio_only=True, status_callback=self.status,
                perf_cfg={'use_aria2': False} if native else None, referer=referer,
            )
        else:
            options = without_aria2(self.options) if native else self.options
            with dl._build_youtube_dl(options) as ydl:
                ydl.download([query])

    def _search(self, query: str) -> Optional[dict]:
        if self.module is None:
            return None
        return dl._search_and_download_best(query, self.options, self.status)

    def _finish(self, source: str, best: Optional[dict] = None, *,
                path: Optional[str] = None) -> None:
        """Only report completion when the transfer left a usable audio file."""
        path = path or dl._find_latest_mp3(self.folder, before_files=self.before)
        if not path:
            self.error("Could not finish the audio download: no media file was produced.")
            return
        # The executable fallback has no info_dict hook to supply a title.
        if not dl.get_last_dl_metadata().get('title'):
            dl.set_last_dl_metadata(title=Path(path).stem)
        dl._report_mp3_artwork_status(
            self.folder, self.status, self.detail, source_ref=source,
            thumbnail_url=best.get('thumbnail') if best else None, audio_path=path,
        )
        self.success(self.folder)
        dl.clear_network_block()

    def _soundcloud(self, direct_first: bool) -> None:
        reason = ""
        if dl._SOUNDCLOUD_SET_RE.search(self.source):
            self.status("SoundCloud playlist/set detected — resolving to a single track on YouTube...",
                        "#f39c12")
        elif not direct_first:
            self.status("Direct SoundCloud download disabled — using YouTube...", "#f39c12")
        else:
            self.status("Attempting SoundCloud direct download...", "#f1c40f")
            try:
                self._download(self.source, referer='https://www.soundcloud.com/')
            except dl.DownloadCancelled:
                raise
            except Exception as exc:
                dl.logger.warning("SoundCloud direct download failed: %s", exc)
                if dl._is_aria2_failure(exc):
                    self.options = without_aria2(self.options)
                reason = _soundcloud_failure(exc)
                self.status(f"SoundCloud direct download {reason}. Trying YouTube fallback...",
                            "#f39c12")
                dl._remove_new_media_files(self.folder, self.before)
            else:
                path = dl._find_latest_mp3(self.folder, before_files=self.before)
                if path:
                    self._finish(self.source, path=path)
                    return
        self._from_metadata("SoundCloud", dl._build_soundcloud_search_query,
                            "SoundCloud fallback: searching YouTube...", reason)

    def _from_metadata(self, provider: str, build_query: Callable[[str], Optional[str]],
                       message: str, reason: str = "") -> None:
        self.status(f"Reading {provider} Metadata...", "#f1c40f")
        try:
            query = build_query(self.source)
            if not query:
                raise RuntimeError(f"Could not extract metadata from {provider} link.")
            self.status(message, "#f1c40f")
            best = self._search(query)
            if best is None:
                # Both providers return a complete ytsearch1 spec for this path.
                self._download(query)
            self._finish(query, best)
        except dl.DownloadCancelled:
            raise
        except Exception as exc:
            if provider == "SoundCloud":
                self.error(_soundcloud_error(reason, exc))
            else:
                self.error(f"Could not process {provider} track info:\n{exc}")

    def _blocked(self) -> bool:
        reason = dl.cached_network_block()
        if reason:
            self.status("YouTube refused this connection earlier. Skipping search...", "#e74c3c")
            self.error(reason)
        return bool(reason)

    def _search_error(self, exc: Exception) -> None:
        refusal = dl._youtube_refusal_reason(exc)
        if refusal:
            dl.note_network_block(refusal)
            dl.logger.warning("YouTube download hit a refusal: %s", exc)
        else:
            dl.logger.info("YouTube search returned no match (no refusal detected)")
        self.error(refusal or _NO_MATCH)

    def _direct_or_search(self) -> None:
        query = self.source
        is_url = query.startswith(('http://', 'https://'))
        if not is_url and self._blocked():
            return
        best = None
        if is_url:
            self.status("Downloading audio...", "#f1c40f")
        else:
            self.status("Searching YouTube...", "#f1c40f")
            best = self._search(query)
            if best is None:
                query = f"ytsearch1:{query} official audio"
        try:
            if best is None:
                referer = ('https://www.tiktok.com/' if dl._TIKTOK_URL_RE.search(query)
                           else 'https://www.youtube.com/')
                self._download(query, referer=referer)
            self._finish(query, best)
        except dl.DownloadCancelled:
            raise
        except Exception as exc:
            if self.options.get('external_downloader') and dl._is_aria2_failure(exc):
                if self._retry_native(query):
                    return
            if is_url:
                self._alternative(exc)
            else:
                self._search_error(exc)

    def _cleanup(self) -> None:
        dl._remove_new_media_files(self.folder, self.before)
        dl._remove_new_thumbnail_files(self.folder, self.before)

    def _retry_native(self, query: str) -> bool:
        self.status("aria2 timed out. Retrying audio with the built-in downloader...", "#f39c12")
        try:
            self._download(query, native=True)
            self._finish(query)
            return True
        except dl.DownloadCancelled:
            raise
        except Exception:
            self._cleanup()
            return False

    def _alternative(self, exc: Exception) -> None:
        if dl._INSTAGRAM_URL_RE.search(self.source):
            self._cleanup()
            self.error(dl._clean_error_text(
                f"MP3 Error: Could not download from Instagram.\n\n{exc}",
                "MP3 Error: Could not download from Instagram. Instagram may require login or the post may be private.",
            ))
            return
        if any(site in self.source.lower() for site in
               ('youtube.com/', 'youtu.be/', 'tiktok.com/', 'instagram.com/')):
            self.status("Direct audio download failed. Trying YouTube alternative...", "#f39c12")
        else:
            self.status("Link protected. Reading track info...", "#f1c40f")
        if self._blocked():
            return
        query = _alternative_query(self.source, self.module)
        self.status("Searching YouTube Alternative...", "#f1c40f")
        try:
            if self.module is None:
                self._download(f"ytsearch1:{query} official audio")
            elif self._search(query) is None:
                raise RuntimeError("No matching YouTube track was found.")
            self._finish(query)
        except dl.DownloadCancelled:
            raise
        except Exception as exc:
            self._search_error(exc)
