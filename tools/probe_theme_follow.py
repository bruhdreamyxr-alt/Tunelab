"""Check live Qt rendering across themes and pages using a scratch profile."""
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def check_color(widget, x, y, expected, description):
    image = widget.grab().toImage()
    scale = image.devicePixelRatio()
    actual = image.pixelColor(round(x * scale), round(y * scale)).name()
    if actual != expected.lower():
        raise AssertionError(f"{description} rendered {actual}, expected {expected}")


def probe():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFrame
    from v3_app import COLOR_THEMES, PAGES, Window, create_app

    app = create_app()
    window = Window(capture=True)
    window.setAttribute(Qt.WA_DontShowOnScreen)
    window.show()
    try:
        for page in PAGES:
            window.go(page)
        for index, (name, colors) in enumerate(COLOR_THEMES.items()):
            window.apply_theme(name)
            window.collapse(bool(index % 2))
            app.processEvents()
            check_color(window.sidebar, 5, 5, colors["sidebar"], f"{name} sidebar")
            check_color(window, window.sidebar.width() + 5, 5, colors["bg"], f"{name} window")
            for page in PAGES:
                window.nav[page].click()
                app.processEvents()
                current = window.pages[page]
                if not current.isVisible() or not window.nav[page].isChecked():
                    raise AssertionError(f"{name} navigation failed on {page}")
                for card in current.findChildren(QFrame, "card"):
                    if card.isVisible():
                        check_color(card, card.width() // 2, 4, colors["surface"], f"{name} {page} card")
        print(f"Checked {len(COLOR_THEMES)} Qt themes on {len(PAGES)} pages.")
    finally:
        window.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        data = Path(scratch) / "AudioDownloader"
        data.mkdir()
        (data / ".legacy_data_migrated").touch()
        (data / "desktop-v3.json").write_text("{}", encoding="utf-8")
        os.environ.update(APPDATA=scratch, LOCALAPPDATA=scratch,
                          TUNELAB_LIBRARY_DB=str(data / "library.sqlite3"))
        probe()
