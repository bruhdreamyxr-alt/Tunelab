"""Compact two-column transfer workspace."""
from pathlib import Path
from urllib.parse import urlsplit
import os
import time
from functools import lru_cache
import downloader as dl
from PySide6.QtCore import Qt, QUrl, QSize, QTimer, QPointF
from PySide6.QtGui import QDesktopServices, QPixmap, QTextLayout, QTextOption
from PySide6.QtWidgets import (QWidget, QPlainTextEdit, QApplication, QComboBox,
    QFileDialog, QListWidget, QListWidgetItem, QLineEdit, QSizePolicy, QButtonGroup,
    QMenu, QInputDialog, QMessageBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem)
from v3_design import box, card, label, button, icon, refresh_icon
from v3_library import _read_history
from v3_queue import QueuePanel


def is_link(text):
    try:
        url = urlsplit(text)
        return url.scheme in ('http', 'https') and bool(url.hostname) and not any(c.isspace() for c in text)
    except ValueError:
        return False


@lru_cache(maxsize=16)
def inspect_link(url):
    from yt_dlp import YoutubeDL
    with YoutubeDL(dict(quiet=True, no_warnings=True, noplaylist=True, playlistend=1,
                        retries=0, extractor_retries=0, socket_timeout=6, skip_download=True)) as ydl:
        data = ydl.extract_info(url, download=False) or {}
    details = [data.get('uploader') or data.get('extractor_key')]
    if data.get('duration'):
        m, s = divmod(int(data['duration']), 60)
        details.append(f'{m}:{s:02}')
    if data.get('height'):
        details.append(f"{data['height']}p")
    size = data.get('filesize') or data.get('filesize_approx')
    if size:
        details.append(f'≈ {size/1048576:.1f} MB source')
    art = None
    thumb = data.get('thumbnail') or ''
    if thumb.startswith('https://'):
        try:
            from urllib.request import urlopen
            with urlopen(thumb, timeout=4) as response:
                art = response.read(2_000_000)
        except OSError:
            pass
    return data.get('title') or urlsplit(url).hostname, '  ·  '.join(filter(None, details)), art


class TrackRows(QStyledItemDelegate):
    """Reserve a separate caption line and wrap the title to the viewport."""
    @staticmethod
    def title_layout(opt, width):
        layout = QTextLayout(opt.text, opt.font)
        options = QTextOption()
        options.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(options)
        layout.beginLayout()
        height = 0
        while (line := layout.createLine()).isValid():
            line.setLineWidth(width)
            line.setPosition(QPointF(0, height))
            height += line.height()
        layout.endLayout()
        return layout

    def sizeHint(self, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt,index)
        view = self.parent()
        width = max(100, view.viewport().width() - 2 * view.spacing() - 48)
        height = self.title_layout(opt, width).boundingRect().toAlignedRect().height()
        return QSize(width+48, height+30)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt,index)
        painter.save()
        painter.setClipRect(opt.rect)
        if opt.state & (QStyle.State_MouseOver | QStyle.State_Selected):
            tint = opt.palette.highlight().color()
            tint.setAlpha(24)
            painter.setBrush(tint)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(opt.rect,7,7)
        rect = opt.rect.adjusted(40,5,-8,-21)
        opt.icon.paint(painter,opt.rect.left()+8,opt.rect.center().y()-10,20,20)
        painter.setPen(opt.palette.text().color())
        self.title_layout(opt, max(1, rect.width())).draw(painter, QPointF(rect.topLeft()))
        font = opt.font
        font.setPixelSize(11)
        font.setWeight(font.Weight.Normal)
        painter.setFont(font)
        painter.setPen(opt.palette.placeholderText().color())
        caption = opt.rect.adjusted(40, 0, -6, -4)
        text = painter.fontMetrics().elidedText(index.data(Qt.UserRole+1), Qt.ElideRight, caption.width())
        painter.drawText(caption, Qt.AlignBottom, text)
        painter.restore()


class Home(QWidget):
    def __init__(self, window):
        super().__init__()
        self.win = window
        self.prefs = window.prefs
        self.folder = self.prefs.get('save_folder') or dl.get_download_folder()
        self.preview_id = 0
        self.stream_id = None
        self.search_id = 0
        self.pending_query = None
        layout = box(self, gap=14, horizontal=True)
        column = box(gap=12)
        layout.addLayout(column, 6)
        form, left = card(16, 7)
        column.addWidget(form, 5)
        header = box(horizontal=True)
        header.addWidget(label('Paste your links', 'heading'), 1)
        header.addWidget(button('Paste', self.paste, 'ghost', 'Paste'))
        left.addLayout(header)
        self.source = QPlainTextEdit(placeholderText='https://…    ·    One link per line')
        self.source.setAccessibleName('Paste your links')
        self.source.setTabChangesFocus(True)
        self.source.setFixedHeight(54)
        left.addWidget(self.source)
        meta = box(horizontal=True)
        self.art = label('')
        self.art.hide()
        meta.addWidget(self.art)
        captions = box(gap=2)
        meta.addLayout(captions, 1)
        captions.addStretch()
        self.track_title = label('', 'trackTitle')
        self.track_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.track_title.hide()
        captions.addWidget(self.track_title)
        self.note = label('You can also search for a track in Discover.', 'muted')
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        captions.addWidget(self.note)
        captions.addStretch()
        left.addLayout(meta, 1)
        previews = box(horizontal=True)
        for video, text in enumerate(('Preview audio','Preview video')):
            previews.addWidget(button(text, lambda v=video: self.preview(bool(v)), 'ghost','Play'), 1)
        left.addLayout(previews)
        settings, left = card(16, 8)
        column.addWidget(settings, 6)
        options = box(horizontal=True)
        options.addWidget(label('Download options', 'heading'),1)
        self.presets = button('Presets', self.show_presets, 'ghost','Settings')
        options.addWidget(self.presets)
        left.addLayout(options)
        modes = box(horizontal=True)
        self.group = QButtonGroup(self)
        for i, text in enumerate(('Audio','Video')):
            mode = button(text, self.mode_changed, symbol=text)
            mode.setCheckable(True)
            self.group.addButton(mode, i)
            mode.setChecked(i == 0)
            mode.setMinimumHeight(36)
            modes.addWidget(mode, 1)
        left.addLayout(modes)
        q = box(horizontal=True)
        quality_label = label('Quality')
        quality_label.setFixedWidth(64)
        q.addWidget(quality_label)
        self.quality = QComboBox()
        self.quality.setAccessibleName('Quality')
        self.quality.setMinimumWidth(180)
        self.quality.activated.connect(self.remember)
        q.addWidget(self.quality, 1)
        left.addLayout(q)
        destination = box(horizontal=True)
        folder_label = label('Save to')
        folder_label.setFixedWidth(64)
        destination.addWidget(folder_label)
        self.destination = button('', self.choose_folder, symbol='Folder')
        self.destination.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        destination.addWidget(self.destination, 1)
        destination.addWidget(button('Open', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder)), 'ghost'))
        left.addLayout(destination)
        self.update_folder()
        actions = box(horizontal=True)
        for start, title, symbol in ((True, 'Start download', 'Download'), (False, 'Add to queue', 'Add')):
            b = button(title, lambda s=start: self.submit(s), 'primary' if start else '', symbol)
            b.setMinimumHeight(40)
            actions.addWidget(b, 1)
        left.addLayout(actions)
        rail = box(gap=12)
        layout.addLayout(rail, 5)
        self.queue = QueuePanel()
        rail.addWidget(self.queue, 4)
        discovery, discover = card(14, 7)
        row = box(horizontal=True)
        row.addWidget(label('Discover', 'heading'), 1)
        self.provider = QComboBox()
        self.provider.setAccessibleName('Search provider')
        self.provider.addItems(['YouTube','SoundCloud'])
        row.addWidget(self.provider)
        discover.addLayout(row)
        self.search = QLineEdit(placeholderText='Search by title or artist')
        self.search.setClearButtonEnabled(True)
        discover.addWidget(self.search)
        rail.addWidget(discovery)
        recent, lower = card(14, 5)
        row = box(horizontal=True)
        self.recent_heading = label('Recently downloaded','heading')
        row.addWidget(self.recent_heading, 1)
        self.more = button('Library', self.more_clicked, 'ghost', 'Arrow')
        row.addWidget(self.more)
        lower.addLayout(row)
        self.tracks = QListWidget()
        self.tracks.setIconSize(QSize(21,21))
        self.tracks.setWordWrap(True)
        self.tracks.setItemDelegate(TrackRows(self.tracks))
        self.tracks.setMouseTracking(True)
        self.tracks.setResizeMode(QListWidget.Adjust)
        self.tracks.setCursor(Qt.PointingHandCursor)
        self.tracks.setTextElideMode(Qt.ElideNone)
        self.tracks.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tracks.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.tracks.setSpacing(2)
        self.tracks.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.tracks.itemClicked.connect(self.load_row)
        self.tracks.itemActivated.connect(self.load_row)
        lower.addWidget(self.tracks, 1)
        self.empty = label('', 'muted')
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        lower.addWidget(self.empty, 1)
        rail.addWidget(recent, 5)
        self.mode_changed()
        self.group.idClicked.connect(lambda _: self.refresh_modes())
        self.recolor()
        self.lookup = QTimer(self, singleShot=True, interval=650)
        self.lookup.timeout.connect(self.inspect)
        self.source.textChanged.connect(self.changed)
        self.delay = QTimer(self, singleShot=True, interval=450)
        self.delay.timeout.connect(self.find)
        self.search.textChanged.connect(self.query_changed)
        self.provider.currentIndexChanged.connect(self.query_changed)
        self.search.returnPressed.connect(self.find)
        self.queue.completed.connect(self.refresh)
        self.refresh()

    def recolor(self):
        self.queue.empty_icon.setPixmap(icon('Download',self.win.colors[2],26).pixmap(26,26))
        self.refresh_modes()
        for row in range(self.tracks.count()):
            item = self.tracks.item(row)
            item.setIcon(icon(item.data(Qt.UserRole+2), self.win.colors[2]))

    def refresh_modes(self):
        for b in self.group.buttons():
            refresh_icon(b, self.win.colors)

    def mode_changed(self):
        self.quality.clear()
        if self.group.checkedId():
            self.key = 'max_video_resolution'
            for value in dl.VIDEO_RESOLUTION_OPTIONS:
                self.quality.addItem(value, value)
        else:
            self.key = 'audio_format'
            for key, info in dl.AUDIO_FORMATS.items():
                self.quality.addItem(info['label'], key)
        self.quality.setCurrentIndex(max(0, self.quality.findData(self.prefs.get(self.key, ''))))

    def remember(self):
        self.win.save(self.key, self.quality.currentData())

    def show_presets(self):
        saved = self.prefs.get('presets', {})
        menu = QMenu(self)
        for name, preset in saved.items():
            menu.addAction(name, lambda checked=False,p=preset:self.apply_preset(p))
        if saved:
            remove = menu.addMenu('Remove preset')
            for name in saved:
                remove.addAction(name,lambda checked=False,n=name:self.win.save(
                    'presets',{k:v for k,v in saved.items() if k != n}))
            menu.addSeparator()
        add = menu.addAction('Save current options…')
        save = menu.exec(self.presets.mapToGlobal(self.presets.rect().bottomLeft())) == add
        menu.deleteLater()
        if save:
            name, ok = QInputDialog.getText(self,'Save preset','Name for this format, quality and folder')
            if ok and name.strip():
                self.win.save('presets', {**saved,name.strip():[self.group.checkedId(),self.quality.currentData(),self.folder]})

    def apply_preset(self,preset):
        mode, quality, folder = preset
        if not os.path.isdir(folder):
            QMessageBox.warning(self,'Preset unavailable','The saved folder is unavailable.')
            return
        self.group.button(mode).click()
        self.quality.setCurrentIndex(max(0,self.quality.findData(quality)))
        self.remember()
        self.folder = folder
        self.win.save('save_folder',folder)
        self.update_folder()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Download destination', self.folder)
        if folder:
            self.folder = folder
            self.update_folder()
            self.win.save('save_folder', folder)

    def update_folder(self):
        name = Path(self.folder).name or self.folder
        self.destination.setText(self.destination.fontMetrics().elidedText(name, Qt.ElideMiddle, 115))
        self.destination.setToolTip(self.folder)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.track_title.isHidden():
            self.format_track()

    def format_track(self):
        name, detail = self.metadata
        width = max(100, self.source.width() - (88 if not self.art.isHidden() else 0))
        metrics = self.track_title.fontMetrics()
        first = metrics.elidedText(name, Qt.ElideRight, width)
        if first != name:
            cut = first.rfind(' ')
            if cut <= 0:
                cut = len(first)-1
            first = name[:cut] + '\n' + metrics.elidedText(name[cut:].strip(), Qt.ElideRight, width)
        self.track_title.setText(first)
        if self.note.text() == self.caption:
            self.caption = self.note.fontMetrics().elidedText(detail, Qt.ElideLeft, width)
            self.note.setText(self.caption)

    def show_track(self, name, detail, art):
        if art:
            pix = QPixmap()
            if pix.loadFromData(art):
                self.art.setPixmap(pix.scaled(80,50,Qt.KeepAspectRatio,Qt.SmoothTransformation))
                self.art.show()
        self.metadata = name, detail
        self.caption = self.note.text()
        self.track_title.setToolTip(name)
        self.track_title.show()
        self.note.setToolTip(detail)
        self.format_track()

    def paste(self):
        self.source.insertPlainText(QApplication.clipboard().text())
        self.source.setFocus()

    def links(self):
        return [s.strip() for s in self.source.toPlainText().splitlines() if s.strip()]

    def changed(self):
        self.preview_id += 1
        self.lookup.stop()
        self.art.hide()
        self.track_title.hide()
        self.note.setToolTip('')
        urls = self.links()
        if len(urls) == 1 and is_link(urls[0]):
            self.note.setText(urlsplit(urls[0]).hostname)
            if self.prefs.get('inspect_links', True):
                self.lookup.start()
        elif urls:
            self.note.setText(f'{len(urls)} links' if all(map(is_link, urls)) else 'Enter a web link or press Ctrl+Enter to search.')
        else:
            self.note.setText('You can also search for a track in Discover.')

    def inspect(self):
        links = self.links()
        if not self.prefs.get('inspect_links', True) or len(links) != 1 or not is_link(links[0]):
            return
        url = links[0]
        request = self.preview_id
        def show(result):
            if self.preview_id != request or not self.prefs.get('inspect_links', True):
                return
            self.show_track(*result)
        self.win.run_job(lambda: inspect_link(url), show, lambda _: None)

    def submit(self, start=True):
        self.preview_id += 1
        if getattr(self.win.pages.get('Updates'),'busy',False):
            self.note.setText('Wait for the current update to finish.')
            return
        urls = self.links()
        if len(urls) == 1 and not is_link(urls[0]) and '://' not in urls[0]:
            self.search.setText(urls[0])
            self.search.setFocus()
            return
        if not urls or not all(map(is_link, urls)):
            self.note.setText('Paste one HTTP or HTTPS link per line.')
            self.source.setFocus()
            return
        if not os.path.isdir(self.folder):
            self.choose_folder()
            if not os.path.isdir(self.folder):
                return
        n = self.queue.enqueue(urls, bool(self.group.checkedId()), self.quality.currentData(), self.folder, start)
        self.lookup.stop()
        if n is None:
            self.note.setText('Queue unavailable. Check the queue panel.')
            return
        self.note.setText(f'Added {n} to the queue.' if n else 'Already queued. Select Retry for failed jobs.')

    def preview(self, video):
        urls = self.links()
        if not urls or not is_link(urls[0]):
            self.note.setText('Paste a link to preview it.')
            return
        self.lookup.stop()
        self.preview_id += 1
        self.stream_id = request = self.preview_id
        self.note.setText('Preparing preview…')
        def ready(stream):
            if request == self.preview_id and self.isVisible():
                self.stream_id = None
                self.note.setText('Preview ready')
                self.win.player.stream(stream, video)

        def failed(_):
            if request == self.preview_id:
                self.stream_id = None
                self.note.setText('Preview unavailable for this link.')

        self.win.run_job(lambda: dl.resolve_preview_stream(urls[0], audio_only=not video), ready, failed)

    def cancel_preview(self):
        if self.stream_id == self.preview_id:
            self.preview_id += 1
            self.note.setText('Preview cancelled')
        self.stream_id = None

    def hideEvent(self, event):
        self.cancel_preview()
        super().hideEvent(event)

    def more_clicked(self):
        if self.search.text().strip():
            self.search.clear()
        else:
            self.win.go('Library')

    def reuse(self, url):
        self.search.clear()
        self.source.setPlainText(url)
        self.source.setFocus()

    def load_row(self, item):
        url = item.data(Qt.UserRole)
        if url:
            self.reuse(url)
        else:
            self.note.setText('No source link was saved for this file.')

    def refresh(self):
        self.history = [e for e in _read_history() if e.get('status','done') in ('done','completed','success')]
        if not self.search.text().strip():
            self.show_tracks(self.history[:100], 'Your completed downloads will appear here.')

    def show_tracks(self, entries, message):
        self.tracks.clear()
        self.tracks.setVisible(bool(entries))
        self.empty.setVisible(not entries)
        self.empty.setText(message)
        for e in entries:
            name = e.get('title') or Path(e.get('filepath') or '').stem or e['url']
            kind = 'Video' if e.get('is_video') else 'Audio'
            item = QListWidgetItem(icon(kind, self.win.colors[2]), name)
            font = item.font()
            font.setWeight(font.Weight.DemiBold)
            item.setFont(font)
            item.setData(Qt.UserRole, e.get('url'))
            caption = str(e.get('uploader') or e.get('artist') or kind)
            if e.get('completed_at'):
                try:
                    caption += time.strftime('   ·   %b %d',time.localtime(float(e['completed_at'])))
                except (TypeError,ValueError,OverflowError,OSError):
                    pass
            item.setData(Qt.UserRole+1, caption)
            item.setData(Qt.UserRole+2, kind)
            item.setToolTip(f'{name}\n{caption}\nClick or press Enter to load link')
            self.tracks.addItem(item)

    def query_changed(self):
        self.delay.stop()
        self.search_id += 1
        self.pending_query = None
        query = self.search.text().strip()
        self.recent_heading.setText('Search results' if query else 'Recently downloaded')
        self.more.setText('Back' if query else 'Library')
        if query:
            self.show_tracks([], 'Searching…')
            self.delay.start()
        else:
            self.show_tracks(self.history[:100], 'Your completed downloads will appear here.')

    def find(self):
        self.delay.stop()
        q = self.search.text().strip()
        provider = self.provider.currentText().lower()
        if not q or self.pending_query == (q, provider):
            return
        request = self.search_id
        self.pending_query = (q, provider)

        def finish(rows, message):
            if request == self.search_id:
                self.pending_query = None
                self.show_tracks(rows, message)

        self.win.run_job(lambda: dl.search_tracks(q, 8, provider),
            lambda rows: finish(rows, 'No matches found.'),
            lambda _: finish([], 'Search unavailable. Try pasting a link.'))
