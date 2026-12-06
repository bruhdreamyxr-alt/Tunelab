import os
import shutil
import sys
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable, Optional, cast

import threading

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

import io
import tempfile
import glob
import html
import json
import urllib.parse
import subprocess
import importlib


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


_TIKTOK_URL_RE = re.compile(
    r'https?://(?:www\.|m\.|vm\.|vt\.)?tiktok\.com/'
    r'|https?://(?:www\.)?t\.tiktok\.com/'
)

# Instagram posts, reels, and stories
_INSTAGRAM_URL_RE = re.compile(
    r'https?://(?:www\.)?instagram\.com/'
    r'(?:p/|reel/|reels/|stories/|tv/)'
)

_BROWSER_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
               '(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')


# Matches SoundCloud set/playlist URLs (e.g. /sets/...). These should not be
# bulk-downloaded directly; we resolve to a single track via YouTube instead.
_SOUNDCLOUD_SET_RE = re.compile(r'/sets/', re.IGNORECASE)

def _normalize_spotify_url(raw_input: str) -> str:
    """Resolve Spotify share-link variants into an open.spotify.com URL.

    Handles `spotify:track:...` URIs and `spotify.link` short links (which the
    mobile/desktop Share button produces) by following the redirect, so the rest
    of the pipeline can treat them like normal Spotify links.
    """
    raw = (raw_input or '').strip()
    if not raw:
        return raw_input
    uri_match = re.match(r'^spotify:(track|album|playlist|artist|episode|show):([A-Za-z0-9]+)$', raw)
    if uri_match:
        return f"https://open.spotify.com/{uri_match.group(1)}/{uri_match.group(2)}"
    if re.search(r'https?://(?:www\.)?spotify\.link/[\w]+', raw.lower()):
        try:
            req = _url_request(raw, headers={"User-Agent": _BROWSER_UA})
            with _urlopen(req, timeout=15) as resp:
                raw = resp.geturl()
        except Exception:
            pass
    # Normalize embed URLs (/embed/track/...) to their canonical page.
    raw = re.sub(r'https?://(?:www\.)?(?:open\.)?spotify\.com/embed/', 'https://open.spotify.com/', raw, flags=re.IGNORECASE)
    return raw


def _spotify_entity(raw_input: str) -> Optional[str]:
    """Return which Spotify entity a link points to (track/album/playlist/artist)."""
    u = (raw_input or '').lower()
    for kind in ('track', 'album', 'playlist', 'artist', 'episode', 'show'):
        if re.search(r'/(?:embed/)?' + kind + r'[/?]', u):
            return kind
    return None


def _spotify_embed_metadata(raw_input: str):
    """Extract (title, artist) from Spotify's public embed-page JSON.

    Works for tracks (uses the track title + first artist) and for albums /
    playlists (uses the FIRST track in the track list, so we search for an
    actual song rather than the whole collection). Returns None if the embed
    page can't be fetched/parsed. This avoids both the DRM wall (we never try
    to download the stream) and any login requirement.
    """
    m = re.search(
        r'(?:www\.)?(?:open\.)?spotify\.com/(?:[\w-]+/)?(?:embed/)?'
        r'(track|album|playlist|artist|episode|show)/([A-Za-z0-9]+)',
        raw_input or '',
        re.IGNORECASE,
    )
    if not m:
        return None
    kind, spotify_id = m.group(1), m.group(2)
    try:
        req = _url_request(
            f"https://open.spotify.com/embed/{kind}/{spotify_id}",
            headers={"User-Agent": _BROWSER_UA},
        )
        with _urlopen(req, timeout=15) as resp:
            txt = resp.read(2000000).decode('utf-8', errors='replace')
        m2 = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', txt, re.DOTALL)
        if not m2:
            return None
        j = json.loads(m2.group(1))
        ent = j.get('props', {}).get('pageProps', {}).get('state', {}).get('data', {}).get('entity', {})
        if not isinstance(ent, dict):
            return None
        if ent.get('type') == 'track':
            title = ent.get('title') or ent.get('name') or ''
            artists = ent.get('artists') or []
            artist = artists[0].get('name', '') if artists and isinstance(artists[0], dict) else ''
            if title and artist:
                return title, artist
        # Albums / playlists: first track item has title + subtitle (artist).
        track_list = ent.get('trackList')
        if isinstance(track_list, list) and track_list and isinstance(track_list[0], dict):
            title = track_list[0].get('title') or ''
            artist = track_list[0].get('subtitle') or ''
            if title and artist:
                return title, artist
    except Exception:
        pass
    return None


def _apply_platform_headers(ydl_opts: dict, url: str) -> dict:
    """Patch downloader options for sites that block generic clients.

    TikTok's WAF rejects yt-dlp's default browser fingerprint (and rejects
    downloads unless `Referer` points at tiktok.com), so when the URL is a
    TikTok link we:
      1. swap the aria2 referer to tiktok.com, and
      2. pin an impersonation target (`chrome/120`) that TikTok accepts,
         which requires the optional `curl_cffi` dependency to be installed.

      1. A proper Referer header, and
      2. An impersonated browser fingerprint (yt-dlp's anime extractor uses
         this internally for HLS stream resolution).
        """
    if _TIKTOK_URL_RE.search(url or ''):
        try:
            args = ydl_opts.get('external_downloader_args')
            if isinstance(args, list):
                ydl_opts['external_downloader_args'] = [
                    a.replace('--referer=https://www.youtube.com/', '--referer=https://www.tiktok.com/')
                    for a in args
                ]
        except Exception:
            pass
        if _mod_yt_dlp() is not None:
            try:
                from yt_dlp.networking.impersonate import ImpersonateTarget
                ydl_opts['impersonate'] = ImpersonateTarget('chrome', '120', 'macos', '14')
            except Exception:
                pass

    if _INSTAGRAM_URL_RE.search(url or ''):
        # Instagram requires proper browser headers and referer
        ydl_opts.setdefault('http_headers', {})
        ydl_opts['http_headers']['User-Agent'] = _BROWSER_UA
        ydl_opts['http_headers']['Referer'] = 'https://www.instagram.com/'
        ydl_opts['http_headers']['Origin'] = 'https://www.instagram.com'

    return ydl_opts


def get_ytdlp_version() -> Optional[str]:
    """Best-effort yt-dlp version: Python module first, then bundled exe."""
    try:
        from importlib.metadata import version as _md_version
        return _md_version('yt-dlp')
    except Exception:
        pass
    exe = _get_ytdlp_exe()
    if not exe:
        return None
    try:
        completed = subprocess.run(
            [exe, '--version'],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', errors='replace',
            **_no_window_kwargs(), timeout=20,
        )
        out = (completed.stdout or '').strip().splitlines()
        if completed.returncode == 0 and out:
            return out[-1].strip()
    except Exception as e:
        logger.debug("yt-dlp --version probe failed: %s", e)
    return None


def update_ytdlp(status_callback: Optional[Callable[[str, str], Any]] = None) -> str:
    """Update whichever yt-dlp engine is active (module -> pip; else bundled exe -U).

    In packaged (frozen) builds ``sys.executable`` is the PyInstaller bootloader,
    NOT python.exe, so the pip route can never work there -- the bundled
    yt-dlp.exe (-U) is used instead.
    """
    def _say(text: str, color: str) -> None:
        if status_callback:
            try:
                status_callback(text, color)
            except Exception:
                pass

    _say("Checking for yt-dlp updates...", "#3498db")
    before = get_ytdlp_version()

    if not getattr(sys, "frozen", False) and _mod_yt_dlp() is not None:
        # Development/source environment: upgrade the installed Python module.
        _say("Updating yt-dlp...", "#3498db")
        cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet", "yt-dlp"]
        try:
            completed = subprocess.run(
                cmd,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                timeout=600,
            )
        except FileNotFoundError:
            return f"Could not run pip via {sys.executable}: executable not found."
        except OSError as e:
            return f"Could not run pip ({sys.executable}):\n{e}"
        except subprocess.TimeoutExpired:
            return "The pip upgrade timed out after 10 minutes. Try again later."

        out = (completed.stdout or "")
        if completed.returncode != 0:
            tail = "\n".join(out.strip().splitlines()[-8:])
            return f"pip upgrade failed (exit code {completed.returncode}):\n{tail}"

        after = get_ytdlp_version()
        changed = (before != after)
        tail = "\n".join(out.strip().splitlines()[-6:])
        if changed:
            headline = f"Updated yt-dlp: {before or '?'} -> {after or '?'}"
            extra = "\n\nRestart the app so it loads the updated module."
        else:
            headline = f"yt-dlp is already up to date ({after or 'unknown version'})."
            extra = ""
        return f"{headline}\n{tail}".strip() + extra

    # Packaged build (or no Python module): update the bundled yt-dlp.exe, which
    # is the only engine that can refresh itself without a real pip.
    exe = _writable_ytdlp_copy()
    if not exe:
        return (
            "Neither the 'yt_dlp' Python module nor a bundled yt-dlp.exe was found.\n"
            "Install it manually with:\n"
            "    python -m pip install -U yt-dlp"
        )

    _say("Updating yt-dlp.exe...", "#3498db")
    try:
        completed = subprocess.run(
            [exe, "-U"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            **_no_window_kwargs(), timeout=300,
        )
    except FileNotFoundError:
        return f"yt-dlp.exe disappeared from the expected path:\n{exe}"
    except OSError as e:
        return f"Could not run the updater ({exe}):\n{e}"
    except subprocess.TimeoutExpired:
        return "The updater timed out after 5 minutes. Try again later."

    out = (completed.stdout or "")
    if completed.returncode != 0:
        tail = "\n".join(out.strip().splitlines()[-8:])
        return f"Updater failed (exit code {completed.returncode}):\n{tail}"

    after = get_ytdlp_version()
    changed = (before != after)
    tail = "\n".join(out.strip().splitlines()[-6:])
    headline = f"Updated yt-dlp: {before or '?'} -> {after or '?'}" if changed \
        else f"yt-dlp is already up to date ({after or 'unknown version'})."
    return f"{headline}\n\n{tail}".strip()


_YTDLP_RELEASES_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"


def _parse_version_tuple(value):
    """'v2026.08.14-beta' -> (2026, 8, 14); None when no dotted digits found."""
    m = re.search(r"\d+(?:\.\d+)+", value or "")
    if not m:
        return None
    try:
        return tuple(int(p) for p in m.group(0).split("."))
    except Exception:
        return None


# Daily update-check throttle. Both startup probes consult this so we hit the
# network at most once per calendar day instead of on every single launch.
_UPDATE_CHECK_CACHE = os.path.join(tempfile.gettempdir(), "tunelab_update_check.json")


def _update_check_done_today(kind: str) -> bool:
    """Return True if an update check of *kind* already ran today."""
    try:
        with open(_UPDATE_CHECK_CACHE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return False
    return isinstance(data, dict) and data.get(kind) == time.strftime("%Y-%m-%d")


def _mark_update_check_done(kind: str) -> None:
    """Record that an update check of *kind* ran today."""
    try:
        data = {}
        try:
            with open(_UPDATE_CHECK_CACHE, "r", encoding="utf-8") as f:
                data = json.load(f) if f.readable() else {}
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        data[kind] = time.strftime("%Y-%m-%d")
        with open(_UPDATE_CHECK_CACHE, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass  # Non-writable cache just means we check again next launch


def check_ytdlp_update_available(timeout: float = 8.0) -> dict:
    """Compare local yt-dlp vs latest GitHub release.

    Returns {'status': 'update'|'current'|'unknown', 'local', 'latest'};
    never raises -- trouble degrades to status 'unknown'.
    """
    local = get_ytdlp_version()
    latest = None
    try:
        req = _url_request(
            _YTDLP_RELEASES_API, headers={"User-Agent": _BROWSER_UA})
        with _urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(200000).decode("utf-8", errors="replace"))
        if isinstance(data, dict):
            latest = str(data.get("tag_name") or data.get("name") or "").strip()
    except Exception as e:
        logger.debug("yt-dlp update check failed: %s", e)
        return {"status": "unknown", "local": local, "latest": None}

    lt = _parse_version_tuple(latest)
    lvt = _parse_version_tuple(local or "")
    if not latest or not lt or not lvt:
        status = "unknown"
    else:
        status = "update" if lt > lvt else "current"
    return {"status": status, "local": local, "latest": latest}



def _get_ytdlp_exe() -> Optional[str]:
    """Return path to a usable yt-dlp executable (if present).

    The writable per-user copy (created by :func:`update_ytdlp` on first run)
    takes precedence: the packaged app ships yt-dlp.exe inside the read-only
    install directory, so a self-updated binary can only ever live elsewhere.
    """
    candidates = []
    names = helper_exe_names("yt-dlp")
    user_copy = os.path.join(_get_user_data_dir(), names[0])
    candidates.append(user_copy)
    for name in names:
        found = find_bundled_exe(name)
        if found:
            candidates.append(found)
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _writable_ytdlp_copy() -> Optional[str]:
    """Return a writable yt-dlp.exe path the updater can safely modify.

    ``yt-dlp.exe -U`` rewrites its own binary, which fails on the Program Files
    install directory. When the resolved executable is not writable we copy it
    into ``%APPDATA%\\AudioDownloader`` once and update that copy; because
    ``_get_ytdlp_exe()`` prefers the user copy, downloads then use the updated
    binary. Returns the resolved (possibly copied) path, or ``None``.
    """
    exe = _get_ytdlp_exe()
    if not exe:
        return None
    dest = os.path.join(_get_user_data_dir(), helper_exe_names("yt-dlp")[0])
    if os.path.abspath(exe) == os.path.abspath(dest):
        return dest
    # os.access(W_OK) only reflects the read-only attribute on Windows and
    # ignores ACLs, so it reports True for Program Files. Detect the install
    # directory explicitly instead.
    install_dir = os.path.abspath(get_base_dir()) if getattr(sys, "frozen", False) else ""
    try:
        in_install_dir = bool(install_dir) and os.path.abspath(exe).lower().startswith(
            install_dir.lower() + os.sep
        )
        if not in_install_dir and os.access(exe, os.W_OK):
            return exe
        if not os.path.isfile(dest) or os.path.getmtime(dest) < os.path.getmtime(exe):
            shutil.copyfile(exe, dest)
            logger.info("Copied yt-dlp.exe to writable location %s", dest)
        return dest
    except Exception as e:
        logger.warning("Could not stage yt-dlp.exe for update: %s", e)
        return exe


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Best-effort terminate a spawned subprocess (and children on Windows)."""
    try:
        if os.name == 'nt':
            subprocess.run(
                ['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **_no_window_kwargs(),
                timeout=5,
            )
        else:
            proc.terminate()
    except Exception:
        logger.debug("Graceful kill failed for pid %s; forcing", getattr(proc, 'pid', '?'))
        try:
            proc.kill()
        except Exception:
            logger.debug("Could not kill child process %s", getattr(proc, 'pid', '?'))


def _run_yt_dlp_exe(args: list[str], status_callback: Optional[Callable[[str, str], Any]] = None) -> None:
    """Run yt-dlp.exe as a fallback when the Python module isn't available."""
    ytdlp_exe = _get_ytdlp_exe()
    if not ytdlp_exe:
        raise RuntimeError("Missing dependency: neither Python 'yt_dlp' nor local 'yt-dlp.exe' is available.")

    if status_callback:
        try:
            status_callback("Running yt-dlp.exe fallback...", "#3498db")
        except Exception:
            pass

    # Popen + poll loop (instead of subprocess.run) so a user cancel can kill
    # the child immediately rather than waiting for the full download.
    process = subprocess.Popen(
        [ytdlp_exe] + args,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **_no_window_kwargs(),  # CREATE_NO_WINDOW
    )
    try:
        output = ""
        while True:
            try:
                chunk, _ = process.communicate(timeout=0.5)
                if chunk:
                    output += chunk
                break
            except subprocess.TimeoutExpired:
                if is_download_cancel_requested():
                    _kill_process_tree(process)
                    raise DownloadCancelled("Download cancelled by user.")
    finally:
        if process.poll() is None:
            try:
                process.kill()
            except Exception:
                logger.debug("Failed to clean up yt-dlp.exe process")
    if process.returncode != 0:
        raise RuntimeError("yt-dlp.exe failed:\n" + (output or ""))


def can_resolve_preview() -> bool:
    """True if a preview stream URL can be resolved.

    Returns True when either the Python ``yt_dlp`` module is importable or a
    bundled ``yt-dlp.exe`` (in the base dir or on PATH) is available.
    """
    if _mod_yt_dlp() is not None:
        return True
    return _get_ytdlp_exe() is not None


def resolve_preview_stream(url: str, audio_only: bool = False) -> str:
    """Return a direct, playable stream URL for previewing ``url``.

    Tries the Python ``yt_dlp`` module first (``extract_info``), then falls back
    to the bundled ``yt-dlp.exe`` (``-g``) when the module is missing. Raises a
    ``RuntimeError`` with an actionable message if neither is available.
    """
    _ytdlp_mod = _mod_yt_dlp()
    if _ytdlp_mod is not None:
        fmt = 'bestaudio/best' if audio_only else 'best'
        ydl_opts: dict[str, Any] = {
            'format': fmt,
            'quiet': True,
            'no_warnings': True,
            'noplaylist': True,
            'socket_timeout': 20,
            'force_ipv4': True,
        }
        ydl_opts = _apply_platform_headers(ydl_opts, url)
        with cast(Any, _ytdlp_mod).YoutubeDL(cast(Any, ydl_opts)) as ydl:
            info = ydl.extract_info(url, download=False)
        stream_url: Optional[str] = None
        if isinstance(info, dict):
            if info.get('url'):
                stream_url = info['url']
            elif info.get('formats'):
                if audio_only:
                    chosen = max(
                        info['formats'],
                        key=lambda f: f.get('abr') or f.get('tbr') or 0,
                    )
                else:
                    chosen = max(
                        info['formats'],
                        key=lambda f: (f.get('height') or 0) + (f.get('tbr') or 0),
                    )
                stream_url = chosen.get('url')
        if not stream_url:
            raise RuntimeError('Could not determine a playable stream URL.')
        return stream_url

    # Module missing: fall back to the bundled yt-dlp.exe (-g resolves URLs).
    ytdlp_exe = _get_ytdlp_exe()
    if not ytdlp_exe:
        raise RuntimeError(
            "Missing dependency: the 'yt_dlp' Python module is not available and no "
            "local 'yt-dlp.exe' was found. Install yt-dlp "
            "(python -m pip install yt-dlp) or run a download first to generate the "
            "bundled yt-dlp.exe, then retry the preview."
        )
    args = ['-g', '--no-playlist', '-f', 'bestaudio/best' if audio_only else 'best', url]
    try:
        completed = subprocess.run(
            [ytdlp_exe] + args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
        )
    except FileNotFoundError:
        raise RuntimeError(
            f"yt-dlp.exe was not found at the expected path: {ytdlp_exe}"
        )
    except OSError as e:
        raise RuntimeError(
            f"Could not run yt-dlp.exe ({ytdlp_exe}): {e}"
        )
    if completed.returncode != 0:
        raise RuntimeError(
            "yt-dlp.exe stream resolution failed:\n" + (completed.stdout or "")
        )
    lines = (completed.stdout or '').strip().splitlines()
    if not lines or not lines[0]:
        raise RuntimeError('yt-dlp.exe returned no stream URL.')
    return lines[0].strip()


def _build_youtube_dl(options: dict[str, Any]) -> Any:
    _ytdlp_mod = _mod_yt_dlp()
    if _ytdlp_mod is None:
        raise RuntimeError(
            "Missing dependency: 'yt-dlp' Python module is required for this codepath. "
            "If you have yt-dlp.exe, downloader() functions should fall back to it."
        )
    return _ytdlp_mod.YoutubeDL(cast(Any, options))


def build_fast_yt_dlp_options(base_dir, output_template, audio_only: bool = False, perf_cfg: Optional[dict] = None, format_override: Optional[str] = None, player_client: Optional[list] = None) -> dict[str, Any]:
    # Merge perf config first so the video resolution cap (and everything else)
    # respects both the saved prefs and any caller-provided overrides.
    cfg = performance_config.copy()
    if isinstance(perf_cfg, dict):
        cfg.update(perf_cfg)
    # yt-dlp options are a loose dict; type-checkers often treat values as Unknown.
    # For video, cap the resolution if the user picked one — saves time, disk
    # and bandwidth when 4K isn't needed (the cap is applied at download time;
    # nothing is resized afterwards).
    if audio_only:
        base_format = 'bestaudio/best'
    else:
        base_format = video_format_string(str(cfg.get('max_video_resolution', 'Best (up to 4K)')))
    # File names come from media_output_template (a unique post id, so two
    # downloads of the same title cannot collide). There is no user-supplied
    # override: an output template typed into the settings was read as a way to
    # change a track's artist/title, which it never was - it only renames the
    # file on disk. Tags are edited in one place, from the Downloader page.
    ydl_opts: dict[str, Any] = {
        'format': base_format,
        'outtmpl': output_template,
        'ffmpeg_location': get_ffmpeg_location(),
        'quiet': True,
        'no_warnings': True,
        'noplaylist': True,
        'retries': 5,
        'fragment_retries': 10,
        # Back off BETWEEN RETRIES ONLY. Do NOT use sleep_interval/sleep_requests
        # for this: those are unconditional -- sleep_interval sleeps before
        # *every* download (even a first-try success) and sleep_requests sleeps
        # between every extraction request, so they tax the happy path to
        # protect a failure that usually never happens.
        # retry_sleep only fires when a request actually fails, which is the
        # 429 case that motivated it: re-firing a rate-limited request
        # immediately just deepens the limit.
        #   exp=1:20 -> 1,2,4,8,16,20,20... seconds, capped at 20
        'retry_sleep': {'http': 'exp=1:20', 'fragment': 'exp=1:20', 'extractor': 'exp=1:20'},
        'continue': True,  # resume interrupted .part downloads (aria2 also gets -c below)
        # An explicit download action must always produce the file. yt-dlp's
        # default never replaces an existing *finished* media file: it prints
        # "has already been downloaded" and returns SUCCESS without fetching
        # anything, so the UI reported "Finished" for a download that never
        # happened (typical trigger: a second captionless Instagram post from
        # the same account titles identically to the first one - also fixed
        # per-post by media_output_template). The flag only gates that
        # already-complete check: interrupted .part downloads still resume,
        # and the previous file survives until the new one is finalised
        # (downloads complete via .part then atomic replace), so a failed
        # attempt cannot destroy the old copy.
        'overwrites': True,
        'skip_unavailable_fragments': False,  # False = retry failed fragments instead of silently dropping them (dropping causes pixelated/blocky frames)
        'socket_timeout': 20,
        'concurrent_fragment_downloads': 8,
        'http_chunk_size': 1 << 20,
        'hls_prefer_native': True,
        'prefer_ffmpeg': True,
        'extractor_retries': 5,
        'geo_bypass': True,
        'geo_bypass_country': 'US',
        'force_ipv4': True,
        'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-us,en;q=0.5',
            'Accept-Encoding': 'gzip, deflate',
            'Connection': 'keep-alive',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': 'none',
            'Sec-Fetch-Dest': 'document',
        },
        # NOTE: Do NOT pin youtube:player_client. Hardcoding legacy clients
        # ('android','ios','tv','web_embedded') caps YouTube formats far below
        # maximum (observed ~360p); letting yt-dlp use its defaults exposes
        # VP9/AV1 up to 4K+. Callers may still pass an explicit override
        # (e.g. the 403-retry paths) and that is honoured below.
    }


    # Apply tuned concurrency settings
    try:
        ydl_opts['concurrent_fragment_downloads'] = _clamp_fragment_downloads(
            cfg.get('concurrent_fragment_downloads',
                    ydl_opts['concurrent_fragment_downloads']))
        ydl_opts['http_chunk_size'] = int(cfg.get('http_chunk_size', ydl_opts['http_chunk_size']))
    except Exception:
        pass

    # External downloader (aria2) optional override
    if cfg.get('use_aria2'):
        aria2c = get_fast_downloader_path()
        if aria2c:
            conn = _clamp_aria2_connections(cfg.get('aria2_connections', 16))
            args = ['-c', '-x', str(conn), '-s', str(conn), '-k', '1M', '--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36', '--referer=https://www.youtube.com/']
            ydl_opts.update({
                'external_downloader': 'aria2c',
                'external_downloader_args': args,
            })

    if format_override is not None:
        ydl_opts['format'] = format_override
    if player_client:
        # Explicit caller-provided client list (retry paths); empty/None = defaults.
        ydl_opts['extractor_args'] = {'youtube': {'player_client': list(player_client)}}
    if not audio_only:
        ydl_opts['merge_output_format'] = 'mp4'
        ydl_opts['remux_video'] = 'mp4'
        ydl_opts['writethumbnail'] = False
        ydl_opts['embedthumbnail'] = False
        ydl_opts['writeinfojson'] = False
        ydl_opts['writesubtitles'] = False
        # Pick codecs everything plays and imports directly — AV1 (av01),
        # 10-bit HEVC/H.264 and Opus audio are common yt-dlp picks that VLC
        # plays but After Effects rejects — and with no conversion step
        # afterwards, codec must outrank resolution (see
        # VIDEO_FORMAT_SORT_FIELDS): the file is final the moment it lands.
        ydl_opts['format_sort'] = list(VIDEO_FORMAT_SORT_FIELDS)

    if audio_only:
        fmt = AUDIO_FORMATS.get(_CURRENT_AUDIO_FORMAT, AUDIO_FORMATS['mp3_vbr'])
        pp: dict[str, Any] = {
            'key': 'FFmpegExtractAudio',
            'preferredcodec': fmt['codec'],
        }
        if fmt['quality'] is not None:
            pp['preferredquality'] = fmt['quality']
        ydl_opts['postprocessors'] = [pp]
        ydl_opts['addmetadata'] = True
        ydl_opts['writethumbnail'] = True
        # Cover-art embedding is unreliable/impossible on raw WAV.
        ydl_opts['embedthumbnail'] = fmt['codec'] != 'wav'

    return ydl_opts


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


def _snapshot_download_files(folder: str) -> set:
    """Return the set of file *names* currently present in `folder`."""
    names: set = set()
    try:
        for p in Path(folder).iterdir():
            if p.is_file():
                names.add(p.name)
    except Exception:
        pass
    return names


def _remove_new_media_files(folder: str, before: set) -> None:
    """Best-effort delete files created since snapshot `before` that look like
    media or partial download artifacts left behind by a failed attempt."""
    try:
        for p in Path(folder).iterdir():
            if not p.is_file():
                continue
            if p.name in before:
                continue  # pre-existing; never touch it
            lower = p.name.lower()
            if (lower.endswith(('.part', '.ytdl', '.youtube-dl', '.tmp', '.temp'))
                    or lower.endswith(('.mp3', '.mp4', '.m4a', '.webm', '.opus',
                                       '.wav', '.flac', '.ogg', '.aac', '.3gp'))):
                try:
                    os.remove(str(p))
                except Exception:
                    pass
    except Exception:
        pass


def _remove_new_thumbnail_files(folder: str, before: set) -> None:
    """Remove image sidecars created by a video download attempt."""
    try:
        for p in Path(folder).iterdir():
            if p.is_file() and p.name not in before and p.suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp'):
                try:
                    os.remove(str(p))
                except Exception:
                    pass
    except Exception:
        pass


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


def _strip_zone_identifiers_from_folder(folder: str) -> None:
    """Strip the Mark of the Web from every media file in *folder*."""
    if not folder or not os.path.isdir(folder):
        return
    media_exts = ('.mp3', '.mp4', '.m4a', '.flac', '.wav', '.opus', '.ogg',
                  '.aac', '.webm', '.mkv', '.jpg', '.jpeg', '.png', '.webp')
    try:
        for p in Path(folder).iterdir():
            if p.is_file() and p.suffix.lower() in media_exts:
                _strip_zone_identifier(str(p))
    except Exception:
        pass


def _find_latest_mp3(download_folder: str, before_files: Optional[set] = None) -> Optional[str]:
    """Find the audio file just written by a download (any supported codec).

    Prefers files that appeared *after* the `before_files` snapshot (a set of
    file names captured at the start of the download). This avoids embedding
    artwork into an unrelated file that happens to be the newest in the folder
    (e.g. another app wrote to Downloads concurrently). Falls back to the
    newest matching file overall if no snapshot was given. Files produced by
    the *currently selected* audio preset are preferred over other extensions.
    """
    wanted_ext = get_audio_extension()
    media_exts = {wanted_ext, '.mp3', '.flac', '.wav', '.opus', '.m4a', '.aac', '.ogg'}
    try:
        files = [
            (os.path.getmtime(str(p)), str(p))
            for p in Path(download_folder).glob('*')
            if p.is_file() and p.suffix.lower() in media_exts
        ]
    except Exception:
        return None
    if not files:
        return None

    if before_files:
        new_files = [entry for entry in files if os.path.basename(entry[1]) not in before_files]
        pool = new_files or files
    else:
        pool = files
    # Prefer the selected preset's extension within whichever pool we have.
    preferred = [e for e in pool if str(e[1]).lower().endswith(wanted_ext)]
    return max(preferred or pool)[1]


def pick_produced_media_file(folder: str, before_files: Optional[set] = None) -> Optional[str]:
    """Return the media file a just-finished download produced, or ``None``.

    Single source of truth for "which file did this download write?", shared by
    the download queue, the direct-download path and the history writer so they
    can never disagree. Two failure modes are guarded against:

    * Thumbnails, subtitles and yt-dlp sidecar files are excluded, so a
      ``track.webp`` sitting next to ``track.mp3`` can never be treated as the
      audio. The queue previously took ``sorted(new_files)[0]``, which is
      alphabetical -- the thumbnail (or ``.info.json``) sorted ahead of the
      media file, so ``filepath`` pointed at an image and the ID3 tags were
      never written to the audio at all.
    * When *before_files* (the set of names present before the download
      started) is supplied, only names that did not exist before are
      considered, so a file another program wrote into the same folder
      concurrently is not mistaken for this download's output.

    Among the remaining candidates the newest by modification time wins,
    preferring the extension produced by the selected audio preset.
    """
    wanted_ext = get_audio_extension()
    media_exts = {wanted_ext, '.mp3', '.mp4', '.m4a', '.flac', '.wav', '.opus',
                  '.ogg', '.aac', '.webm', '.mkv'}
    try:
        candidates = [
            (os.path.getmtime(str(p)), str(p))
            for p in Path(folder).glob('*')
            if p.is_file()
            and p.suffix.lower() in media_exts
            and (before_files is None or p.name not in before_files)
        ]
    except Exception:
        return None
    if not candidates:
        return None
    preferred = [e for e in candidates if str(e[1]).lower().endswith(wanted_ext)]
    return max(preferred or candidates)[1]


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
) -> None:
    from download_artwork import _report_mp3_artwork_status as _artwork_impl
    return _artwork_impl(download_folder, status_callback, detail_callback, source_ref, thumbnail_url, before_files)



def _fallback_download_with_ytdlp_exe(
    input_query: str,
    output_template: str,
    audio_only: bool,
    status_callback: Callable[[str, str], Any],
    perf_cfg: Optional[dict] = None,
    format_override: Optional[str] = None,
    referer: str = 'https://www.youtube.com/',
) -> None:
    """Fallback download when yt_dlp module isn't available."""
    cfg = performance_config.copy()
    if isinstance(perf_cfg, dict):
        cfg.update(perf_cfg)

    # --force-overwrites mirrors overwrites=True from build_fast_yt_dlp_options:
    # the packaged EXE must never "succeed" by pointing at a same-named file
    # it did not download.
    cmd = [
        '--no-playlist',
        '--continue',
        '--force-overwrites',
        '--retries', '5',
        '--fragment-retries', '10',
        # Retry-only backoff; see build_fast_yt_dlp_options for why
        # --sleep-interval/--sleep-requests are the wrong (and much slower) tool.
        '--retry-sleep', 'http:exp=1:20',
        '--retry-sleep', 'fragment:exp=1:20',
        '--retry-sleep', 'extractor:exp=1:20',
        '--socket-timeout', '20',
        '--hls-prefer-native',
        '--extractor-retries', '5',
        '--no-warnings',
        '--quiet',
        '--ignore-errors',
        '--geo-bypass',
        '--geo-bypass-country', 'US',
        '--force-ipv4',
        '--user-agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
        # NOTE: no --extractor-args player_client override here either; see
        # build_fast_yt_dlp_options - pinned legacy clients cap YouTube quality.
        '--referer', referer,
        '-o', output_template,
    ]

    if cfg.get('use_aria2'):
        aria2c = get_fast_downloader_path()
        if aria2c:
            conn = _clamp_aria2_connections(cfg.get('aria2_connections', 16))
            # NOTE: never embed a space-containing value in this string. yt-dlp
            # splits --external-downloader-args on whitespace before invoking
            # aria2c, so a user-agent like
            #     Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/...
            # was chopped into separate tokens and aria2c treated "(Windows" as
            # a URI, aborting every download with:
            #   [download_helper.cc:451] errorCode=1
            #   Unrecognized URI or unsupported protocol: (Windows
            #   ERROR: aria2c exited with code 1
            # The Python API path passes these as a *list* so each element stays
            # one argv entry and it was unaffected -- which is why this only ever
            # broke the yt-dlp.exe fallback used by the packaged EXE.
            # yt-dlp already forwards its own --user-agent/--referer to aria2c as
            # --header arguments (see Aria2cFD._make_cmd), so repeating them here
            # is unnecessary as well as harmful.
            cmd += ['--external-downloader', 'aria2c',
                    '--external-downloader-args', f'-c -x {conn} -s {conn} -k 1M']

    # Format selection
    if format_override is not None:
        cmd += ['-f', format_override]
        if not audio_only:
            cmd += ['--merge-output-format', 'mp4', '--remux-video', 'mp4']
            # Same compatibility-first sort as the Python path (parity:
            # without it the fallback silently picked VP9/AV1 regardless of
            # codec preference).
            cmd += ['--format-sort', ','.join(VIDEO_FORMAT_SORT_FIELDS)]
    elif audio_only:
        fmt = AUDIO_FORMATS.get(_CURRENT_AUDIO_FORMAT, AUDIO_FORMATS['mp3_vbr'])
        cmd += ['-f', 'bestaudio/best']
        cmd += ['-x', '--audio-format', fmt['codec']]
        if fmt['quality']:
            cmd += ['--audio-quality', fmt['quality']]
        # Raw WAV has no place for embedded covers/metadata via ID3 hooks.
        if _mod_mutagen() is not None and fmt['codec'] != 'wav':
            cmd += ['--embed-thumbnail', '--add-metadata']
    else:
        cmd += ['-f', 'bestvideo*+bestaudio/best']
        cmd += ['--merge-output-format', 'mp4', '--remux-video', 'mp4']
        cmd += ['--format-sort', ','.join(VIDEO_FORMAT_SORT_FIELDS)]

    # Concurrency knobs: best-effort, older yt-dlp.exe may not support them
    concurrency_flags = []
    try:
        concurrency_flags += ['--concurrent-fragment-downloads',
                               str(_clamp_fragment_downloads(
                                   cfg.get('concurrent_fragment_downloads', 8)))]
    except Exception:
        pass
    try:
        concurrency_flags += ['--http-chunk-size', str(int(cfg.get('http_chunk_size', 1 << 20)))]
    except Exception:
        pass

    full_cmd = cmd + concurrency_flags + [input_query]

    status_callback("yt-dlp.exe downloading...", "#3498db")
    try:
        _run_yt_dlp_exe(full_cmd, status_callback=status_callback)
    except RuntimeError as e:
        err_msg = str(e)
        # Retry without the concurrency flags only when yt-dlp.exe genuinely does
        # not understand them (older build). The check must stay narrow: aria2c's
        # "Unrecognized URI or unsupported protocol" error also contains the word
        # "unrecognized", which used to trigger a pointless retry (with the same
        # broken aria2 arguments) instead of letting the aria2 fallback run.
        _lower = err_msg.lower()
        _unknown_option = ("no such option" in _lower
                           or "unrecognized arguments" in _lower)
        if concurrency_flags and _unknown_option and not _is_aria2_failure(err_msg):
            status_callback("Retrying without advanced concurrency flags (older yt-dlp.exe)...", "#f39c12")
            _run_yt_dlp_exe(cmd + [input_query], status_callback=status_callback)
        else:
            raise


# ==========================================
#   TAB 1 BACKEND: Downloader Pipeline
# ==========================================

def _score_yt_result(query_tokens: list, entry: dict, index: int) -> float:
    from download_search import _score_yt_result as _search_impl
    return _search_impl(query_tokens, entry, index)



# Words that add noise to a music search. Doubling as "official audio" for
# accuracy, but when nothing matches well they should not keep dragging the
# query down -- the simplified retry drops them entirely.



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



# Words that mean "this is a different mix / different take". A catalogue
# lookup that introduces one of these when the search did not ask for it is not
# canonicalising a spelling, it is substituting a different recording.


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
    base_dir = get_base_dir()
    download_folder = get_download_folder()
    output_template = media_output_template(download_folder, raw_input)

    # Snapshot the folder so artwork targeting prefers files created by THIS
    # download rather than an unrelated newest MP3 (e.g. from another app).
    track_before_files = _snapshot_download_files(download_folder)

    # Resolve Spotify share-link variants (spotify.link shorts, spotify: URIs).
    raw_input = _normalize_spotify_url(raw_input)

    ydl_opts = build_fast_yt_dlp_options(base_dir, output_template, audio_only=True)
    # Sites like TikTok reject downloads unless the referer matches their CDN.
    _apply_platform_headers(ydl_opts, raw_input)

    is_url = raw_input.startswith(('http://', 'https://'))
    is_spotify = ('spotify.com/' in raw_input.lower()
                  or 'open.spotify.com/' in raw_input.lower()
                  or 'spotify.link/' in raw_input.lower())
    is_soundcloud = 'soundcloud.com/' in raw_input.lower() or 'snd.sc/' in raw_input.lower()

    # If Python module missing, use exe fallback for the actual download.
    python_can_download = _mod_yt_dlp() is not None

    def _finish_audio_success(download_folder_name: str, source_ref: str,
                             thumbnail_url: Optional[str] = None) -> bool:
        """Only report success if this download actually produced a usable file."""
        mp3_path = _find_latest_mp3(download_folder_name, before_files=track_before_files)
        if not mp3_path:
            error_callback("Could not finish the audio download: no media file was produced.")
            return False
        # Safety net for the yt-dlp.exe fallback path (no info_dict hook): use
        # the produced filename as the title so tags/history aren't left blank.
        if not get_last_dl_metadata().get('title'):
            try:
                set_last_dl_metadata(title=Path(mp3_path).stem)
            except Exception:
                pass
        _report_mp3_artwork_status(
            download_folder_name,
            status_callback,
            detail_callback,
            source_ref=source_ref,
            thumbnail_url=thumbnail_url,
            before_files=track_before_files,
        )
        success_callback(download_folder_name)
        # A download that reached YouTube and worked proves the network is
        # usable again, so drop any stale refusal instead of failing fast for
        # the next half hour on a wall that has already gone.
        clear_network_block()
        return True

    if is_soundcloud:
        # #2: A set/playlist URL should not be bulk-downloaded directly.
        #      Skip straight to the single-track YouTube fallback.
        is_sc_set = bool(_SOUNDCLOUD_SET_RE.search(raw_input))

        # Snapshot the folder so we can (a) verify a real file appeared and
        # (b) clean up any partial/junk a failed direct attempt may leave.
        sc_before_files = _snapshot_download_files(download_folder)

        # #5: Let users opt OUT of the direct-attempt via the soundcloud_direct_first pref.
        can_direct = soundcloud_direct_first and not is_sc_set

        sc_downloaded = False
        # Why the direct attempt failed, so the fallback's own failure can say
        # whether this track was ever downloadable from SoundCloud at all (a
        # DRM-protected upload is not, whoever asks for it).
        sc_fail_reason = ""
        if can_direct:
            # Step 1: Try to download directly from SoundCloud first.
            status_callback("Attempting SoundCloud direct download...", "#f1c40f")
            try:
                if progress_callback:
                    ydl_opts['progress_hooks'] = [build_progress_hook(status_callback, progress_callback)]

                if python_can_download:
                    with _build_youtube_dl(ydl_opts) as ydl:
                        ydl.download([raw_input])
                else:
                    _fallback_download_with_ytdlp_exe(
                        raw_input,
                        output_template,
                        audio_only=True,
                        status_callback=status_callback,
                        perf_cfg=None,
                        referer='https://www.soundcloud.com/',
                    )

                # #3: Only treat as success if a brand-new media file appeared.
                after_files = _snapshot_download_files(download_folder)
                if after_files - sc_before_files:
                    sc_downloaded = True
            except DownloadCancelled:
                raise
            except Exception as e:
                # #4: Give a clearer explanation of why the direct attempt failed.
                logger.warning("SoundCloud direct download failed: %s", e)
                if _is_aria2_failure(e):
                    ydl_opts.pop('external_downloader', None)
                    ydl_opts.pop('external_downloader_args', None)
                e_str = (str(e) or '').lower()
                if 'drm' in e_str:
                    # Widevine-protected: yt-dlp cannot decrypt it, so no retry
                    # and no other client will change the outcome.
                    reason = "DRM-protected"
                elif '403' in e_str or 'forbidden' in e_str:
                    reason = "blocked"
                elif '429' in e_str or 'too many' in e_str:
                    reason = "rate-limited"
                elif 'timed out' in e_str or 'timeout' in e_str or 'getaddrinfo' in e_str:
                    reason = "network timeout"
                else:
                    reason = "unavailable"
                sc_fail_reason = reason
                status_callback(
                    f"SoundCloud direct download {reason}. Trying YouTube fallback...",
                    "#f39c12",
                )
                # #1: Delete any partial/garbage files created by the failed attempt.
                _remove_new_media_files(download_folder, sc_before_files)

        elif is_sc_set:
            status_callback(
                "SoundCloud playlist/set detected — resolving to a single track on YouTube...",
                "#f39c12",
            )
        else:
            status_callback("Direct SoundCloud download disabled — using YouTube...", "#f39c12")

        if sc_downloaded:
            if _finish_audio_success(download_folder, raw_input):
                return
            return

        # Step 2 (fallback): SoundCloud download failed — search YouTube
        # for the track using metadata extracted from the SoundCloud link.
        status_callback("Reading SoundCloud Metadata...", "#f1c40f")
        try:
            search_query = _build_soundcloud_search_query(raw_input)
            if not search_query:
                raise RuntimeError('Could not extract metadata from SoundCloud link.')

            status_callback(
                "SoundCloud fallback: searching YouTube...", "#f1c40f")
            if progress_callback:
                ydl_opts['progress_hooks'] = [build_progress_hook(status_callback, progress_callback)]

            best = None
            if python_can_download:
                best = _search_and_download_best(search_query, ydl_opts,
                                                    status_callback)
                if best is None:
                    # Fast path failed (no search results / extraction error):
                    # fall back to letting yt-dlp download the search spec directly.
                    with _build_youtube_dl(ydl_opts) as ydl:
                        ydl.download([search_query])
            else:
                _fallback_download_with_ytdlp_exe(
                    search_query,
                    output_template,
                    audio_only=True,
                    status_callback=status_callback,
                    perf_cfg=None,
                )

            _report_mp3_artwork_status(
                download_folder,
                status_callback,
                detail_callback,
                source_ref=search_query,
                thumbnail_url=(best.get('thumbnail') if best else None),
                before_files=track_before_files,
            )
            success_callback(download_folder)
            return
        except DownloadCancelled:
            raise
        except Exception as e:
            refusal = _youtube_refusal_reason(e)
            if refusal:
                # YouTube never ran the search, so nothing here is the user's
                # fault; say which wall was hit instead of blaming the title.
                note_network_block(refusal)
                logger.warning("SoundCloud fallback hit a YouTube refusal: %s", e)
                prefix = ""
                if sc_fail_reason:
                    prefix = (
                        f"The SoundCloud copy could not be downloaded "
                        f"({sc_fail_reason}), and the YouTube fallback could not "
                        f"run.\n\n"
                    )
                error_callback(prefix + refusal)
                return
            if sc_fail_reason:
                # Only DRM is a dead end the user can do nothing about; every
                # other reason may simply succeed on a later attempt.
                if sc_fail_reason == "DRM-protected":
                    why = (
                        "The SoundCloud upload is DRM-protected, which no "
                        "downloader can decrypt, so it was searched for on YouTube "
                        "instead, and nothing there matched."
                    )
                else:
                    why = (
                        f"The SoundCloud copy could not be downloaded "
                        f"({sc_fail_reason}), so it was searched for on YouTube "
                        f"instead, and nothing there matched."
                    )
                error_callback(
                    "Could not find any matching track. Please check the spelling "
                    "and try again.\n\n" + why
                )
                return
            error_callback(f"Could not process SoundCloud track info:\n{e}")
            return

    if is_spotify:
        status_callback("Reading Spotify Metadata...", "#f1c40f")
        try:
            search_query = _build_spotify_search_query(raw_input)
            if not search_query:
                raise RuntimeError('Could not extract metadata from Spotify link.')

            status_callback("Searching YouTube for Spotify track...", "#f1c40f")
            if progress_callback:
                ydl_opts['progress_hooks'] = [build_progress_hook(status_callback, progress_callback)]

            best = None
            if python_can_download:
                best = _search_and_download_best(search_query, ydl_opts,
                                                    status_callback)
                if best is None:
                    # Fast path failed (no search results / extraction error):
                    # fall back to letting yt-dlp download the search spec directly.
                    with _build_youtube_dl(ydl_opts) as ydl:
                        ydl.download([search_query])
            else:
                _fallback_download_with_ytdlp_exe(
                    search_query,
                    output_template,
                    audio_only=True,
                    status_callback=status_callback,
                    perf_cfg=None,
                )

            _report_mp3_artwork_status(
                download_folder,
                status_callback,
                detail_callback,
                source_ref=search_query,
                thumbnail_url=(best.get('thumbnail') if best else None),
                before_files=track_before_files,
            )
            success_callback(download_folder)
            return
        except DownloadCancelled:
            raise
        except Exception as e:
            error_callback(f"Could not process Spotify track info:\n{e}")
            return

    final_input = raw_input
    best_entry = None
    if not is_url:
        # Same fail-fast as the URL path: if YouTube already refused this
        # network, don't spend another doomed search proving it again.
        known_block = cached_network_block()
        if known_block:
            status_callback(
                "YouTube refused this connection earlier. Skipping search...", "#e74c3c")
            error_callback(known_block)
            return
        status_callback("Searching YouTube...", "#f1c40f")
        if progress_callback:
            ydl_opts['progress_hooks'] = [build_progress_hook(status_callback, progress_callback)]

        if python_can_download:
            # Fast path: search + download in one session (no double extraction).
            best_entry = _search_and_download_best(raw_input, ydl_opts,
                                                 status_callback)
        if best_entry is None:
            # Fast path unavailable/failed: fall back to a plain ytsearch1 spec
            # so the normal download path below still works.
            final_input = f"ytsearch1:{raw_input} official audio"
    else:
        status_callback("Downloading audio...", "#f1c40f")

    try:
        if best_entry is None:
            if not python_can_download:
                _fallback_download_with_ytdlp_exe(
                    final_input,
                    output_template,
                    audio_only=True,
                    status_callback=status_callback,
                    perf_cfg=None,
                    referer='https://www.tiktok.com/' if _TIKTOK_URL_RE.search(final_input) else 'https://www.youtube.com/',
                )
            else:
                if progress_callback:
                    ydl_opts['progress_hooks'] = [build_progress_hook(status_callback, progress_callback)]

                with _build_youtube_dl(ydl_opts) as ydl:
                    ydl.download([final_input])

        if not _finish_audio_success(
            download_folder,
            final_input,
            thumbnail_url=(best_entry.get('thumbnail') if best_entry else None),
        ):
            return
    except Exception as download_error:
        # Keep existing fallback behavior, but if yt_dlp missing, we still can try exe-based fallback.
        if ydl_opts.get('external_downloader') and _is_aria2_failure(download_error):
            status_callback("aria2 timed out. Retrying audio with the built-in downloader...", "#f39c12")
            try:
                ydl_opts_no_aria2 = dict(ydl_opts)
                ydl_opts_no_aria2.pop('external_downloader', None)
                ydl_opts_no_aria2.pop('external_downloader_args', None)
                if python_can_download:
                    with _build_youtube_dl(ydl_opts_no_aria2) as ydl:
                        ydl.download([final_input])
                else:
                    _fallback_download_with_ytdlp_exe(
                        final_input,
                        output_template,
                        audio_only=True,
                        status_callback=status_callback,
                        perf_cfg={'use_aria2': False},
                    )
                if _finish_audio_success(download_folder, final_input):
                    return
            except DownloadCancelled:
                raise
            except Exception:
                _remove_new_media_files(download_folder, track_before_files)
                _remove_new_thumbnail_files(download_folder, track_before_files)

        if is_url:
            # Check if this is a direct download URL (YouTube, TikTok, Instagram, etc.)
            is_direct_download = bool(
                _TIKTOK_URL_RE.search(raw_input) or
                _INSTAGRAM_URL_RE.search(raw_input) or
                'youtube.com/' in raw_input.lower() or
                'youtu.be/' in raw_input.lower() or
                'tiktok.com/' in raw_input.lower() or
                'instagram.com/' in raw_input.lower()
            )
            
            if is_direct_download:
                # The shared aria2 retry above has already run, if applicable.
                if _INSTAGRAM_URL_RE.search(raw_input):
                    _remove_new_media_files(download_folder, track_before_files)
                    _remove_new_thumbnail_files(download_folder, track_before_files)
                    error_callback(
                        _clean_error_text(
                            f"MP3 Error: Could not download from Instagram.\n\n{download_error}",
                            "MP3 Error: Could not download from Instagram. Instagram may require login or the post may be private.",
                        )
                    )
                    return
                status_callback("Direct audio download failed. Trying YouTube alternative...", "#f39c12")
            else:
                status_callback("Link protected. Reading track info...", "#f1c40f")
            track_title, artist_name = "", ""

            _ytdlp_mod = _mod_yt_dlp()
            if python_can_download and _ytdlp_mod is not None:
                try:
                    with _ytdlp_mod.YoutubeDL({'quiet': True}) as ydl_meta:
                        info = ydl_meta.extract_info(raw_input, download=False)
                        track_title = info.get('title', '')
                        artist_name = info.get('artist', info.get('uploader', ''))
                except Exception:
                    pass
            else:
                # Derive a crude title/artist from URL; best-effort.
                url_parts = [p for p in raw_input.split('/') if p]
                if url_parts:
                    track_title = url_parts[-1].replace('-', ' ').replace('_', ' ').split('?')[0]
                    if len(url_parts) > 2:
                        artist_name = url_parts[-2].replace('-', ' ').replace('_', ' ')

            if not track_title:
                url_parts = [p for p in raw_input.split('/') if p]
                track_title = url_parts[-1].replace('-', ' ').replace('_', ' ').split('?')[0]
                artist_name = url_parts[-2].replace('-', ' ').replace('_', ' ') if len(url_parts) > 2 else ""

            fallback_text = f"{artist_name} {track_title}".strip()
            # A URL slug is a poor description of a track, and for SoundCloud the
            # page says who actually made it ("Mary by Alex G"). A handle is not
            # an artist: YouTube knows nothing about "alexg232", so the search
            # comes back with whatever else is called Mary.
            if not artist_name and 'soundcloud.com' in raw_input.lower():
                from_page = _soundcloud_fallback_text(raw_input)
                if from_page:
                    fallback_text = from_page
            fallback_query = fallback_text or raw_input
            # If YouTube already refused this network moments ago, do not pay
            # for another doomed round-trip: report it now, with the same words
            # the user would have got anyway.
            known_block = cached_network_block()
            if known_block:
                status_callback(
                    "YouTube refused this connection earlier. Skipping search...", "#e74c3c")
                error_callback(known_block)
                return
            status_callback("Searching YouTube Alternative...", "#f1c40f")
            try:
                if not python_can_download:
                    _fallback_download_with_ytdlp_exe(
                        f"ytsearch1:{fallback_query} official audio",
                        output_template,
                        audio_only=True,
                        status_callback=status_callback,
                        perf_cfg=None,
                    )
                else:
                    if progress_callback:
                        ydl_opts['progress_hooks'] = [build_progress_hook(status_callback, progress_callback)]
                    # Fast path: search + download in one session.
                    best = _search_and_download_best(fallback_query, ydl_opts,
                                                      status_callback)
                    if best is None:
                        raise RuntimeError("No matching YouTube track was found.")

                if not _finish_audio_success(download_folder, fallback_query):
                    return
            except DownloadCancelled:
                raise
            except Exception as search_error:
                refusal = _youtube_refusal_reason(search_error)
                if refusal:
                    note_network_block(refusal)
                    logger.warning("Search fallback hit a YouTube refusal: %s", search_error)
                error_callback(
                    refusal
                    or "Could not find any matching track. Please check the spelling and try again."
                )
        else:
            # Keep classifying here too: this branch also fires when the final
            # download itself was refused. Log it either way, because this is
            # the branch that used to be indistinguishable from a blocked
            # network and sent us chasing the wrong cause.
            refusal = _youtube_refusal_reason(download_error)
            if refusal:
                note_network_block(refusal)
                logger.warning("Final YouTube download hit a refusal: %s", download_error)
            else:
                logger.info("YouTube search returned no match (no refusal detected)")
            error_callback(
                refusal
                or "Could not find any matching track. Please check the spelling and try again."
            )


# ==========================================
#   TAB 2 BACKEND: Slowed + Reverb DSP
# ==========================================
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


def _get_ffmpeg_bin():
    return find_helper("ffmpeg", include_path=True)


def media_output_template(download_folder, url: str) -> str:
    """Default yt-dlp output template for a media download.

    Captionless Instagram posts get the title "Video by <username>" from
    yt-dlp, so every post from one creator lands on the SAME filename --
    and because yt-dlp refuses to overwrite an existing finished video
    file by default, downloading a second post from the same account used
    to be silently skipped as "already downloaded" (see the 'overwrites'
    note in build_fast_yt_dlp_options). Including the post id (a unique
    shortcode for posts/reels) gives every download its own file. Other
    platforms carry unique ids inside their titles already and keep the
    clean name; the suffix also harmlessly rides along when an Instagram
    download falls back to a search on another site.
    """
    if _INSTAGRAM_URL_RE.search(url or ''):
        return os.path.join(download_folder, '%(title)s [%(id)s].%(ext)s')
    return os.path.join(download_folder, '%(title)s.%(ext)s')


def download_video_mp4(
    url: str,
    status_callback: Callable[[str, str], Any],
    success_callback: Callable[[str], Any],
    error_callback: Callable[[str], Any],
    progress_callback: Optional[Callable[[float], Any]] = None,
    ) -> None:
    download_folder = get_download_folder()
    # Bound once so every path below (python API, yt-dlp.exe, direct-media
    # and search fallbacks) names the file identically - a retried or
    # fallback download must never land on a different name.
    output_template = media_output_template(download_folder, url)
    ydl_opts = build_fast_yt_dlp_options(
        base_dir=get_base_dir(),
        output_template=output_template,
        audio_only=False,
    )
    # TikTok's CDN rejects downloads unless the referer points at tiktok.com.
    _apply_platform_headers(ydl_opts, url)
    is_tiktok = bool(_TIKTOK_URL_RE.search(url))
    referer = 'https://www.tiktok.com/' if is_tiktok else 'https://www.youtube.com/'
    video_files_before = _snapshot_download_files(download_folder)

    if progress_callback:
        ydl_opts['progress_hooks'] = [build_progress_hook(status_callback, progress_callback)]

    python_can_download = _mod_yt_dlp() is not None

    def _try_download(opts):
        if not python_can_download:
            _fallback_download_with_ytdlp_exe(
                url,
                output_template,
                audio_only=False,
                status_callback=status_callback,
                perf_cfg=None,
                format_override=opts.get('format'),
                referer=referer,
            )
            return True
        with _build_youtube_dl(opts) as ydl:
            ydl.download([url])
        return True

    try:
        status_callback("Downloading video...", "#f1c40f")
        _try_download(ydl_opts)
        _remove_new_thumbnail_files(download_folder, video_files_before)
        success_callback(download_folder)
    except DownloadCancelled:
        raise
    except Exception as e:
        err_str = _clean_error_text(e)
        is_403 = '403' in err_str or 'Forbidden' in err_str

        # aria2 can time out on a CDN while yt-dlp's native downloader would
        # still succeed. Retry the exact URL without aria2 before reporting a
        # failure to the user.
        if ydl_opts.get('external_downloader') and _is_aria2_failure(err_str):
            status_callback("aria2 timed out. Retrying with the built-in downloader...", "#f39c12")
            try:
                ydl_opts_no_aria2 = dict(ydl_opts)
                ydl_opts_no_aria2.pop('external_downloader', None)
                ydl_opts_no_aria2.pop('external_downloader_args', None)
                _try_download(ydl_opts_no_aria2)
                _remove_new_thumbnail_files(download_folder, video_files_before)
                success_callback(download_folder)
                return
            except DownloadCancelled:
                raise
            except Exception as retry_error:
                err_str = _clean_error_text(retry_error, err_str)

        # For Instagram, show the actual error and don't try fallbacks
        if _INSTAGRAM_URL_RE.search(url):
            error_callback(
                _clean_error_text(
                    f"MP4 Error: Could not download from Instagram.\n\n{err_str or 'Instagram may require login or the post may be private.'}",
                    "MP4 Error: Could not download from Instagram.\n\nInstagram may require login or the post may be private.",
                )
            )
            return

        if is_403 and ydl_opts.get('external_downloader'):
            status_callback("Retrying without external downloader (403 blocked)...", "#f39c12")
            try:
                ydl_opts_no_ext = dict(ydl_opts)
                ydl_opts_no_ext.pop('external_downloader', None)
                ydl_opts_no_ext.pop('external_downloader_args', None)
                _try_download(ydl_opts_no_ext)
                success_callback(download_folder)
                return
            except Exception:
                pass

        # Retry with a different player client if 403 (YouTube blocks certain clients)
        if is_403:
            status_callback("Retrying with alternate player client (403 blocked)...", "#f39c12")
            try:
                ydl_opts_alt = dict(ydl_opts)
                ydl_opts_alt['extractor_args'] = {
                    'youtube': {
                        'player_client': ['tv_embedded', 'web_safari', 'mweb'],
                        'web_rtc': ['0'],
                    },
                }
                _try_download(ydl_opts_alt)
                success_callback(download_folder)
                return
            except Exception:
                pass

        # First fallback: try to discover direct media URLs on the page and download them directly.
        # Uses output_template bound at the top of this function, so both
        # fallbacks below keep the same (Instagram-safe) naming.
        try:
            status_callback("Primary download failed. Searching page for direct media URLs...", "#f39c12")
            try:
                req = _url_request(url, headers={"User-Agent": "Mozilla/5.0"})
                with _urlopen(req, timeout=15) as resp:
                    raw = resp.read(200000)
                page_text = raw.decode('utf-8', errors='replace')
            except Exception:
                page_text = ''

            direct_urls = []
            try:
                direct_urls.extend(re.findall(r'https?://[^\"\'\s<>]+\.m3u8(?:\?[^\"\'\s<>]*)?', page_text, flags=re.IGNORECASE))
                direct_urls.extend(re.findall(r'https?://[^\"\'\s<>]+\.(?:mp4|webm)(?:\?[^\"\'\s<>]*)?', page_text, flags=re.IGNORECASE))
                direct_urls.extend(re.findall(r'file\s*[:=]\s*"(https?://[^\"]+)"', page_text, flags=re.IGNORECASE))
                direct_urls.extend(re.findall(r"file\s*[:=]\s*'(https?://[^']+)'", page_text, flags=re.IGNORECASE))
                direct_urls.extend(re.findall(r'"file"\s*:\s*"(https?://[^\"]+)"', page_text, flags=re.IGNORECASE))
            except Exception:
                direct_urls = []

            seen = set()
            candidates = []
            for u in direct_urls:
                if not u:
                    continue
                if u not in seen:
                    seen.add(u)
                    candidates.append(u)

            for stream_url in candidates:
                try:
                    status_callback(f"Found direct media: {stream_url}", "#f1c40f")
                    if not python_can_download:
                        _fallback_download_with_ytdlp_exe(
                            stream_url,
                            output_template,
                            audio_only=False,
                            status_callback=status_callback,
                            perf_cfg=None,
                        )
                    else:
                        with _build_youtube_dl(ydl_opts) as ydl_direct:
                            ydl_direct.download([stream_url])
                    success_callback(download_folder)
                    return
                except Exception:
                    continue
        except Exception:
            pass

        # Fallback: try to discover a matching YouTube video by page title.
        try:
            status_callback("Primary download failed. Attempting fallback search...", "#f39c12")
            title = None

            _ytdlp_mod = _mod_yt_dlp()
            if python_can_download and _ytdlp_mod is not None:
                try:
                    with _ytdlp_mod.YoutubeDL({'quiet': True}) as ydl_meta:
                        info = ydl_meta.extract_info(url, download=False)
                        title = info.get('title') if isinstance(info, dict) else None
                except Exception:
                    title = None
            else:
                # Best-effort: try HTML title tag.
                try:
                    req = _url_request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with _urlopen(req, timeout=10) as resp:
                        raw = resp.read(65536)
                    html_snip = raw.decode('utf-8', errors='replace')
                    m = re.search(r'<title>(.*?)</title>', html_snip, flags=re.IGNORECASE | re.DOTALL)
                    if m:
                        title = re.sub(r'\s+', ' ', m.group(1)).strip()
                except Exception:
                    title = None

            if title:
                search_query = f"ytsearch1:{title}"
                if not python_can_download:
                    _fallback_download_with_ytdlp_exe(
                        search_query,
                        output_template,
                        audio_only=False,
                        status_callback=status_callback,
                        perf_cfg=None,
                    )
                else:
                    with _build_youtube_dl(ydl_opts) as ydl_search:
                        ydl_search.download([search_query])
                success_callback(download_folder)
                return

        except Exception:
            pass

        error_callback(f"MP4 Error: {e}")


# ==========================================
#   Cache Cleanup Utilities
# ==========================================

def _safe_remove_path(p: str) -> int:
    """Best-effort delete of files/dirs. Returns number of removed filesystem entries."""
    removed = 0
    if not p:
        return 0
    try:
        if os.path.isfile(p) or os.path.islink(p):
            os.remove(p)
            return 1
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p, topdown=False):
                for name in files:
                    fp = os.path.join(root, name)
                    try:
                        os.remove(fp)
                        removed += 1
                    except Exception:
                        pass
                for name in dirs:
                    dp = os.path.join(root, name)
                    try:
                        os.rmdir(dp)
                    except Exception:
                        pass
            try:
                os.rmdir(p)
                removed += 1
            except Exception:
                pass
    except Exception:
        return removed
    return removed


def clear_app_cache():
    """Attempts to clear cache/temp folders created by this app/yt-dlp.

    Returns:
        dict with keys:
          - total_removed (int)
          - removed_paths (list[str])
          - total_freed_bytes (int) (best-effort)
    """
    removed_total = 0
    removed_paths: list[str] = []
    total_freed_bytes = 0

    # 1) yt-dlp cache (best guess)
    candidates: list[str] = []
    ytdlp_home = os.environ.get("YTDLP_HOME")
    if ytdlp_home:
        candidates.append(os.path.join(ytdlp_home, "cache"))

    # Common cache locations
    try:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(os.path.join(local_app_data, "yt-dlp"))
            candidates.append(os.path.join(local_app_data, "yt-dlp", "cache"))
    except Exception:
        pass

    # Fallback: user cache dir (works on Windows too via HOME)
    home = str(Path.home())
    candidates.append(os.path.join(home, ".cache", "yt-dlp"))
    candidates.append(os.path.join(home, ".cache", "yt-dlp", "cache"))

    # 2) __pycache__ next to app code/executable
    try:
        base_dir = get_base_dir()
        for root, dirs, files in os.walk(base_dir):
            if "node_modules" in root:
                continue
            for d in dirs:
                if d == "__pycache__":
                    candidates.append(os.path.join(root, d))
    except Exception:
        pass

    # 3) Temporary download/extraction leftovers
    try:
        tmp_dir = tempfile.gettempdir()
        patterns = ["yt-dlp*", "youtube_dl*", "ffmpeg*", "*.part", "*.ytdlp*", "*.temp*"]
        for pat in patterns:
            for match in glob.glob(os.path.join(tmp_dir, pat)):
                candidates.append(match)
    except Exception:
        pass

    # De-dup
    unique = []
    seen = set()
    for c in candidates:
        if c and c not in seen:
            seen.add(c)
            unique.append(c)

    for p in unique:
        if not os.path.exists(p):
            continue
        try:
            size_here = 0
            try:
                if os.path.isfile(p) or os.path.islink(p):
                    size_here = os.path.getsize(p)
                elif os.path.isdir(p):
                    for root, dirs, files in os.walk(p):
                        for name in files:
                            fp = os.path.join(root, name)
                            try:
                                size_here += os.path.getsize(fp)
                            except Exception:
                                pass
            except Exception:
                size_here = 0

            removed_here = _safe_remove_path(p)
            if removed_here > 0 or not os.path.exists(p):
                removed_total += removed_here
                removed_paths.append(p)
                total_freed_bytes += size_here
        except Exception:
            continue

    return {
        "total_removed": removed_total,
        "removed_paths": removed_paths,
        "total_freed_bytes": total_freed_bytes,
    }
