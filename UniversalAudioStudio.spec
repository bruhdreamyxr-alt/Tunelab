# -*- mode: python ; coding: utf-8 -*-

import os

# The updater helper must exist BEFORE this build runs:
#   build_updaters.bat   (produces dist\updater_cli.exe)
_HERE = os.path.dirname(os.path.abspath(SPEC))
_UPDATE_HELPER = os.path.join(_HERE, 'dist', 'updater_cli.exe')
if not os.path.isfile(_UPDATE_HELPER):
    raise SystemExit(
        'dist\\updater_cli.exe not found - run build_updaters.bat first '
        'so the app can self-update.'
    )

# Optional: bundle helper executables so end users don't install anything.
# Place the files next to this spec before building. Destination '.' = the
# bundle root next to the main EXE (also mirrored into _internal for the
# sys._MEIPASS lookup).
def _bundle_if_exists(name):
    src = os.path.join(_HERE, name)
    if os.path.isfile(src):
        # (source, dest_dir) — dest '.' = bundle root next to the .exe
        return [(name, '.')]
    return []

_ARIA2_DATAS = _bundle_if_exists('aria2c.exe')
_FFPLAY_DATAS = _bundle_if_exists('ffplay.exe')

# The probe entry point: a copy of the app spec that runs a diagnostic script
# instead of the GUI, so the lazy imports and the _internal helper lookup can be
# proven inside a real frozen bundle. Only built when asked for explicitly.
_PROBE = os.environ.get('TUNELAB_FROZEN_PROBE')

a = Analysis(
    [_PROBE] if _PROBE else ['main.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('ffmpeg.exe', '.'),
        ('ffprobe.exe', '.'),
        ('yt-dlp.exe', '.'),
        (_UPDATE_HELPER, '.'),
        # Qt loads the icon from the bundle root and arrows from assets/.
        ('assets/tune_lab.png', '.'),
        ('assets/tune_lab.ico', '.'),
        ('assets/chevron.svg', 'assets'),
        ('assets/up.svg', 'assets'),
    ] + _ARIA2_DATAS + _FFPLAY_DATAS,
    hiddenimports=[
        # Both the normal and diagnostic entry points need the Qt desktop.
        'v3_app',
        'yt_dlp',
        'yt_dlp.postprocessor.embedthumbnail',
        'yt_dlp.postprocessor.ffmpeg',
        'yt_dlp.networking._curlcffi',
        'curl_cffi',
        'curl_cffi.requests',
        'pedalboard',
        'soundfile',
        'sounddevice',
        'numpy',
        'mutagen',
        'mutagen.mp3',
        'mutagen.id3',
        # The AEP converter tab's parser (Fortiche's reverse-engineered .aep
        # reader). Imported lazily via aep_convert at conversion time, so the
        # static analysis cannot follow it — same story as PIL/pedalboard.
        'py_aep',
        # Lazy downloader imports for artwork and audio processing.
        'PIL.Image',
        'pedalboard.io',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', '_tkinter', 'customtkinter', 'darkdetect'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='UniversalAudioStudio' if not _PROBE else 'FrozenProbe',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=bool(_PROBE),
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # The app icon, so the .exe in Explorer, on the taskbar and in Alt-Tab is
    # TuneLab and not PyInstaller's default. (The macOS bundle keeps its own
    # .icns, so this spec stays Windows-only.)
    icon='assets/tune_lab.ico',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='UniversalAudioStudio' if not _PROBE else 'FrozenProbe',
)
