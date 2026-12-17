"""Video download, transport retries and fallback discovery."""

import re
from typing import Any, Callable, Optional

import downloader as dl
from download_options import without_aria2


def _page(url: str, limit: int, timeout: int) -> str:
    try:
        req = dl._url_request(url, headers={"User-Agent": "Mozilla/5.0"})
        with dl._urlopen(req, timeout=timeout) as response:
            return response.read(limit).decode('utf-8', errors='replace')
    except dl.DownloadCancelled:
        raise
    except Exception:
        return ""


def _media_urls(page: str) -> list[str]:
    """Keep discovery order, trying each matching stream at most once."""
    patterns = (
        r'https?://[^"\'\s<>]+\.m3u8(?:\?[^"\'\s<>]*)?',
        r'https?://[^"\'\s<>]+\.(?:mp4|webm)(?:\?[^"\'\s<>]*)?',
        r'file\s*[:=]\s*"(https?://[^"]+)"',
        r"file\s*[:=]\s*'(https?://[^']+)'",
        r'"file"\s*:\s*"(https?://[^"]+)"',
    )
    return list(dict.fromkeys(
        url for pattern in patterns for url in re.findall(pattern, page, flags=re.IGNORECASE)
    ))


def _fallback_title(url: str, module: Any) -> Optional[str]:
    if module is None:
        page = _page(url, 65536, 10)
        match = re.search(r'<title>(.*?)</title>', page, flags=re.IGNORECASE | re.DOTALL)
        return re.sub(r'\s+', ' ', match.group(1)).strip() if match else None
    try:
        with module.YoutubeDL({'quiet': True}) as ydl:
            info = ydl.extract_info(url, download=False)
            return info.get('title') if isinstance(info, dict) else None
    except dl.DownloadCancelled:
        raise
    except Exception:
        return None


class VideoDownload:
    def __init__(
        self,
        url: str,
        status_callback: Callable[[str, str], Any],
        success_callback: Callable[[str], Any],
        error_callback: Callable[[str], Any],
        progress_callback: Optional[Callable[[float], Any]],
    ) -> None:
        self.url = url
        self.status = status_callback
        self.success = success_callback
        self.error = error_callback
        self.folder = dl.get_download_folder()
        # A retry must keep the same Instagram-safe output filename.
        self.template = dl.media_output_template(self.folder, url)
        self.options = dl.build_fast_yt_dlp_options(
            base_dir=dl.get_base_dir(), output_template=self.template, audio_only=False,
        )
        dl._apply_platform_headers(self.options, url)
        self.before = dl._snapshot_download_files(self.folder)
        if progress_callback:
            self.options['progress_hooks'] = [dl.build_progress_hook(self.status, progress_callback)]
        self.module = dl._mod_yt_dlp()

    def _transfer(self, source: str, options: dict) -> None:
        if self.module is not None:
            with dl._build_youtube_dl(options) as ydl:
                ydl.download([source])
        else:
            # The CLI builds its own options. Forward an explicit native
            # retry so it doesn't re-enable aria2 from saved preferences.
            native = self.options.get('external_downloader') and not options.get('external_downloader')
            dl._fallback_download_with_ytdlp_exe(
                source, self.template, audio_only=False, status_callback=self.status,
                perf_cfg={'use_aria2': False} if native else None,
                format_override=options.get('format') if source == self.url else None,
                referer=('https://www.tiktok.com/' if dl._TIKTOK_URL_RE.search(source)
                         else 'https://www.youtube.com/'),
            )

    def _try_transfer(self, source: str, options: dict) -> Optional[Exception]:
        """Allow retries on errors, but stop the entire job on cancellation."""
        try:
            self._transfer(source, options)
        except dl.DownloadCancelled:
            raise
        except Exception as exc:
            return exc
        dl._remove_new_thumbnail_files(self.folder, self.before)
        self.success(self.folder)
        return None

    def run(self) -> None:
        self.status("Downloading video...", "#f1c40f")
        error = self._try_transfer(self.url, self.options)
        if error is None:
            return

        message = dl._clean_error_text(error)
        forbidden = '403' in message or 'Forbidden' in message
        external = self.options.get('external_downloader')
        if external and dl._is_aria2_failure(message):
            self.status("aria2 timed out. Retrying with the built-in downloader...", "#f39c12")
            retry_error = self._try_transfer(self.url, without_aria2(self.options))
            if retry_error is None:
                return
            message = dl._clean_error_text(retry_error, message)

        # A lookup on a different platform won't retrieve the requested post.
        if dl._INSTAGRAM_URL_RE.search(self.url):
            detail = message or "Instagram may require login or the post may be private."
            self.error(f"MP4 Error: Could not download from Instagram.\n\n{detail}")
            return

        if forbidden and self._retry_forbidden():
            return
        if not self._find_alternative():
            self.error(f"MP4 Error: {error}")

    def _retry_forbidden(self) -> bool:
        if self.options.get('external_downloader'):
            self.status("Retrying without external downloader (403 blocked)...", "#f39c12")
            if self._try_transfer(self.url, without_aria2(self.options)) is None:
                return True
        self.status("Retrying with alternate player client (403 blocked)...", "#f39c12")
        alternate = dict(self.options)
        alternate['extractor_args'] = {
            'youtube': {'player_client': ['tv_embedded', 'web_safari', 'mweb'], 'web_rtc': ['0']},
        }
        return self._try_transfer(self.url, alternate) is None

    def _find_alternative(self) -> bool:
        self.status("Primary download failed. Searching page for direct media URLs...", "#f39c12")
        for stream_url in _media_urls(_page(self.url, 200000, 15)):
            self.status(f"Found direct media: {stream_url}", "#f1c40f")
            if self._try_transfer(stream_url, self.options) is None:
                return True

        self.status("Primary download failed. Attempting fallback search...", "#f39c12")
        title = _fallback_title(self.url, self.module)
        if not title:
            return False
        return self._try_transfer(f"ytsearch1:{title}", self.options) is None
