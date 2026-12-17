"""Download output discovery, partial files and cache management."""

import glob
import os
from pathlib import Path
import tempfile
from typing import Optional


_AUDIO_EXTENSIONS = {'.mp3', '.flac', '.wav', '.opus', '.m4a', '.aac', '.ogg'}


class _FileSnapshot(set[str]):
    """Retain the name set for cleanup and file versions for same-name downloads."""

    def __init__(self) -> None:
        super().__init__()
        self.audio: dict[str, tuple[int, int, int]] = {}


def _version(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_mtime_ns, info.st_size, info.st_ino


def _snapshot_download_files(folder: str) -> set:
    """Record existing names and audio versions in one directory pass."""
    names = _FileSnapshot()
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.is_file():
                    continue
                names.add(entry.name)
                if os.path.splitext(entry.name)[1].lower() in _AUDIO_EXTENSIONS:
                    try:
                        names.audio[entry.name] = _version(entry.stat())
                    except OSError:
                        continue  # Keep the name protected even if stat failed.
    except FileNotFoundError:
        pass  # The downloader may create a new destination folder.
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


def _find_latest_mp3(download_folder: str, before_files: Optional[set] = None) -> Optional[str]:
    """Find a nonempty audio output, preferring the requested codec.

    Plain name sets exclude existing files. A full snapshot additionally
    identifies an overwrite by its changed size, modification time or inode.
    """
    import downloader as dl

    wanted = dl.get_audio_extension()
    versions = before_files.audio if isinstance(before_files, _FileSnapshot) else {}
    best = None
    try:
        with os.scandir(download_folder) as entries:
            for entry in entries:
                ext = os.path.splitext(entry.name)[1].lower()
                if ext not in _AUDIO_EXTENSIONS and ext != wanted:
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not info.st_size:
                    continue
                if before_files is not None and entry.name in before_files:
                    old = versions.get(entry.name)
                    if old is None or _version(info) == old:
                        continue
                candidate = (ext == wanted, info.st_mtime_ns, entry.path)
                if best is None or candidate > best:
                    best = candidate
    except OSError:
        return None
    return best[2] if best else None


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
    import downloader as dl

    wanted_ext = dl.get_audio_extension()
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
    import downloader as dl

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
        base_dir = dl.get_base_dir()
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

            removed_here = dl._safe_remove_path(p)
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
