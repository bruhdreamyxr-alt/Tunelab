"""TuneLab 3 desktop shell. Start with python main.py."""
import json
from pathlib import Path
import sys
import threading
from PySide6.QtCore import Qt, Signal, QTimer, QDir, QSaveFile, QIODevice, QSignalBlocker
from PySide6.QtGui import QShortcut, QKeySequence, QIcon, QPalette, QColor
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QStackedWidget, QFrame,
    QComboBox, QCheckBox, QSpinBox, QMessageBox, QDialog, QLineEdit, QListWidget, QStyleFactory,
    QFileDialog, QSystemTrayIcon, QColorDialog, QPlainTextEdit, QTextEdit, QAbstractSpinBox)
from ui_theme import CUSTOM_THEME_NAME, custom_palette
import downloader as dl
import download_queue
import library_db
from v3_design import COLOR_THEMES, box, button, card, label, theme, refresh_icons, refresh_icon
from v3_home import Home
from v3_library import Library, Player
from version import __version__

PAGES = ('Download', 'Library', 'Studio', 'Converter', 'Settings', 'Updates')
DATA = Path(download_queue.APP_DATA_DIR)
PREF_FILE = DATA / 'desktop-v3.json'


def preferences():
    legacy = DATA if getattr(sys, 'frozen', False) else Path(__file__).parent
    for path in (PREF_FILE, legacy / 'ui_prefs.json'):
        try:
            prefs = json.loads(path.read_text(encoding='utf-8-sig'))
            if isinstance(prefs, dict):
                return prefs
        except (OSError, ValueError):
            continue
    return {}


class Settings(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        layout = box(self, gap=12)
        appearance, a = card()
        layout.addWidget(appearance)
        a.addWidget(label('Appearance', 'heading'))
        row = box(horizontal=True)
        row.addWidget(label('Color theme'), 1)
        self.themes = QComboBox()
        self.themes.addItems(list(COLOR_THEMES))
        self.themes.setCurrentText(win.theme_name)
        self.themes.currentTextChanged.connect(win.apply_theme)
        row.addWidget(self.themes)
        row.addWidget(button('Accent',self.accent))
        a.addLayout(row)
        self.check(a, 'Compact sidebar', 'compact_nav', False, win.collapse)
        transfers, t = card()
        layout.addWidget(transfers)
        t.addWidget(label('Downloads', 'heading'))
        self.check(t, 'Show title and artwork when I paste a link', 'inspect_links', True)
        self.check(t, 'Use aria2 when available', 'use_aria2', True)
        for key, text, limit in [('aria2_connections','Connections per file',16),
                                 ('concurrent_fragment_downloads','Parallel fragments',32)]:
            row = box(horizontal=True)
            row.addWidget(label(text), 1)
            control = QSpinBox()
            control.setRange(1,limit)
            control.setValue(win.prefs.get(key, dl.DEFAULT_PERF_CONFIG[key]))
            control.valueChanged.connect(lambda n,k=key: self.change(k,n))
            row.addWidget(control)
            t.addLayout(row)
        tools, b = card()
        layout.addWidget(tools)
        b.addWidget(label('Preferences', 'heading'))
        row = box(horizontal=True)
        row.addWidget(button('Export settings', self.export))
        row.addWidget(button('Import settings', self.restore))
        if win.tray:
            self.check(row, 'Notify on completion', 'notify', False)
        b.addLayout(row)
        layout.addStretch()

    def accent(self):
        base = dict(COLOR_THEMES[self.win.theme_name])
        color = QColorDialog.getColor(QColor(base['accent']), self, 'Accent color')
        if color.isValid():
            base['accent'] = color.name()
            self.win.save('custom_theme_roles', base)
            self.win.save('custom_theme_mode',base['mode'])
            COLOR_THEMES[CUSTOM_THEME_NAME] = custom_palette(base,base['mode'])
            if self.themes.currentText() == CUSTOM_THEME_NAME:
                self.win.apply_theme(CUSTOM_THEME_NAME)
            else:
                self.themes.setCurrentText(CUSTOM_THEME_NAME)

    def change(self, key, value):
        self.win.save(key,value)
        if key in dl.DEFAULT_PERF_CONFIG:
            dl.set_performance_config({key:value})

    def check(self, layout, text, key, default, callback=None):
        c = QCheckBox(text)
        c.setChecked(bool(self.win.prefs.get(key,default)))
        c.toggled.connect(callback or (lambda on: self.change(key,on)))
        layout.addWidget(c)
        if key == 'compact_nav':
            self.compact = c

    def export(self):
        path = QFileDialog.getSaveFileName(self, 'Export settings', 'TuneLab.json', 'JSON (*.json)')[0]
        if path:
            self.win.persist(Path(path))

    def restore(self):
        path = QFileDialog.getOpenFileName(self, 'Import settings', '', 'JSON (*.json)')[0]
        if not path:
            return
        try:
            prefs = json.loads(Path(path).read_text(encoding='utf-8-sig'))
            if not isinstance(prefs,dict):
                raise ValueError
            valid = {k:v for k,v in prefs.items() if type(v) in (bool,int,str) and k not in ('custom_theme_roles','presets')}
            roles = prefs.get('custom_theme_roles')
            if isinstance(roles, dict):
                valid['custom_theme_roles'] = {k:v for k,v in roles.items() if isinstance(v,str)}
            if isinstance(prefs.get('presets'),dict):
                valid['presets'] = {k:v for k,v in prefs['presets'].items()
                                    if isinstance(v,list) and len(v)==3 and v[0] in (0,1)
                                    and all(isinstance(t,str) for t in v[1:])}
            if not isinstance(valid.get('save_folder',''),str):
                raise ValueError
            for key,default in dl.DEFAULT_PERF_CONFIG.items():
                if key in valid and type(valid[key]) is not type(default):
                    raise ValueError
            self.win.prefs.update(valid)
            self.win.persist()
            QMessageBox.information(self,'Settings imported','Restart TuneLab to apply your imported settings.')
        except (OSError, ValueError):
            QMessageBox.warning(self,'Settings','Could not read this settings file.')


class Window(QMainWindow):
    finished = Signal(object,object)

    def __init__(self, capture=False):
        super().__init__()
        self.setWindowTitle('TuneLab')
        self.setWindowIcon(QIcon(str(Path(__file__).parent / ('tune_lab.ico' if getattr(sys,'frozen',False) else 'assets/tune_lab.ico'))))
        self.resize(960,640)
        self.setMinimumSize(940,610)
        self.setAcceptDrops(True)
        self.capture = capture
        self.closing = False
        self.finished.connect(self.deliver, Qt.QueuedConnection)
        self.prefs = preferences()
        COLOR_THEMES[CUSTOM_THEME_NAME] = custom_palette(self.prefs.get('custom_theme_roles'),self.prefs.get('custom_theme_mode','dark'))
        self.theme_name = self.prefs.get('desktop_theme','MediaDrop Dark')
        if self.theme_name not in COLOR_THEMES:
            self.theme_name = 'MediaDrop Dark'
        dl.set_performance_config(dl.perf_cfg_from_prefs(self.prefs))
        dl.set_download_folder(self.prefs.get('save_folder', ''))
        dl.set_audio_format(self.prefs.get('audio_format', 'mp3_vbr'))
        download_queue.set_history_sink(library_db.record)
        root = QWidget(objectName='root')
        self.setCentralWidget(root)
        shell = box(root, gap=0, horizontal=True)
        self.sidebar = QFrame(objectName='sidebar')
        shell.addWidget(self.sidebar)
        nav = box(self.sidebar, 12, 5)
        brand = box(horizontal=True)
        self.logo = label('', 'logo')
        self.logo.setFixedSize(36,36)
        self.logo.setAlignment(Qt.AlignCenter)
        self.brand = label('TuneLab','brand')
        brand.addWidget(self.logo)
        brand.addWidget(self.brand,1)
        nav.addSpacing(8)
        nav.addLayout(brand)
        nav.addSpacing(27)
        self.nav = {}
        for i,name in enumerate(PAGES):
            if i == 4:
                nav.addStretch()
            action = button('  '+name, lambda n=name:self.go(n), 'nav',name)
            action.setCheckable(True)
            action.setAccessibleName(name)
            action.setToolTip(f'{name}  ·  Ctrl+{i+1}')
            self.nav[name] = action
            nav.addWidget(action)
            self.shortcut(f'Ctrl+{i+1}', lambda n=name:self.go(n))
        self.panel = button('  Collapse',lambda:self.collapse(not self.prefs.get('compact_nav')), 'ghost','Panel')
        self.panel.setToolTip('Toggle sidebar')
        nav.addSpacing(12)
        nav.addWidget(self.panel)
        body = box(margin=18, gap=12)
        shell.addLayout(body,1)
        head = box(horizontal=True)
        self.title = label('Download', 'title')
        head.addWidget(self.title)
        head.addStretch()
        head.addWidget(button('Commands    Ctrl+K', self.commands, 'ghost','Search'))
        head.addWidget(label('v'+__version__,'badge'))
        body.addLayout(head)
        self.stack = QStackedWidget()
        body.addWidget(self.stack,1)
        self.player = Player()
        body.addWidget(self.player)
        self.tray = None
        if not capture and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(),self)
            self.tray.setToolTip('TuneLab')
            self.tray.activated.connect(lambda *_:self.showNormal())
            self.tray.setVisible(bool(self.prefs.get('notify')))
        self.pages = {}
        self.apply_theme(self.theme_name)
        self.home = Home(self)
        self.home.queue.completed.connect(self.completed)
        self.pages['Download'] = self.home
        self.stack.addWidget(self.home)
        refresh_icons(self, self.home)
        self.collapse(bool(self.prefs.get('compact_nav')))
        self.go('Download')
        self.shortcut('Ctrl+K', self.commands)
        self.shortcut('Ctrl+Return',lambda:self.home.submit() if self.stack.currentWidget() is self.home else None)
        self.shortcut('Ctrl+L',self.focus_source)
        self.shortcut('Ctrl+F',self.focus_search)
        self.home.source.setFocus()
        if not capture:
            QTimer.singleShot(3000, self.start_updates)

    def start_updates(self):
        if not self.closing:
            self.page('Updates').startup()

    def persist(self, path=PREF_FILE):
        if self.capture:
            return
        file = QSaveFile(str(path))
        data = json.dumps(self.prefs,indent=2).encode()
        if not file.open(QIODevice.WriteOnly) or file.write(data)!=len(data) or not file.commit():
            QMessageBox.warning(self,'Preferences',file.errorString())

    def save(self,key,value):
        if self.prefs.get(key) != value:
            self.prefs[key] = value
            self.persist()
        if key == 'notify' and self.tray:
            self.tray.setVisible(value)

    def shortcut(self,key,fn):
        QShortcut(QKeySequence(key),self).activated.connect(fn)

    def apply_theme(self,name):
        self.theme_name = name
        p = COLOR_THEMES[name]
        palette = QPalette()
        for role,key in [('Window','bg'),('Base','surface'),('Button','surface'),('Text','text'),
                         ('ButtonText','text'),('WindowText','text'),('Highlight','accent'),
                         ('PlaceholderText','sub'),('ToolTipBase','surface'),('ToolTipText','text')]:
            palette.setColor(getattr(QPalette,role),QColor(p[key]))
        QApplication.setPalette(palette)
        theme(self,name)
        if hasattr(self,'home'):
            self.save('desktop_theme',name)
            self.home.recolor()

    def collapse(self,on):
        self.sidebar.setFixedWidth(70 if on else 174)
        self.brand.setVisible(not on)
        self.panel.setText('' if on else '  Collapse')
        self.panel.setAccessibleName('Expand sidebar' if on else 'Collapse sidebar')
        for name,b in self.nav.items():
            b.setText('' if on else '  '+name)
        if 'Settings' in self.pages:
            control = self.pages['Settings'].compact
            with QSignalBlocker(control):
                control.setChecked(on)
        if self.prefs.get('compact_nav', False) != on:
            self.save('compact_nav',on)

    def page(self,name):
        if name not in self.pages:
            if name == 'Library':
                page = Library(self)
                page.historyChanged.connect(self.home.refresh)
                page.playRequested.connect(self.player.play)
                page.reuseRequested.connect(self.reuse)
                page.editRequested.connect(self.edit)
            elif name in ('Studio','Converter'):
                from v3_tools import Studio, Converter
                page = (Studio if name == 'Studio' else Converter)()
            elif name == 'Settings':
                page = Settings(self)
            else:
                from v3_updates import Updates
                page = Updates(self)
            self.pages[name] = page
            self.stack.addWidget(page)
            refresh_icons(self, page)
        return self.pages[name]

    def go(self,name):
        page = self.page(name)
        previous = self.title.text()
        self.title.setText(name)
        self.stack.setCurrentWidget(page)
        for n in {previous, name}:
            self.nav[n].setChecked(n == name)
            refresh_icon(self.nav[n], self.colors)

    def completed(self):
        if 'Library' in self.pages:
            self.pages['Library'].refresh()
        if self.tray and self.prefs.get('notify'):
            self.tray.showMessage('TuneLab','Download complete')

    def reuse(self,url):
        self.go('Download')
        self.home.reuse(url)

    def edit(self,path):
        self.player.stop()
        self.go('Studio')
        self.pages['Studio'].load_file(path)

    def stop_playback(self):
        self.home.cancel_preview()
        self.player.stop()
        if 'Studio' in self.pages:
            self.pages['Studio'].stop()

    def focus_source(self):
        self.go('Download')
        self.home.source.setFocus()
        self.home.source.selectAll()

    def focus_search(self):
        if self.title.text() == 'Library':
            self.pages['Library'].search.setFocus()
            return
        self.go('Download')
        self.home.search.setFocus()

    def keyPressEvent(self,event):
        if event.matches(QKeySequence.Paste) and not isinstance(
                QApplication.focusWidget(),(QLineEdit,QPlainTextEdit,QTextEdit,QAbstractSpinBox)):
            self.focus_source()
            self.home.paste()
            return
        super().keyPressEvent(event)

    def commands(self):
        dlg = QDialog(self)
        dlg.setWindowTitle('Commands')
        dlg.resize(380,340)
        col = box(dlg,14)
        field = QLineEdit(placeholderText='Search commands')
        items = QListWidget()
        col.addWidget(field)
        col.addWidget(items)
        commands = {name:lambda n=name:self.go(n) for name in PAGES}
        commands.update({'Paste links':lambda: (self.focus_source(),self.home.paste()),'Search for music':self.focus_search,
                         'Change save folder':self.home.choose_folder,'Stop playback':self.stop_playback})
        def filter_list(text):
            items.clear()
            items.addItems([key for key in commands if text.lower() in key.lower()])
            items.setCurrentRow(0)
        def choose():
            if items.currentItem():
                dlg.accept()
        field.textChanged.connect(filter_list)
        field.returnPressed.connect(choose)
        items.itemClicked.connect(choose)
        items.itemActivated.connect(choose)
        filter_list('')
        command = commands.get(items.currentItem().text()) if dlg.exec() and items.currentItem() else None
        dlg.deleteLater()
        if command:
            command()

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self,event):
        urls = event.mimeData().urls()
        paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
        if paths:
            if self.title.text()=='Studio' and len(paths)==1:
                self.edit(paths[0])
            else:
                self.go('Converter')
                self.pages['Converter'].add_paths([Path(p) for p in paths])
        else:
            self.reuse('\n'.join(u.toString() for u in urls))
        event.acceptProposedAction()

    def run_job(self,work,success,failure):
        def worker():
            try:
                value,callback = work(),success
            except Exception as exc:
                value,callback = str(exc),failure
            if not self.closing:
                self.finished.emit(callback,value)
        threading.Thread(target=worker,daemon=True).start()

    def deliver(self,fn,value):
        if not self.closing:
            fn(value)

    def closeEvent(self,event):
        if self.home.queue.busy() or any(getattr(self.pages.get(n),'busy',False) for n in ('Studio','Converter','Updates')):
            QMessageBox.information(self,'Work in progress','Complete or cancel the active task before closing TuneLab.')
            event.ignore()
            return
        self.closing = True
        self.stop_playback()
        self.home.queue.shutdown()
        event.accept()


def create_app():
    QDir.setSearchPaths('tunelab', [str(Path(__file__).parent / 'assets')])
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName('TuneLab')
    app.setStyle(QStyleFactory.create('Fusion'))
    return app


def run():
    app = create_app()
    window = Window()
    window.show()
    app.exec()
