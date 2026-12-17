"""Render each desktop page with Qt without capturing other windows."""
from pathlib import Path
import sys
import tempfile
import time
import wave

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from v3_app import Window, create_app, PAGES
from PySide6.QtCore import Qt
from PIL import Image

def main():
    out = root / '_shots' / 'v3'
    out.mkdir(exist_ok=True, parents=True)
    app = create_app()
    win = Window(capture=True)
    win.setAttribute(Qt.WA_DontShowOnScreen)
    win.resize(960,640)
    win.show()
    sheet = Image.new('RGB',(1200,1200),'#101216')
    for i,name in enumerate(PAGES):
        win.go(name)
        if name == 'Library':
            library = win.pages[name]
            library.toggle_view.setChecked(False)
            library._render()
        for _ in range(5):
            app.processEvents()
        image = win.grab()
        file = out / (name+'.png')
        image.save(str(file))
        print(name, win.width(), win.height(),win.stack.width(),win.stack.height(),flush=True)
        with Image.open(file) as frame:
            frame.thumbnail((598,398))
            sheet.paste(frame,(i%2*600,i//2*400))
        if name == 'Library':
            library.toggle_view.setChecked(True)
            library._render()
            for _ in range(10):
                app.processEvents()
                time.sleep(.02)
            win.grab().save(str(out/'Artwork.png'))
    sheet.save(out/'Overview.png')
    with tempfile.TemporaryDirectory() as folder:
        import numpy as np
        sample = Path(folder) / 'Studio example.wav'
        t = np.arange(44100 * 24) / 44100
        tone = np.sin(440*np.pi*t) * (0.4+0.23*np.cos(t*1.3)+0.16*np.cos(t*6)) * (1+0.24*np.cos(t*32))
        with wave.open(str(sample),'wb') as f:
            f.setparams((1,2,44100,0,'NONE',''))
            f.writeframes((tone*32000).astype('<i2').tobytes())
        win.edit(sample)
        studio = win.pages['Studio']
        while studio.busy:
            app.processEvents()
            time.sleep(.01)
        if not studio.source:
            raise RuntimeError(studio.status.text())
        studio.values[0].setValue(3)
        studio.values[1].setValue(21)
        app.processEvents()
        win.grab().save(str(out/'Waveform.png'))
        win.go('Converter')
        win.pages['Converter'].add_paths([sample])
        app.processEvents()
        win.grab().save(str(out/'Batch.png'))
    win.go('Download')
    win.home.source.setPlainText('https://example.org/watch?v=sample')
    win.home.lookup.stop()
    win.home.group.button(1).click()
    win.home.show_track('Late Night Radio • The Complete Live Session at North Shore Studios',
                        'North Shore Radio  ·  3:30  ·  1080p  ·  ≈ 56 MB', (out/'Waveform.png').read_bytes())
    for _ in range(4):
        app.processEvents()
    win.grab().save(str(out/'Source.png'))
    win.apply_theme('Serika Light')
    win.collapse(True)
    app.processEvents()
    win.grab().save(str(out/'Light.png'))
    win.close()

if __name__ == '__main__':
    main()
