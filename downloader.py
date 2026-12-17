"""Shared download state and stable entry points for TuneLab.

Provider, engine, file and option helpers are re-exported here. These helpers
resolve shared settings and callbacks from this module at call time. Audio and
video jobs load on demand alongside the search and artwork implementations.
"""

import importlib
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional, cast

import download_platforms as _platforms
import download_engine as _engine
import download_options as _options
import download_files as _files

# Preserve the import paths used by the desktop and existing integrations.
_TIKTOK_URL_RE = _platforms._TIKTOK_URL_RE
_INSTAGRAM_URL_RE = _platforms._INSTAGRAM_URL_RE
_BROWSER_UA = _platforms._BROWSER_UA
_SOUNDCLOUD_SET_RE = _platforms._SOUNDCLOUD_SET_RE
_normalize_spotify_url = _platforms._normalize_spotify_url
_spotify_embed_metadata = _platforms._spotify_embed_metadata
_apply_platform_headers = _platforms._apply_platform_headers
media_output_template = _platforms.media_output_template

get_ytdlp_version = _engine.get_ytdlp_version
update_ytdlp = _engine.update_ytdlp
_YTDLP_RELEASES_API = _engine._YTDLP_RELEASES_API
_parse_version_tuple = _engine._parse_version_tuple
_UPDATE_CHECK_CACHE = _engine._UPDATE_CHECK_CACHE
_update_check_done_today = _engine._update_check_done_today
_mark_update_check_done = _engine._mark_update_check_done
check_ytdlp_update_available = _engine.check_ytdlp_update_available
_get_ytdlp_exe = _engine._get_ytdlp_exe
_writable_ytdlp_copy = _engine._writable_ytdlp_copy
_kill_process_tree = _engine._kill_process_tree
_run_yt_dlp_exe = _engine._run_yt_dlp_exe
can_resolve_preview = _engine.can_resolve_preview
resolve_preview_stream = _engine.resolve_preview_stream
_build_youtube_dl = _engine._build_youtube_dl

build_fast_yt_dlp_options = _options.build_fast_yt_dlp_options
_fallback_download_with_ytdlp_exe = _options._fallback_download_with_ytdlp_exe

_snapshot_download_files = _files._snapshot_download_files
_remove_new_media_files = _files._remove_new_media_files
_remove_new_thumbnail_files = _files._remove_new_thumbnail_files
_find_latest_mp3 = _files._find_latest_mp3
pick_produced_media_file = _files.pick_produced_media_file
_safe_remove_path = _files._safe_remove_path
clear_app_cache = _files.clear_app_cache

logger = logging.getLogger("universal_audio_studio.downloader")

_ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def clean_url(url: str) -> str:
    """Strip tracking parameters (utm_*) from a URL."""
    if not url:
        return url
    try:
        from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
        parsed = urlparse(url)
        if not parsed.query:
            return url
        params = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                  if not k.lower().startswith("utm_")]
        new_query = urlencode(params)
        return urlunparse((parsed.scheme, parsed.netloc, parsed.path,
                          parsed.params, new_query, parsed.fragment))
    except Exception:
        return url


def _strip_ansi(text: Any) -> str:
    """Remove terminal ANSI control sequences from error strings."""
    if text is None:
        return ""
    text = str(text)
    return _ANSI_ESCAPE_RE.sub("", text)


def _clean_error_text(text: Any, fallback: str = "") -> str:
    """Best-effort sanitization of yt-dlp/CLI error output for UI display."""
    cleaned = _strip_ansi(text).strip()
    return cleaned if cleaned else fallback
    
# The "Sign in to confirm you're not a bot" wall is keyed to the network, not
# to the query: it answers identically for every track, so re-running it for
# each new title only spends a round-trip to reach the same dead end. Remember
# it briefly so later searches can say why immediately, and expire the note
# because these walls do sometimes lift (network change, VPN on/off).
_network_blocked_reason: str = ""
_network_blocked_at: float = 0.0
_NETWORK_BLOCK_TTL = 1800.0  # seconds; re-probe the network after this


def note_network_block(reason: str) -> None:
    """Record a YouTube refusal so the next search can report it for free."""
    global _network_blocked_reason, _network_blocked_at
    _network_blocked_reason = reason
    _network_blocked_at = time.monotonic()
    logger.warning("YouTube refused this network: %s",
                   reason.strip().splitlines()[0] if reason.strip() else "unknown")


def cached_network_block() -> str:
    """A still-valid refusal message, or '' when the network may be fine now."""
    if not _network_blocked_reason:
        return ""
    if time.monotonic() - _network_blocked_at > _NETWORK_BLOCK_TTL:
        return ""
    return _network_blocked_reason


def clear_network_block() -> None:
    """Forget a cached refusal, so the next search genuinely probes again."""
    global _network_blocked_reason, _network_blocked_at
    _network_blocked_reason = ""
    _network_blocked_at = 0.0


def _is_aria2_failure(text: Any) -> bool:
    """Return whether an error indicates that aria2 itself failed."""
    cleaned = _clean_error_text(text).lower()
    return "aria2c exited with code" in cleaned or ("aria2c" in cleaned and "code 28" in cleaned)


def _youtube_refusal_reason(text: Any) -> str:
    """What YouTube answered when it *refused*, or '' when it simply had no match.

    "Could not find any matching track. Please check the spelling and try
    again." is only true when YouTube answered and nothing fit. When the search
    never ran -- the IP-level "Sign in to confirm you're not a bot" wall, a 403,
    a 429 -- the spelling is not the problem, and saying it is sends people off
    to retype a title that was already correct. The wall answers identically for
    every track, and that is the only visible tell that it is the connection
    rather than the query.
    """
    cleaned = _clean_error_text(text).lower()
    if not cleaned:
        return ""
    if "not a bot" in cleaned or "sign in to confirm" in cleaned:
        return (
            "YouTube refused the search: it wants this connection to sign in "
            "(\"Sign in to confirm you're not a bot\").\n\n"
            "The search never ran, so this is not a spelling problem - the track "
            "and artist may be exactly right. YouTube answers this way for every "
            "title from this network.\n\n"
            "What still works: paste the track's SoundCloud link, because "
            "SoundCloud downloads do not go through YouTube. Otherwise try again "
            "later, from another network, or through a VPN."
        )
    # yt-dlp embeds the video ID in its error strings ("ERROR: [youtube]
    # 8sN4030kX: Video unavailable"), so a bare substring test for 403/429
    # misreads any ID that happens to contain those digits. Require a word
    # boundary so only a standalone status code counts.
    if re.search(r"\b403\b", cleaned) or "forbidden" in cleaned:
        return (
            "YouTube refused the search (HTTP 403: Forbidden).\n\n"
            "It never answered, so this is not a spelling problem - the search did "
            "not run. Try again later, from another network, or through a VPN."
        )
    if re.search(r"\b429\b", cleaned) or "too many requests" in cleaned:
        return (
            "YouTube is rate-limiting this network (HTTP 429: Too Many Requests).\n\n"
            "The search never ran, so the spelling is not the problem. Wait a few "
            "minutes and try again."
        )
    return ""


def _no_window_kwargs() -> dict:
    """Subprocess kwargs that hide the console window on Windows only.

    ``creationflags`` is a Windows-only ``subprocess`` parameter: CPython's
    POSIX implementation raises ``ValueError("creationflags is only supported
    on Windows platforms")`` whenever it is non-zero. Passing CREATE_NO_WINDOW
    unconditionally would therefore crash every subprocess call -- downloads,
    yt-dlp.exe, ffmpeg, previews and studio export -- the moment the app runs
    on macOS or Linux, so the flag is applied only where it means something.
    """
    if os.name == "nt":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def open_in_file_manager(path: str) -> None:
    """Open *path* in the platform's file manager (Explorer/Finder/xdg)."""
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception as e:
        logger.debug("Could not open folder %s: %s", path, e)


class DownloadCancelled(Exception):
    """Raised when the user cancels an in-flight download."""


# One download runs at a time (the UI serialises jobs). This event is checked
# by progress hooks and the yt-dlp.exe runner so a cancel request halts work
# mid-download instead of waiting for it to finish.
_ACTIVE_CANCEL = threading.Event()


def request_cancel_download() -> bool:
    """Request cancellation of the active download.

    Returns True when a request was registered (i.e. a download may be
    running), False when nothing needed cancelling.
    """
    if _ACTIVE_CANCEL.is_set():
        return False
    _ACTIVE_CANCEL.set()
    return True


def is_download_cancel_requested() -> bool:
    """True if the user asked the current download to stop."""
    return _ACTIVE_CANCEL.is_set()


def begin_download_session() -> None:
    """Reset any stale cancellation flag; call when a NEW download starts."""
    _ACTIVE_CANCEL.clear()
    # Also drop metadata left over from the previous download. Without this a
    # direct link (which resolves no metadata of its own) would inherit the last
    # search result's artist/title/artwork and tag the new file wrongly.
    _last_dl_metadata.clear()


def _url_request(url: str, headers: dict[str, str]):
    import urllib.request
    return urllib.request.Request(url, headers=headers)


def _urlopen(url: Any, timeout: float):
    import urllib.request
    return urllib.request.urlopen(url, timeout=timeout)


# ---------------------------------------------------------------------------
# Optional heavy dependencies (lazy)
# ---------------------------------------------------------------------------
# mutagen, yt_dlp, Pillow, soundfile and pedalboard together cost well over a
# second of import time, and every one of them is only needed once the user
# actually downloads, tags, previews or processes a file. Importing them here
# meant every launch paid that cost - including the ones that never download
# anything. They are resolved on first use instead, and the results are cached
# so the second call is a dict lookup.
#
# PEP 562 __getattr__ below keeps ``downloader.yt_dlp`` and friends working as
# module attributes for the tests and any external tooling, so nothing outside
# this file has to know the difference.
_optional_modules: dict = {}


def _optional_import(name: str):
    """Import *name* once, caching the module (or ``None`` if unavailable)."""
    if name in _optional_modules:
        return _optional_modules[name]
    try:
        module = importlib.import_module(name)
    except Exception:
        logger.debug("Optional dependency %s is unavailable", name, exc_info=True)
        module = None
    _optional_modules[name] = module
    return module


def _mod_yt_dlp():
    """The ``yt_dlp`` module, or ``None`` when it is not installed."""
    return _optional_import('yt_dlp')


def _mod_mutagen():
    """The ``mutagen`` module, or ``None`` when it is not installed."""
    return _optional_import('mutagen')


def _mod_image():
    """Pillow's ``Image`` module, or ``None`` when it is not installed."""
    pil = _optional_import('PIL.Image')
    return pil


def _mod_soundfile():
    """The ``soundfile`` module, or ``None`` when it is not installed."""
    return _optional_import('soundfile')


def _dsp_backends():
    """Resolve pedalboard's ``(AudioFile, Pedalboard, Reverb)`` trio.

    Returns a 3-tuple of either the real classes or ``None``, matching what the
    eager import used to leave in the module globals. The Slowed + Reverb DSP
    path checks all three before using any of them, so it degrades to a clear
    "install pedalboard" message rather than an AttributeError.
    """
    if 'pedalboard_dsp' in _optional_modules:
        return _optional_modules['pedalboard_dsp']
    try:
        board_mod = importlib.import_module('pedalboard')
        io_mod = importlib.import_module('pedalboard.io')
        resolved = (io_mod.AudioFile, board_mod.Pedalboard, board_mod.Reverb)
    except Exception:
        logger.debug("pedalboard is unavailable", exc_info=True)
        resolved = (None, None, None)
    _optional_modules['pedalboard_dsp'] = resolved
    return resolved


def __getattr__(name: str):
    """Resolve the historically module-level optional deps on first access.

    These were plain globals before; keeping them working as attributes means
    ``downloader.yt_dlp`` still means "the module, or None" for callers outside
    this file, without the import cost moving back to startup.
    """
    if name == 'sf':
        return _mod_soundfile()
    if name == 'mutagen':
        return _mod_mutagen()
    if name == 'yt_dlp':
        return _mod_yt_dlp()
    if name == 'Image':
        return _mod_image()
    if name in ('Reverb', 'AudioFile', 'Pedalboard'):
        return _dsp_backends()[{'Reverb': 2, 'AudioFile': 0, 'Pedalboard': 1}[name]]
    if name in ('_SEARCH_FILLER', '_ITUNES_SEARCH_URL', '_VARIANT_TOKENS'):
        import download_search
        return getattr(download_search, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# Global performance configuration (modifiable from UI)
ARIA2_MAX_CONNECTIONS = 16  # aria2's hard limit for --max-connection-per-server (-x)

DEFAULT_PERF_CONFIG = {
    'use_aria2': True,
    'aria2_connections': 16,
    'concurrent_fragment_downloads': 8,
    'http_chunk_size': 1 << 20,
    'max_video_resolution': 'Best (up to 4K)',
}

VIDEO_RESOLUTION_OPTIONS = ['Best (up to 4K)', '1080p', '720p', '480p']
_VIDEO_RESOLUTION_MAP = {'1080p': '1080', '720p': '720', '480p': '480'}


def video_format_string(max_resolution: str = 'Best (up to 4K)') -> str:
    """Return a yt-dlp format selector capped at *max_resolution*.

    'Best (up to 4K)' keeps the existing unrestricted behavior. Otherwise we
    restrict the video stream to the chosen height (e.g. 1080p -> bestvideo[height<=1080]),
    which saves time, disk and bandwidth when 4K isn't needed.
    """
    height = _VIDEO_RESOLUTION_MAP.get(max_resolution)
    if height is None or height == 'best':
        # No cap requested (or unrecognized value) — unrestricted best.
        return 'bestvideo*+bestaudio/best'
    return f'bestvideo[height<={height}]+bestaudio/best[height<={height}]/best'


# Compatibility-first format sorting for video downloads.
#
# There is deliberately no post-download conversion in this app: what
# yt-dlp picks is what ships, so the pick itself must work everywhere —
# import straight into After Effects (and any other editor) and play in
# any player/browser. Hence codec outranks resolution:
#   vcodec:h264 — H.264 imports everywhere; VP9/AV1/HEVC are common top
#                 rungs that VLC plays but editors reject;
#   res         — within the chosen codec always take the highest rung,
#                 so a 4K H.264 offering still beats 1080p H.264;
#   +hdr        — prefer SDR at a tie (HDR needs tone-mapping that most
#                 players and editors handle inconsistently);
#   acodec:aac  — AAC over Opus; quality last as the final tie-break.
# This list was resolution-first for a while (it maximized pixels, and an
# afterwards re-encode handled the occasional VP9/AV1 pick). With that
# conversion gone, a platform whose only top rung is VP9/AV1 now returns
# the best H.264 rung instead: the lower resolution is the price of a
# file that works with no extra steps.
VIDEO_FORMAT_SORT_FIELDS = ['vcodec:h264', 'res', '+hdr', 'acodec:aac', 'quality']

performance_config = dict(DEFAULT_PERF_CONFIG)


def _clamp_aria2_connections(value) -> int:
    """Keep aria2 per-server concurrency inside aria2's supported range (1-16).

    Passing a larger value makes aria2 abort with exit code 28 ("We encountered a
    problem while processing the option...") which yt-dlp surfaces as:
    ERROR: aria2c exited with code 28
    """
    try:
        conn = int(value)
    except (TypeError, ValueError):
        conn = ARIA2_MAX_CONNECTIONS
    return max(1, min(conn, ARIA2_MAX_CONNECTIONS))


# The Performance page's fragment slider spans 1..FRAGMENT_DOWNLOADS_MAX, and
# this is the clamp that keeps the two in step.
FRAGMENT_DOWNLOADS_MAX = 32


def _clamp_fragment_downloads(value) -> int:
    """Keep yt-dlp's fragment concurrency inside a range that actually works.

    The slider can only produce 1..32, so this only matters for a hand-edited or
    corrupted prefs value - but the failure is quiet rather than loud: yt-dlp
    accepts 0 and negative numbers without complaint, and 0 simply means
    fragments are fetched one at a time. A user who edited the file to 500000
    would open 500000 sockets.
    """
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = DEFAULT_PERF_CONFIG['concurrent_fragment_downloads']
    return max(1, min(n, FRAGMENT_DOWNLOADS_MAX))


def perf_cfg_from_prefs(prefs: Optional[dict] = None) -> dict:
    """Build a sanitized perf config from saved prefs (or defaults).

    Single source of truth for the default values AND the aria2 clamp, so the
    UI never has to hardcode or re-clamp them. Missing/invalid keys fall back to
    defaults, and aria2_connections is always clamped to a safe range.
    """
    prefs = prefs or {}
    cfg = dict(DEFAULT_PERF_CONFIG)
    cfg['use_aria2'] = bool(prefs.get('use_aria2', DEFAULT_PERF_CONFIG['use_aria2']))
    cfg['aria2_connections'] = _clamp_aria2_connections(
        prefs.get('aria2_connections', DEFAULT_PERF_CONFIG['aria2_connections']))
    cfg['concurrent_fragment_downloads'] = _clamp_fragment_downloads(
        prefs.get('concurrent_fragment_downloads',
                  DEFAULT_PERF_CONFIG['concurrent_fragment_downloads']))
    try:
        cfg['http_chunk_size'] = int(prefs.get('http_chunk_size', DEFAULT_PERF_CONFIG['http_chunk_size']))
    except (TypeError, ValueError):
        cfg['http_chunk_size'] = DEFAULT_PERF_CONFIG['http_chunk_size']
    res = str(prefs.get('max_video_resolution', DEFAULT_PERF_CONFIG['max_video_resolution']))
    cfg['max_video_resolution'] = res if res in VIDEO_RESOLUTION_OPTIONS else DEFAULT_PERF_CONFIG['max_video_resolution']
    return cfg


def set_performance_config(cfg: dict):
    """Update the module-level performance configuration.

    Expected keys: use_aria2 (bool), aria2_connections (int), concurrent_fragment_downloads (int), http_chunk_size (int)
    """
    cfg = dict(cfg)
    if 'aria2_connections' in cfg:
        cfg['aria2_connections'] = _clamp_aria2_connections(cfg['aria2_connections'])
    performance_config.update(cfg)


# --- Speed callback for UI speed label ---
_speed_ui_callback: Optional[Callable[[str], Any]] = None


def set_speed_ui_callback(cb: Optional[Callable[[str], Any]]):
    """Set the callback used to push live download speed to the UI.
    
    Called with a formatted speed string (e.g. "2.4 MiB/s • ETA 0:15").
    Pass "" to clear the label. Pass None to disable.
    """
    global _speed_ui_callback
    _speed_ui_callback = cb


# --- Runtime Execution Base Paths ---
def get_base_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _user_data_base() -> Optional[str]:
    """Return this platform's per-user data root, or ``None`` if unknown.

    Mirrors ``download_queue._user_data_base`` so history, the artwork cache and
    the updatable yt-dlp copy all land in the *same* folder. Windows uses
    ``%APPDATA%``/``%LOCALAPPDATA%``, macOS ``~/Library/Application Support``
    and Linux/BSD ``$XDG_DATA_HOME`` or ``~/.local/share``. The macOS/Linux
    branches matter because neither Windows variable exists there, which
    previously made writes target the (unwritable) ``.app`` bundle.
    """
    base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
    if base:
        return base
    if sys.platform == "darwin":
        home = os.path.expanduser("~")
        if home and home != "~":
            return os.path.join(home, "Library", "Application Support")
        return None
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return xdg
    home = os.path.expanduser("~")
    if home and home != "~":
        return os.path.join(home, ".local", "share")
    return None


def _get_user_data_dir() -> str:
    """Return a writable per-user directory for runtime data (caches).

    The packaged app installs under ``C:\\Program Files``, which standard users
    cannot write to. ``get_base_dir()`` therefore points at a read-only folder
    in frozen builds and must never be used as a write target. This returns the
    platform's per-user data folder (the same one history/queue use) and falls
    back to the executable/module folder only if that is unavailable.
    """
    base = _user_data_base()
    if base:
        target = os.path.join(base, "AudioDownloader")
        try:
            os.makedirs(target, exist_ok=True)
            return target
        except Exception:
            pass
    return get_base_dir()


def _bundle_search_dirs() -> list:
    """Every folder a bundled helper may live in, most specific first.

    PyInstaller 6 in onedir mode puts the collected binaries in a ``_internal``
    subfolder *next to* the app EXE, not in the EXE's own folder. Only the
    onefile extraction dir (``sys._MEIPASS``) is handled by the first candidate
    below, so a onedir build had no candidate for ``_internal`` at all - which
    is why a shipped ``_internal\\aria2c.exe`` was reported as "aria2 not
    installed" while the file sat a few hundred KB from the executable.
    """
    dirs = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(meipass)
    exe_dir = os.path.dirname(os.path.abspath(getattr(sys, "executable", "") or ""))
    if exe_dir:
        # onedir bundle: <app dir>\\ and <app dir>\\_internal\\
        dirs.append(os.path.join(exe_dir, "_internal"))
        dirs.append(exe_dir)
    dirs.append(os.path.dirname(os.path.abspath(__file__)))

    # A frozen onedir build has sys._MEIPASS *pointing at* the _internal folder,
    # and __file__ living inside it too, so all three candidates above collapse
    # to the same path and the list reads "X, X, X" - which now looks bad,
    # because the aria2 dialog prints these folders to the user. Order is
    # preserved, first occurrence wins, and paths are compared case-insensitively
    # because Windows does.
    seen = set()
    unique = []
    for folder in dirs:
        if not folder:
            continue
        key = os.path.normcase(os.path.abspath(folder))
        if key in seen:
            continue
        seen.add(key)
        unique.append(folder)
    return unique


def find_bundled_exe(name: str, include_path: bool = False) -> Optional[str]:
    """Locate a helper executable shipped with the app.

    Search order: the PyInstaller bundle dir (``_internal`` for 6.x onedir, the
    temp extraction dir for onefile), the folder next to the app EXE, the
    source folder, then PATH when *include_path* is true. Returns ``None``
    when not found.
    """
    for folder in _bundle_search_dirs():
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate):
            return candidate
    if include_path:
        stem, _, _ = name.rpartition(".")
        found = shutil.which(name) or shutil.which(stem) if stem else shutil.which(name)
        if found:
            return found
    return None


def helper_exe_names(stem: str) -> tuple:
    """Candidate filenames for a bundled helper on this platform.

    Windows bundles ship as ``ffmpeg.exe``; macOS/Linux ones as ``ffmpeg``.
    The other spelling is still tried second so a bundle produced on a
    different OS resolves instead of silently reporting "not installed".
    """
    if os.name == "nt":
        return (stem + ".exe", stem)
    return (stem, stem + ".exe")


def find_helper(stem: str, include_path: bool = False) -> Optional[str]:
    """Locate a bundled helper by *stem* (e.g. ``"ffmpeg"``) on any platform."""
    for name in helper_exe_names(stem):
        found = find_bundled_exe(name, include_path=include_path)
        if found:
            return found
    return None


def get_ffmpeg_location() -> str:
    """Return a directory containing a usable ffmpeg for yt-dlp's ffmpeg_location.

    Resolves the actual bundled ffmpeg (PyInstaller 6 keeps it under
    ``_internal``), falling back to the runtime base dir and finally PATH.
    """
    exe = find_helper("ffmpeg", include_path=True)
    if exe:
        return os.path.dirname(exe)
    return get_base_dir()


def get_fast_downloader_path():
    """Return the path to an aria2 executable, or None if not found.

    Search order: bundled with the app (PyInstaller _internal / exe dir / source
    dir), then the system PATH. This way a packaged aria2c.exe ships with the
    app and works without the user installing anything.
    """
    # 1) Bundled with the app (PyInstaller _internal, exe dir, source dir)
    bundled = find_helper("aria2c")
    if bundled:
        return bundled
    # 2) System PATH
    for exe in ("aria2c", "aria2c.exe"):
        path = shutil.which(exe)
        if path:
            return path
    return None


def get_download_folder() -> str:
    """Current save directory for downloads.

    Returns the user-chosen override when it points at a real directory,
    otherwise the standard Downloads folder.
    """
    override = _DOWNLOAD_FOLDER_OVERRIDE
    if override and os.path.isdir(override):
        return override
    return str(Path.home() / "Downloads")


# Set by the UI when the user picks a custom save location (see
# set_download_folder / ui._choose_save_folder). Empty string = default.
_DOWNLOAD_FOLDER_OVERRIDE = ""


def set_download_folder(path: str) -> None:
    """Persist this session's download folder override ('' restores default).

    The value is validated lazily by get_download_folder(), so a folder that
    later disappears falls back to ~/Downloads automatically.
    """
    global _DOWNLOAD_FOLDER_OVERRIDE
    _DOWNLOAD_FOLDER_OVERRIDE = str(path or '').strip()


# ---- Audio output format presets (#2) -------------------------------------
AUDIO_FORMATS: dict[str, dict] = {
    # quality: yt-dlp semantics -- <=10 is the VBR scale (0 best), >10 means
    # an explicit bitrate in kbps. None means lossless/irrelevant.
    'mp3_vbr': {'label': 'MP3 (VBR High)',   'codec': 'mp3',  'quality': '2'},
    'mp3_320': {'label': 'MP3 320 kbps',     'codec': 'mp3',  'quality': '320'},
    'flac':    {'label': 'FLAC (Lossless)',  'codec': 'flac', 'quality': None},
    'wav':     {'label': 'WAV (Lossless)',   'codec': 'wav',  'quality': None},
    'opus':    {'label': 'Opus',             'codec': 'opus', 'quality': '0'},
}
_CURRENT_AUDIO_FORMAT = 'mp3_vbr'


def set_audio_format(key: str) -> None:
    """Select the audio preset used by every MP3/audio download path."""
    global _CURRENT_AUDIO_FORMAT
    if key not in AUDIO_FORMATS:
        logger.warning("Unknown audio format %r; keeping %r", key, _CURRENT_AUDIO_FORMAT)
        return
    _CURRENT_AUDIO_FORMAT = key


def get_audio_format() -> str:
    return _CURRENT_AUDIO_FORMAT


def get_audio_extension() -> str:
    """File extension produced by the currently selected audio preset."""
    fmt = AUDIO_FORMATS.get(_CURRENT_AUDIO_FORMAT, AUDIO_FORMATS['mp3_vbr'])
    return '.' + fmt['codec']


def _capture_download_metadata(progress: dict) -> None:
    """Record artist/title from a download's ``info_dict`` for ID3 tagging.

    Progress hooks run *during* the transfer, so the post-download tag writer
    gets real values even for a direct link -- where no search step ran to
    populate them. Canonical metadata resolved by the search path is never
    second-guessed: if a title is already present we leave it alone.
    """
    info = progress.get('info_dict') or {}
    if not isinstance(info, dict):
        return
    title = info.get('title') or ''
    if not title:
        return
    current = get_last_dl_metadata()
    if current.get('title'):
        # The search path already resolved canonical metadata for this track.
        return
    artist = (info.get('artist') or info.get('uploader')
              or info.get('creator') or info.get('channel') or '')
    set_last_dl_metadata(
        artist=artist,
        title=title,
        album=current.get('album') or '',
        genre=current.get('genre') or '',
        year=current.get('year') or '',
        artwork_path=current.get('artwork_path') or '',
    )


def build_progress_hook(status_callback: Callable[[str, str], Any], progress_callback: Optional[Callable[[float], Any]] = None, speed_callback: Optional[Callable[[str], Any]] = None):
    def hook(progress):
        # Cooperative cancellation: abort the transfer as soon as the flag is
        # seen. Raising here propagates through YoutubeDL.download().
        if is_download_cancel_requested():
            raise DownloadCancelled("Download cancelled by user.")
        # Grab artist/title so a direct link or the exe fallback still ends up
        # with correct tags (and a real title in history).
        try:
            _capture_download_metadata(progress)
        except Exception:
            pass
        status = progress.get('status')
        if status == 'downloading':
            percent_str = progress.get('_percent_str', '0%').strip()
            try:
                percent = float(percent_str.replace('%', '')) / 100.0
            except Exception:
                percent = 0.0
            if progress_callback:
                progress_callback(percent)
            eta = progress.get('_eta_str', 'Unknown')
            speed = progress.get('_speed_str', '')
            status_callback(f"Downloading... {percent_str} ETA {eta}", "#3498db")
            speed_text = f"{speed} • ETA {eta}" if speed else ""
            if speed_callback and speed_text:
                speed_callback(speed_text)
            if _speed_ui_callback and speed_text:
                _speed_ui_callback(speed_text)
        elif status == 'finished':
            if progress_callback:
                progress_callback(1.0)
            if speed_callback:
                speed_callback("")
            if _speed_ui_callback:
                _speed_ui_callback("")
            status_callback("Finalizing download...", "#3498db")
    return hook


def _strip_zone_identifier(filepath: str) -> None:
    """Remove the 'Mark of the Web' ADS that Windows attaches to downloaded files.

    Windows Defender flags files with the Zone.Identifier alternate data stream
    (the 'Mark of the Web') and may quarantine them. Stripping it after the file
    is fully written stops Defender from treating the file as an internet
    download and auto-deleting it.
    """
    try:
        ads_path = filepath + ":Zone.Identifier"
        if os.path.exists(ads_path):
            os.remove(ads_path)
    except Exception:
        pass  # Non-fatal: if we can't strip it, the file still works


def _mp3_has_embedded_artwork(mp3_path: str) -> bool:
    from download_artwork import _mp3_has_embedded_artwork as _artwork_impl
    return _artwork_impl(mp3_path)


def _find_thumbnail_for_mp3(mp3_path: str) -> Optional[str]:
    from download_artwork import _find_thumbnail_for_mp3 as _artwork_impl
    return _artwork_impl(mp3_path)


def _normalize_image_bytes(raw: bytes):
    from download_artwork import _normalize_image_bytes as _artwork_impl
    return _artwork_impl(raw)


def _normalize_image_file(image_path: str):
    from download_artwork import _normalize_image_file as _artwork_impl
    return _artwork_impl(image_path)


def _embed_mp3_thumbnail(mp3_path: str, image_path: str) -> bool:
    from download_artwork import _embed_mp3_thumbnail as _artwork_impl
    return _artwork_impl(mp3_path, image_path)


def _embed_artwork_bytes(mp3_path: str, image_bytes: bytes) -> bool:
    from download_artwork import _embed_artwork_bytes as _artwork_impl
    return _artwork_impl(mp3_path, image_bytes)


def _fetch_thumbnail_bytes(thumbnail_url: str) -> Optional[bytes]:
    from download_artwork import _fetch_thumbnail_bytes as _artwork_impl
    return _artwork_impl(thumbnail_url)


def _get_source_thumbnail_url(source_ref: Optional[str]) -> Optional[str]:
    from download_artwork import _get_source_thumbnail_url as _artwork_impl
    return _artwork_impl(source_ref)


def _embed_thumbnail_if_missing(
    mp3_path: str,
    status_callback: Callable[[str, str], Any],
    detail_callback: Optional[Callable[[str, str], Any]] = None,
) -> bool:
    from download_artwork import _embed_thumbnail_if_missing as _artwork_impl
    return _artwork_impl(mp3_path, status_callback, detail_callback)


def _build_spotify_search_query(raw_input: str) -> Optional[str]:
    from download_search import _build_spotify_search_query as _search_impl
    return _search_impl(raw_input)


def _strip_soundcloud_noise(text):
    from download_search import _strip_soundcloud_noise as _search_impl
    return _search_impl(text)


def _soundcloud_fallback_text(raw_input: str) -> str:
    from download_search import _soundcloud_fallback_text as _search_impl
    return _search_impl(raw_input)


def _build_soundcloud_search_query(raw_input: str) -> Optional[str]:
    from download_search import _build_soundcloud_search_query as _search_impl
    return _search_impl(raw_input)


def _embed_artwork_lossless(filepath, ext, status_callback, detail_callback,
                              source_ref=None, thumbnail_url=None):
    from download_artwork import _embed_artwork_lossless as _artwork_impl
    return _artwork_impl(filepath, ext, status_callback, detail_callback, source_ref, thumbnail_url)


def _save_sidecar_artwork(filepath, status_callback, detail_callback,
                           source_ref=None, thumbnail_url=None):
    from download_artwork import _save_sidecar_artwork as _artwork_impl
    return _artwork_impl(filepath, status_callback, detail_callback, source_ref, thumbnail_url)


def _report_mp3_artwork_status(
    download_folder: str,
    status_callback: Callable[[str, str], Any],
    detail_callback: Optional[Callable[[str, str], Any]] = None,
    source_ref: Optional[str] = None,
    thumbnail_url: Optional[str] = None,
    before_files: Optional[set] = None,
    audio_path: Optional[str] = None,
) -> None:
    from download_artwork import _report_mp3_artwork_status as _artwork_impl
    return _artwork_impl(download_folder, status_callback, detail_callback, source_ref,
                         thumbnail_url, before_files, audio_path)


def _score_yt_result(query_tokens: list, entry: dict, index: int) -> float:
    from download_search import _score_yt_result as _search_impl
    return _search_impl(query_tokens, entry, index)


def _tokenize(text) -> set:
    from download_search import _tokenize as _search_impl
    return _search_impl(text)


def _overlap(a: set, b: set) -> float:
    from download_search import _overlap as _search_impl
    return _search_impl(a, b)


def _http_get_json(url: str, timeout: float = 8.0):
    from download_search import _http_get_json as _search_impl
    return _search_impl(url, timeout)


def _http_get_bytes(url: str, timeout: float = 8.0) -> Optional[bytes]:
    from download_search import _http_get_bytes as _search_impl
    return _search_impl(url, timeout)


def _canonical_metadata(artist: str, title: str) -> Optional[dict]:
    from download_search import _canonical_metadata as _search_impl
    return _search_impl(artist, title)


# Module-level store for the last downloaded track's metadata (artist, title, album).
# Set by the download paths after canonical lookup so _finalize_download can write
# proper ID3 tags into the resulting MP3/FLAC.
_last_dl_metadata: dict = {}


def set_last_dl_metadata(artist: str = "", title: str = "", album: str = "",
                         genre: str = "", year: str = "", artwork_path: str = "",
                         artwork_url: str = ""):
    """Record the canonical artist/title/album of the track currently being downloaded.
    
    If artwork_url is provided, the image is downloaded to a local file next to the
    download folder so it can be embedded into the file's tags.
    """
    global _last_dl_metadata
    # If artwork_url is provided but no local path, download it
    if artwork_url and not artwork_path:
        artwork_path = _download_artwork_to_cache(artwork_url)
    _last_dl_metadata = {
        "artist": artist, "title": title, "album": album,
        "genre": genre, "year": year, "artwork_path": artwork_path or "",
    }


def get_last_dl_metadata() -> dict:
    """Return the metadata for the most recent download (or an empty dict)."""
    return dict(_last_dl_metadata)


def clear_last_dl_metadata():
    """Clear the stored metadata (called after tags are written or on cancel)."""
    global _last_dl_metadata
    _last_dl_metadata = {}


def _download_artwork_to_cache(artwork_url: str) -> str:
    from download_artwork import _download_artwork_to_cache as _artwork_impl
    return _artwork_impl(artwork_url)


def write_id3_tags(filepath: str, artist: str = "", title: str = "", album: str = "",
                    genre: str = "", year: str = "", artwork_path: str = "") -> bool:
    from download_artwork import write_id3_tags as _artwork_impl
    return _artwork_impl(filepath, artist, title, album, genre, year, artwork_path)


def _simplify_search(query_text: str) -> str:
    from download_search import _simplify_search as _search_impl
    return _search_impl(query_text)


def _pick_best_entry(entries: list, query_tokens: list) -> Optional[dict]:
    from download_search import _pick_best_entry as _search_impl
    return _search_impl(entries, query_tokens)


def _prepare_search(query_text: str):
    from download_search import _prepare_search as _search_impl
    return _search_impl(query_text)


def _search_and_download_best(query_text: str, ydl_opts: dict,
                              status_callback=None) -> Optional[dict]:
    from download_search import _search_and_download_best as _search_impl
    return _search_impl(query_text, ydl_opts, status_callback)


def search_tracks(query: str, limit: int = 3,
                  provider: str = "youtube") -> list[dict[str, Any]]:
    from download_search import search_tracks as _search_impl
    return _search_impl(query, limit, provider)


def download_track(
    raw_input: str,
    status_callback: Callable[[str, str], Any],
    success_callback: Callable[[str], Any],
    error_callback: Callable[[str], Any],
    progress_callback: Optional[Callable[[float], Any]] = None,
    detail_callback: Optional[Callable[[str, str], Any]] = None,
    soundcloud_direct_first: bool = True,
) -> None:
    """Download one audio item from a direct URL, provider link or title."""
    from download_audio import AudioDownload
    job = AudioDownload(raw_input, status_callback, success_callback, error_callback,
                        progress_callback, detail_callback)
    job.run(soundcloud_direct_first)


def download_video_mp4(
    url: str,
    status_callback: Callable[[str, str], Any],
    success_callback: Callable[[str], Any],
    error_callback: Callable[[str], Any],
    progress_callback: Optional[Callable[[float], Any]] = None,
) -> None:
    """Download one video, keeping retries and fallback results in the same folder."""
    from download_video import VideoDownload
    job = VideoDownload(url, status_callback, success_callback, error_callback, progress_callback)
    job.run()


def process_studio_dsp(input_path, speed_factor, reverb_wet):
    """Manipulates audio with high-performance buffer settings for instant rendering."""
    if not input_path or not os.path.exists(input_path):
        return None, None

    # Ensure pedalboard and related IO are available
    _AudioFile, _Pedalboard, _Reverb = _dsp_backends()
    if _AudioFile is None or _Pedalboard is None or _Reverb is None:
        raise RuntimeError(
            "Missing dependency: 'pedalboard' and/or its components are required for DSP processing.\n"
            "Install it in your active environment with:\n"
            "    python -m pip install pedalboard"
        )

    with _AudioFile(input_path) as f:
        audio_data = f.read(f.frames)
        sr = cast(int, f.samplerate)

    new_sample_rate = int(sr * speed_factor)

    board = _Pedalboard([
        _Reverb(room_size=0.5, wet_level=reverb_wet, dry_level=0.85)
    ])

    processed_data = board(audio_data, sr)
    return processed_data, new_sample_rate
