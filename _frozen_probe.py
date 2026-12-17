"""Exercise the Qt desktop, helper lookup and Studio export inside a bundle.

Set TUNELAB_FROZEN_PROBE=_frozen_probe.py before building the app spec.
Run dist/FrozenProbe/FrozenProbe.exe and check its exit status.
"""
import os
from pathlib import Path
import sys
import tempfile


def check_desktop():
    from PySide6.QtCore import Qt
    from v3_app import Window, create_app, PAGES, preferences

    app = create_app()
    window = Window(capture=True)
    window.setAttribute(Qt.WA_DontShowOnScreen)
    window.show()
    try:
        for name in PAGES:
            window.go(name)
            app.processEvents()
            if not window.pages[name].isVisible() or window.nav[name].icon().isNull():
                raise RuntimeError(f"Could not render {name}")
        # Use the real Qt file writer within the disposable profile.
        settings = {"concurrent_fragment_downloads": 19, "aria2_connections": 11}
        window.prefs.update(settings)
        window.capture = False
        window.persist()
        saved = preferences()
        if any(saved.get(key) != value for key, value in settings.items()):
            raise RuntimeError("Download preferences did not round-trip")
        print(f"Rendered {len(PAGES)} desktop pages and checked saved settings")
    finally:
        window.close()


def check_engine():
    import downloader as dl

    for name in ("ffmpeg", "ffprobe", "yt-dlp"):
        path = dl.find_helper(name, include_path=False)
        if not path:
            raise RuntimeError(f"Missing bundled helper: {name}")
        print(name, path)
    for load in (dl._mod_yt_dlp, dl._mod_mutagen, dl._mod_image, dl._mod_soundfile):
        if load() is None:
            raise ImportError(f"Missing dependency for {load.__name__}")
    with dl._build_youtube_dl({"quiet": True, "no_warnings": True}) as engine:
        print("Downloader initialized:", type(engine).__name__)


def check_studio(folder):
    import numpy as np
    import soundfile as sf
    from v3_tools import _edit, _inspect

    source = folder / "tone.wav"
    tone = .25 * np.sin(2 * np.pi * 440 * np.arange(44100 * 3) / 44100)
    sf.write(source, tone, 44100)
    settings = [0, 3, .75, 30, 0, 0, 0, 0, 0, 0]
    result = _edit(source, settings, False, False, "MP3", folder / "render.mp3")
    duration, peaks = _inspect(result)
    if abs(duration - 4) > .15 or max(peaks) <= 0:
        raise RuntimeError(f"Unexpected Studio export ({duration:.2f} seconds)")
    print(f"Exported and decoded {duration:.2f} seconds of slowed audio with reverb")


if __name__ == "__main__":
    print("Frozen:", bool(getattr(sys, "frozen", False)), sys.executable)
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        data = root / "AudioDownloader"
        data.mkdir()
        (data / ".legacy_data_migrated").touch()
        (data / "desktop-v3.json").write_text("{}", encoding="utf-8")
        os.environ.update(APPDATA=scratch, LOCALAPPDATA=scratch,
                          TUNELAB_LIBRARY_DB=str(data / "library.sqlite3"))
        check_desktop()
        check_engine()
        check_studio(root)
    print("DONE-PROBE-COMPLETE")
