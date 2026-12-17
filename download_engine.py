"""yt-dlp version checks, updates, executable management and preview streams."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Optional, cast


def get_ytdlp_version() -> Optional[str]:
    """Best-effort yt-dlp version: Python module first, then bundled exe."""
    import downloader as dl

    try:
        from importlib.metadata import version as _md_version
        return _md_version('yt-dlp')
    except Exception:
        pass
    exe = dl._get_ytdlp_exe()
    if not exe:
        return None
    try:
        completed = subprocess.run(
            [exe, '--version'],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', errors='replace',
            **dl._no_window_kwargs(), timeout=20,
        )
        out = (completed.stdout or '').strip().splitlines()
        if completed.returncode == 0 and out:
            return out[-1].strip()
    except Exception as e:
        dl.logger.debug("yt-dlp --version probe failed: %s", e)
    return None


def update_ytdlp(status_callback: Optional[Callable[[str, str], Any]] = None) -> str:
    """Update whichever yt-dlp engine is active (module -> pip; else bundled exe -U).

    In packaged (frozen) builds ``sys.executable`` is the PyInstaller bootloader,
    NOT python.exe, so the pip route can never work there -- the bundled
    yt-dlp.exe (-U) is used instead.
    """
    import downloader as dl

    def _say(text: str, color: str) -> None:
        if status_callback:
            try:
                status_callback(text, color)
            except Exception:
                pass

    _say("Checking for yt-dlp updates...", "#3498db")
    before = dl.get_ytdlp_version()

    if not getattr(sys, "frozen", False) and dl._mod_yt_dlp() is not None:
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

        after = dl.get_ytdlp_version()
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
    exe = dl._writable_ytdlp_copy()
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
            **dl._no_window_kwargs(), timeout=300,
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

    after = dl.get_ytdlp_version()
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
    import downloader as dl

    try:
        with open(dl._UPDATE_CHECK_CACHE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return False
    return isinstance(data, dict) and data.get(kind) == time.strftime("%Y-%m-%d")


def _mark_update_check_done(kind: str) -> None:
    """Record that an update check of *kind* ran today."""
    import downloader as dl

    try:
        data = {}
        try:
            with open(dl._UPDATE_CHECK_CACHE, "r", encoding="utf-8") as f:
                data = json.load(f) if f.readable() else {}
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        data[kind] = time.strftime("%Y-%m-%d")
        with open(dl._UPDATE_CHECK_CACHE, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass  # Non-writable cache just means we check again next launch


def check_ytdlp_update_available(timeout: float = 8.0) -> dict:
    """Compare local yt-dlp vs latest GitHub release.

    Returns {'status': 'update'|'current'|'unknown', 'local', 'latest'};
    never raises -- trouble degrades to status 'unknown'.
    """
    import downloader as dl

    local = dl.get_ytdlp_version()
    latest = None
    try:
        req = dl._url_request(
            dl._YTDLP_RELEASES_API, headers={"User-Agent": dl._BROWSER_UA})
        with dl._urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(200000).decode("utf-8", errors="replace"))
        if isinstance(data, dict):
            latest = str(data.get("tag_name") or data.get("name") or "").strip()
    except Exception as e:
        dl.logger.debug("yt-dlp update check failed: %s", e)
        return {"status": "unknown", "local": local, "latest": None}

    lt = dl._parse_version_tuple(latest)
    lvt = dl._parse_version_tuple(local or "")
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
    import downloader as dl

    candidates = []
    names = dl.helper_exe_names("yt-dlp")
    user_copy = os.path.join(dl._get_user_data_dir(), names[0])
    candidates.append(user_copy)
    for name in names:
        found = dl.find_bundled_exe(name)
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
    import downloader as dl

    exe = dl._get_ytdlp_exe()
    if not exe:
        return None
    dest = os.path.join(dl._get_user_data_dir(), dl.helper_exe_names("yt-dlp")[0])
    if os.path.abspath(exe) == os.path.abspath(dest):
        return dest
    # os.access(W_OK) only reflects the read-only attribute on Windows and
    # ignores ACLs, so it reports True for Program Files. Detect the install
    # directory explicitly instead.
    install_dir = os.path.abspath(dl.get_base_dir()) if getattr(sys, "frozen", False) else ""
    try:
        in_install_dir = bool(install_dir) and os.path.abspath(exe).lower().startswith(
            install_dir.lower() + os.sep
        )
        if not in_install_dir and os.access(exe, os.W_OK):
            return exe
        if not os.path.isfile(dest) or os.path.getmtime(dest) < os.path.getmtime(exe):
            shutil.copyfile(exe, dest)
            dl.logger.info("Copied yt-dlp.exe to writable location %s", dest)
        return dest
    except Exception as e:
        dl.logger.warning("Could not stage yt-dlp.exe for update: %s", e)
        return exe


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Best-effort terminate a spawned subprocess (and children on Windows)."""
    import downloader as dl

    try:
        if os.name == 'nt':
            subprocess.run(
                ['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **dl._no_window_kwargs(),
                timeout=5,
            )
        else:
            proc.terminate()
    except Exception:
        dl.logger.debug("Graceful kill failed for pid %s; forcing", getattr(proc, 'pid', '?'))
        try:
            proc.kill()
        except Exception:
            dl.logger.debug("Could not kill child process %s", getattr(proc, 'pid', '?'))


def _run_yt_dlp_exe(args: list[str], status_callback: Optional[Callable[[str, str], Any]] = None) -> None:
    """Run yt-dlp.exe as a fallback when the Python module isn't available."""
    import downloader as dl

    ytdlp_exe = dl._get_ytdlp_exe()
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
        **dl._no_window_kwargs(),  # CREATE_NO_WINDOW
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
                if dl.is_download_cancel_requested():
                    dl._kill_process_tree(process)
                    raise dl.DownloadCancelled("Download cancelled by user.")
    finally:
        if process.poll() is None:
            try:
                process.kill()
            except Exception:
                dl.logger.debug("Failed to clean up yt-dlp.exe process")
    if process.returncode != 0:
        raise RuntimeError("yt-dlp.exe failed:\n" + (output or ""))


def can_resolve_preview() -> bool:
    """True if a preview stream URL can be resolved.

    Returns True when either the Python ``yt_dlp`` module is importable or a
    bundled ``yt-dlp.exe`` (in the base dir or on PATH) is available.
    """
    import downloader as dl

    if dl._mod_yt_dlp() is not None:
        return True
    return dl._get_ytdlp_exe() is not None


def resolve_preview_stream(url: str, audio_only: bool = False) -> str:
    """Return a direct, playable stream URL for previewing ``url``.

    Tries the Python ``yt_dlp`` module first (``extract_info``), then falls back
    to the bundled ``yt-dlp.exe`` (``-g``) when the module is missing. Raises a
    ``RuntimeError`` with an actionable message if neither is available.
    """
    import downloader as dl

    _ytdlp_mod = dl._mod_yt_dlp()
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
        ydl_opts = dl._apply_platform_headers(ydl_opts, url)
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
    ytdlp_exe = dl._get_ytdlp_exe()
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
    import downloader as dl

    _ytdlp_mod = dl._mod_yt_dlp()
    if _ytdlp_mod is None:
        raise RuntimeError(
            "Missing dependency: 'yt-dlp' Python module is required for this codepath. "
            "If you have yt-dlp.exe, downloader() functions should fall back to it."
        )
    return _ytdlp_mod.YoutubeDL(cast(Any, options))
