"""TuneLab's local media browser and on-demand transport."""
import json
import os
import stat
import time
import zlib
from collections import Counter, OrderedDict
from functools import cache
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import Qt, Signal, QSettings, QUrl, QMimeData, QSize, QRect, QThreadPool, QRunnable, QObject
from PySide6.QtGui import QDesktopServices, QPixmap, QImage, QColor, QPainter, QPainterPath, QLinearGradient
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QLineEdit, QMenu, QMessageBox, QPushButton, QSizePolicy, QSlider,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QListView, QStyledItemDelegate, QStyle,
)

import library_db
import download_queue
from v3_design import icon, label

_VIDEO = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".wmv", ".mpg", ".mpeg", ".3gp", ".ts"}
_MEDIA = _VIDEO | {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}


def _index_folder(path):
    """Index a legacy download folder once per refresh. None marks an ambiguous match."""
    titles, ids = {}, {}
    try:
        with os.scandir(path) as files:
            for file in files:
                media = Path(file.path)
                if media.suffix.lower() not in _MEDIA or not file.is_file():
                    continue
                stem = media.stem
                for key in {media.name.casefold(), stem.casefold()}:
                    titles[key] = None if key in titles else str(media)
                if stem.endswith("]"):
                    _, bracket, suffix = stem.rpartition("[")
                    key = suffix[:-1]
                    if bracket and key:
                        ids[key] = None if key in ids else str(media)
    except OSError:
        return {}, {}
    return titles, ids


def _file_mode(path):
    try:
        return os.stat(path).st_mode
    except (OSError, ValueError):
        return 0


def _path_key(path):
    return os.path.normcase(os.path.abspath(path))


def _resolve(entry, folders, group, mode=_file_mode):
    """Resolve old folder-only records without claiming an unrelated newest file."""
    original = str(entry.get("filepath") or "")
    path = original
    if group.get("source") == [original, entry.get("completed_at")]:
        path = group.get("file") or path
    if path and (path in folders or stat.S_ISDIR(mode(_path_key(path)))):
        if path not in folders:
            folders[path] = _index_folder(path)
        titles, ids = folders[path]
        title = str(entry.get("title") or "").strip().casefold()
        try:
            url = urlsplit(entry["url"])
            video_id = parse_qs(url.query).get("v", [""])[0] or url.path.rstrip("/").split("/")[-1]
        except ValueError:
            video_id = ""
        # A duplicate ID must not fall back to a less reliable title match.
        path = ids.get(video_id, titles.get(title)) or path
    result = dict(entry, filepath=path)
    suffix = Path(path).suffix.lower()
    if suffix in _MEDIA:
        result["is_video"] = suffix in _VIDEO
    return result


def _button(text, callback=None, name=""):
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setCursor(Qt.PointingHandCursor)
    if callback:
        widget.clicked.connect(callback)
    return widget


def _label(text, name="muted"):
    return label(text, name)


def _title(entry):
    return entry.get("title") or Path(entry.get("filepath") or "").stem or entry["url"]


def _key(entry):
    return entry.get("media_key") or entry.get("url")


class _CoverSignal(QObject):
    ready = Signal(str, QImage)


class _ReadCover(QRunnable):
    def __init__(self, path, result):
        super().__init__()
        self.path, self.result = path, result

    def run(self):
        image = QImage()
        try:
            from mutagen import File
            media = File(self.path)
            pictures = getattr(media, "pictures", [])
            tags = getattr(media, "tags", None)
            if not pictures and hasattr(tags, "getall"):
                pictures = tags.getall("APIC")
            covers = [p.data for p in pictures if p.type == 3] or [p.data for p in pictures]
            if not covers and tags:
                covers = tags.get("covr", [])
            if covers and len(covers[0]) <= 16_000_000:
                source = QImage.fromData(bytes(covers[0]))
                if not source.isNull():
                    size = min(source.width(), source.height())
                    square = source.copy((source.width()-size)//2, (source.height()-size)//2, size, size)
                    image = square.scaled(224, 224, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        except Exception:
            pass  # Unsupported or unreadable files keep the generated tile.
        try:
            self.result.ready.emit(self.path, image)
        except RuntimeError:
            pass  # The window closed during the read.


class _Tiles(QStyledItemDelegate):
    def __init__(self, grid):
        super().__init__(grid)
        self.grid = grid
        self.covers = OrderedDict()
        self.pending = set()
        self.symbols = {video: icon("Video" if video else "Audio", "#ffffff", 21)
                        for video in (False, True)}
        self.results = _CoverSignal(self)
        self.results.ready.connect(self.loaded)

    def loaded(self, path, image):
        self.pending.discard(path)
        self.covers[path] = image
        if len(self.covers) > 120:
            self.covers.popitem(last=False)
        self.grid.viewport().update()

    def sizeHint(self, option, index):
        return QSize(134, 162)

    def paint(self, painter, option, index):
        entry = index.data(Qt.UserRole)
        if not entry:
            return
        path = entry["filepath"]
        kind = index.siblingAtColumn(1).data()
        favorite = index.siblingAtColumn(3).data() == "★"
        colors = getattr(self.grid.window(), "colors", None)
        fg, muted, accent = colors[:3] if colors else ["#eeeeee", "#aaaaaa", "#bef264"]
        cover = self.covers.get(path)
        if cover is not None:
            self.covers.move_to_end(path)
        elif kind != "Missing" and path not in self.pending and len(self.pending) < 6:
            self.pending.add(path)
            QThreadPool.globalInstance().start(_ReadCover(path, self.results))

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = option.rect.adjusted(3, 3, -3, -3)
        selected = option.state & QStyle.State_Selected
        if selected or option.state & QStyle.State_MouseOver:
            tint = QColor(accent)
            tint.setAlpha(42 if selected else 19)
            painter.setBrush(tint)
            painter.setPen(QColor(accent) if selected else Qt.NoPen)
            painter.drawRoundedRect(rect, 9, 9)
        art = QRect(rect.center().x() - 54, rect.top()+7, 108, 108)
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(art, 7, 7)
        painter.setClipPath(clip)
        if cover is not None and not cover.isNull():
            painter.drawImage(art, cover)
        else:
            hue = zlib.crc32(_title(entry).encode("utf-8", "replace")) % 360
            gradient = QLinearGradient(art.topLeft(), art.bottomRight())
            gradient.setColorAt(0, QColor.fromHsv(hue, 142, 153))
            gradient.setColorAt(1, QColor.fromHsv((hue+54)%360, 164, 56))
            painter.fillRect(art, gradient)
            painter.setPen(QColor(255, 255, 255, 42))
            painter.setBrush(Qt.NoBrush)
            for r in (25, 32, 39, 46, 53, 60, 67):
                painter.drawEllipse(art.center(), r, r)
            self.symbols[bool(entry.get("is_video"))].paint(painter, art.adjusted(35, 35, -35, -35))
        painter.restore()
        painter.setPen(QColor(fg))
        text = option.fontMetrics.elidedText(_title(entry), Qt.ElideRight, rect.width()-10)
        painter.drawText(rect.adjusted(4, 116, -4, -20), Qt.AlignCenter, text)
        painter.setPen(QColor(accent if favorite else muted))
        painter.drawText(rect.adjusted(4, 135, -4, -2), Qt.AlignCenter, ("★  " if favorite else "") + kind)
        painter.restore()


def _read_history(*, recent=False):
    history = download_queue._read_json_file(download_queue.HISTORY_FILE)
    history = [e for e in history if isinstance(e, dict) and isinstance(e.get("url"), str)
               and e["url"].strip()] if isinstance(history, list) else []
    library_db.ensure_migrated(history)
    records = library_db.entries(limit=100, completed_only=True) if recent else library_db.entries()
    rows = history if records is None else records
    if recent and records is None:
        rows = [e for e in history if library_db.completed(e)][:100]
    # One damaged legacy field must not take down Download and Library at startup.
    for entry in rows:
        for field in ("title", "filepath", "media_key"):
            if field in entry and not isinstance(entry[field], str):
                entry.pop(field)
    return rows


class _Files(QTreeWidget):
    def mimeData(self, items):
        data = QMimeData()
        paths = [item.data(0, Qt.UserRole).get("filepath") for item in items]
        data.setUrls([QUrl.fromLocalFile(p) for p in paths if p and os.path.isfile(p)])
        return data

    def supportedDropActions(self):
        return Qt.CopyAction


class Library(QWidget):
    playRequested = Signal(str)
    reuseRequested = Signal(str)
    editRequested = Signal(str)
    historyChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = QSettings(library_db.db_path() + ".ini", QSettings.IniFormat)
        try:
            groups = json.loads(self.settings.value("groups", "{}"))
            self.groups = {key: item for key, item in groups.items() if isinstance(item, dict)
                           and isinstance(item.get("collections", []), list)
                           and all(isinstance(name, str) for name in item.get("collections", []))
                           and isinstance(item.get("file", ""), str)} if isinstance(groups, dict) else {}
        except (TypeError, ValueError):
            self.groups = {}
        self.records = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by title, file or link")
        self.search.setClearButtonEnabled(True)
        toolbar.addWidget(self.search, 1)
        self.filter = QComboBox()
        self.filter.addItems(["All media", "Favorites", "Audio", "Video", "Missing", "Shared files"])
        self.filter.setToolTip("Shared files shows links pointing to the same local file")
        self.filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.filter.setMinimumContentsLength(14)
        for name in sorted(set(g for item in self.groups.values() for g in item.get("collections", []))):
            self.filter.addItem(name, name)
        toolbar.addWidget(self.filter)
        self.sort = QComboBox()
        self.sort.addItems(["Newest first", "Oldest first", "Title A–Z"])
        toolbar.addWidget(self.sort)
        self.toggle_view = _button("Grid", self._toggle_view)
        self.toggle_view.setCheckable(True)
        self.toggle_view.setChecked(self.settings.value("grid", False, type=bool))
        self.toggle_view.setToolTip("Toggle artwork grid")
        toolbar.addWidget(self.toggle_view)
        toolbar.addWidget(_button("Refresh", self.refresh, "ghost"))

        card = QFrame()
        card.setObjectName("card")
        layout.addWidget(card, 1)
        body = QVBoxLayout(card)
        body.setContentsMargins(14, 12, 14, 12)
        body.setSpacing(10)
        top = QHBoxLayout()
        self.count = _label("", "heading")
        top.addWidget(self.count)
        top.addStretch()
        self.clear_missing = _button("Clear missing", self._clear_missing, "ghost")
        self.clear_missing.setToolTip("Remove missing entries in the current results. Files stay on disk.")
        self.remove = _button("Remove", self._remove_selected)
        self.remove.setToolTip("Remove the selected entry from Library and Recently downloaded")
        top.addWidget(self.clear_missing)
        top.addWidget(self.remove)
        body.addLayout(top)
        self.files = _Files()
        self.files.setToolTip("Double-click to play   ·   Drag files to export")
        self.files.setRootIsDecorated(False)
        self.files.setUniformRowHeights(True)
        self.files.setDragDropMode(QAbstractItemView.DragOnly)
        self.files.setDefaultDropAction(Qt.CopyAction)
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.files.setHeaderLabels(["Title", "Format", "Added", ""])
        header = self.files.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, width in ((1, 88), (2, 110), (3, 38)):
            header.setSectionResizeMode(col, QHeaderView.Fixed)
            header.resizeSection(col, width)
        self.files.setStyleSheet("QTreeWidget::item {height: 38px; padding: 0 4px;}")
        body.addWidget(self.files, 1)
        self.grid = QListView()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setMovement(QListView.Static)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setUniformItemSizes(True)
        self.grid.setMouseTracking(True)
        self.grid.setDragDropMode(QAbstractItemView.DragOnly)
        self.grid.setDefaultDropAction(Qt.CopyAction)
        self.grid.setModel(self.files.model())
        self.grid.setSelectionModel(self.files.selectionModel())
        self.tiles = _Tiles(self.grid)
        self.grid.setItemDelegate(self.tiles)
        self.grid.activated.connect(lambda _: self._play())
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._context)
        body.addWidget(self.grid, 1)
        self.empty = _label("")
        self.empty.setAlignment(Qt.AlignCenter)
        body.addWidget(self.empty, 1)
        self.actions = QWidget()
        actions = QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        self.play = _button("Play", self._play, "primary")
        self.play.setProperty("symbol", "Play")
        self.reuse = _button("Reuse link", lambda: self.reuseRequested.emit(self.current()["url"]))
        self.folder = _button("Open folder", self._folder)
        self.folder.setProperty("symbol", "Folder")
        self.tags = _button("Edit tags", self._edit)
        self.collect = _button("Collections ▾", self._collections)
        self.favorite = _button("☆ Favorite", self._favorite)
        for button in (self.play, self.reuse, self.folder, self.tags, self.collect, self.favorite):
            actions.addWidget(button)
        body.addWidget(self.actions)
        self.files.currentItemChanged.connect(self._selection)
        self.files.itemActivated.connect(self._play)
        self.files.itemClicked.connect(self._clicked)
        self.files.setContextMenuPolicy(Qt.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self._context)
        self.search.textChanged.connect(self._render)
        self.filter.currentIndexChanged.connect(self._render)
        self.sort.currentIndexChanged.connect(self._render)
        self.refresh()

    def current(self):
        item = self.files.currentItem()
        return item.data(0, Qt.UserRole) if item else {}

    def _toggle_view(self):
        self.settings.setValue("grid", self.toggle_view.isChecked())
        has_items = self.files.topLevelItemCount() > 0
        self.files.setVisible(has_items and not self.toggle_view.isChecked())
        self.grid.setVisible(has_items and self.toggle_view.isChecked())

    def refresh(self):
        history = _read_history()
        self.sources = {_key(e): [str(e.get("filepath") or ""), e.get("completed_at")] for e in history}
        folders = {}
        # One stat per distinct path for both directory resolution and file
        # availability. A fresh cache on each refresh catches reconnected drives.
        mode = cache(_file_mode)
        self.records = [_resolve(e, folders, self.groups.get(_key(e), {}), mode) for e in history]
        self.paths = {_key(e): _path_key(e["filepath"])
                      for e in self.records if e.get("filepath")}
        self.shared = Counter(self.paths.values())
        self.available = {p for p in self.shared if stat.S_ISREG(mode(p))}
        self._render()

    def _matches(self, entry, query):
        url = entry["url"]
        if query and query not in f"{_title(entry)} {entry.get('artist') or ''} {url} {entry.get('filepath') or ''}".casefold():
            return False
        path = self.paths.get(_key(entry))
        group = self.groups.get(_key(entry), {})
        match self.filter.currentIndex():
            case 0: return True
            case 1: return group.get("favorite")
            case 2: return not entry.get("is_video")
            case 3: return entry.get("is_video")
            case 4: return path not in self.available
            case 5: return self.shared[path] > 1
            case _: return self.filter.currentData() in group.get("collections", [])

    def _accent(self):
        colors = getattr(self.window(), "colors", None)
        return colors[2] if colors else self.palette().text().color().name()

    def _render(self):
        selected = _key(self.current())
        query = self.search.text().strip().casefold()
        records = [e for e in self.records if self._matches(e, query)]
        if self.sort.currentIndex() == 1:
            records.reverse()
        elif self.sort.currentIndex() == 2:
            records.sort(key=lambda e: _title(e).casefold())
        self.count.setText(f"{len(records)} item" + ("" if len(records) == 1 else "s"))
        self.missing = [e for e in records if self.paths.get(_key(e)) not in self.available]
        self.clear_missing.setText(f"Clear missing ({len(self.missing)})" if self.missing else "Clear missing")
        self.clear_missing.setEnabled(bool(self.missing))
        self.remove.setEnabled(bool(records))
        self.empty.setText("No matching downloads" if self.records else "Your finished downloads will appear here.")
        self.empty.setVisible(not records)
        self.files.setVisible(bool(records) and not self.toggle_view.isChecked())
        self.grid.setVisible(bool(records) and self.toggle_view.isChecked())
        self.actions.setVisible(bool(records))
        self.files.setUpdatesEnabled(False)
        try:
            self.files.clear()
            self._rendered_accent = self._accent()
            symbols = {video: icon("Video" if video else "Audio", self._rendered_accent, 16) for video in (False, True)}
            active = None
            items = []
            for entry in records:
                key = _key(entry)
                path = self.paths.get(key)
                kind = Path(path).suffix[1:].upper() if path in self.available else "Missing"
                try:
                    added = time.strftime("%b %d, %Y", time.localtime(float(entry["completed_at"]))) if entry.get("completed_at") else "—"
                except (TypeError, ValueError, OSError, OverflowError):
                    added = "—"
                star = "★" if self.groups.get(key, {}).get("favorite") else "☆"
                item = QTreeWidgetItem([_title(entry), kind, added, star])
                item.setIcon(0, symbols[bool(entry.get("is_video"))])
                item.setData(0, Qt.UserRole, entry)
                item.setToolTip(0, f"{_title(entry)}\n{entry.get('filepath') or entry['url']}")
                item.setToolTip(3, "Toggle favorite")
                items.append(item)
                if key == selected:
                    active = item
            self.files.addTopLevelItems(items)
            self.files.setCurrentItem(active or self.files.topLevelItem(0))
        finally:
            self.files.setUpdatesEnabled(True)

    def _selection(self):
        entry = self.current()
        path = entry.get("filepath")
        playable = bool(path and os.path.isfile(path))
        self.play.setEnabled(bool(entry))
        self.play.setText("Play" if playable else "Locate")
        self.play.setProperty("symbol", "Play" if playable else "Folder")
        colors = getattr(self.window(), "colors", None)
        if colors:
            self.play.setIcon(icon(self.play.property("symbol"), colors[3]))
        self.tags.setEnabled(playable and not entry.get("is_video"))
        self.folder.setEnabled(bool(path and (os.path.isdir(path) or os.path.isdir(os.path.dirname(path)))))
        favorite = self.groups.get(_key(entry), {}).get("favorite")
        self.favorite.setText("★ Favorited" if favorite else "☆ Favorite")

    def showEvent(self, event):
        super().showEvent(event)
        # Both views share the model. Returning to this page only needs to
        # rebuild its icons if the theme changed while it was hidden.
        if self._rendered_accent != self._accent():
            self._render()
        else:
            self._selection()

    def _play(self, item=None, column=0):
        entry = self.current()
        if column == 3 or not entry:
            return
        path = entry["filepath"]
        if path and os.path.isfile(path):
            self.playRequested.emit(path)
            return
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        extensions = " ".join("*" + ext for ext in sorted(_MEDIA))
        source = self.sources[_key(entry)]
        filename, _ = QFileDialog.getOpenFileName(
            self, "Locate " + _title(entry), folder if os.path.isdir(folder) else "",
            f"Media files ({extensions})")
        if not filename:
            return
        if not os.path.isfile(filename) or Path(filename).suffix.lower() not in _MEDIA:
            QMessageBox.warning(self, "Locate", "Choose an existing audio or video file.")
            return
        self.groups.setdefault(_key(entry), {}).update(file=filename, source=source)
        self._persist()
        self.refresh()

    def _clicked(self, item, column):
        if column == 3:
            self._favorite()

    def _context(self, point):
        view = self.grid if self.toggle_view.isChecked() else self.files
        item = self.files.itemFromIndex(view.indexAt(point))
        if not item:
            return
        self.files.setCurrentItem(item)
        menu = QMenu(self)
        edit = menu.addAction("Open in Studio")
        edit.setEnabled(self.tags.isEnabled())
        for button in (self.play, self.reuse, self.folder, self.tags, self.favorite):
            action = menu.addAction(button.text())
            action.setEnabled(button.isEnabled())
            action.triggered.connect(button.click)
        menu.addSeparator()
        menu.addAction("Remove from Library…").triggered.connect(self.remove.click)
        if menu.exec(view.viewport().mapToGlobal(point)) == edit:
            self.editRequested.emit(self.current()["filepath"])
        menu.deleteLater()

    def _remove_selected(self):
        entry = self.current()
        if entry:
            self._confirm_removal([entry], missing_only=False)

    def _clear_missing(self):
        self.refresh()
        if self.missing:
            self._confirm_removal(self.missing, missing_only=True)

    def _confirm_removal(self, entries, missing_only):
        sources = {_key(e): self.sources[_key(e)] for e in entries}
        dialog = QMessageBox(self)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setWindowTitle("Clear missing" if missing_only else "Remove from Library")
        if missing_only:
            noun = "entry" if len(entries) == 1 else "entries"
            dialog.setText(f"Remove {len(entries)} missing {noun} from the current results?")
        else:
            dialog.setText(f"Remove “{_title(entries[0])}” from the library?")
        dialog.setInformativeText("Recently downloaded will update too. No files will be deleted.")
        cancel = dialog.addButton(QMessageBox.Cancel)
        confirm = dialog.addButton("Clear missing" if missing_only else "Remove", QMessageBox.DestructiveRole)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        accepted = dialog.clickedButton() == confirm
        dialog.deleteLater()
        if not accepted:
            return
        if missing_only:
            # A drive may have reconnected while the dialog was open.
            self.refresh()
            sources = {key: sources[key] for key in map(_key, self.missing) if key in sources}
        try:
            removed = library_db.remove_entries(sources)
        except Exception as exc:
            QMessageBox.warning(self, "Library", f"Could not update download history.\n{exc}")
            return
        for key in removed:
            self.groups.pop(key, None)
        self.refresh()
        if removed:
            self._persist()
            self.historyChanged.emit()
        elif sources:
            QMessageBox.information(self, "Library", "The library changed. Refresh and try again.")

    def _folder(self):
        path = self.current()["filepath"]
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
            QMessageBox.warning(self, "Open folder", "The folder could not be opened.")

    def _persist(self):
        self.settings.setValue("groups", json.dumps(self.groups))
        self.settings.sync()
        if self.settings.status() != QSettings.NoError:
            QMessageBox.warning(self, "Library", "Could not save library preferences.")
        self._render()

    def _favorite(self):
        group = self.groups.setdefault(_key(self.current()), {})
        group["favorite"] = not group.get("favorite")
        self._persist()

    def _collections(self):
        url = _key(self.current())
        names = self.groups.get(url, {}).get("collections", [])
        menu = QMenu(self)
        create = menu.addAction("New collection…")
        for i in range(6, self.filter.count()):
            name = self.filter.itemData(i)
            action = menu.addAction(name.replace("&", "&&"))
            action.setData(name)
            action.setCheckable(True)
            action.setChecked(name in names)
        choice = menu.exec(self.collect.mapToGlobal(self.collect.rect().bottomLeft()))
        menu.deleteLater()
        if not choice:
            return
        if choice == create:
            name, ok = QInputDialog.getText(self, "New collection", "Collection name")
            name = name.strip()
            if not ok or not name:
                return
            if self.filter.findText(name) >= 0:
                QMessageBox.information(self, "Collections", "This name already exists.")
                return
            self.filter.addItem(name, name)
        else:
            name = choice.data()
        if name in names:
            names.remove(name)
        else:
            names.append(name)
        self.groups.setdefault(url, {})["collections"] = names
        self._persist()

    def _edit(self):
        entry = self.current()
        path = Path(entry["filepath"])
        try:
            from mutagen import File
            audio = File(path, easy=True)
            if audio is None:
                raise ValueError("This file does not support editable tags.")
            if audio.tags is None:
                audio.add_tags()
            dialog = QDialog(self)
            dialog.setWindowTitle("Edit audio tags")
            dialog.setMinimumWidth(380)
            form = QFormLayout(dialog)
            fields = {}
            for key in ("title", "artist", "album", "genre", "date"):
                fields[key] = QLineEdit((audio.tags.get(key) or [""])[0])
                form.addRow(key.title(), fields[key])
            cover = _button("Choose cover…")
            artwork = []

            def choose_cover():
                filename, _ = QFileDialog.getOpenFileName(dialog, "Cover art", "", "Images (*.jpg *.jpeg *.png)")
                if filename:
                    pixmap = QPixmap(filename)
                    if pixmap.isNull():
                        QMessageBox.warning(dialog, "Cover art", "Choose a valid image.")
                        return
                    artwork[:] = [filename]
                    cover.setText("Replace cover…")
                    preview.setPixmap(pixmap.scaled(96, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation))

            if path.suffix.lower() in (".mp3", ".flac"):
                preview = QLabel()
                cover.clicked.connect(choose_cover)
                form.addRow(cover, preview)
            buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            form.addRow(buttons)
            accepted = dialog.exec()
            dialog.deleteLater()
            if not accepted:
                return
            for key, field in fields.items():
                value = field.text().strip()
                if value:
                    audio.tags[key] = [value]
                elif key in audio.tags:
                    del audio.tags[key]
            audio.save()
            if artwork:
                _save_art(path, Path(artwork[0]))
                self.tiles.covers.pop(str(path), None)
            entry["title"] = fields["title"].text().strip() or path.stem
            entry["artist"] = fields["artist"].text().strip()
            if not library_db.record(entry):
                QMessageBox.warning(self, "Library", "File tags saved, but the library could not be updated.")
            self.refresh()
            self.historyChanged.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Edit audio tags", str(exc))


def _save_art(path, image):
    data = image.read_bytes()
    mime = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
    if path.suffix.lower() == ".mp3":
        from mutagen.id3 import ID3, APIC
        tags = ID3(path)
        for picture in tags.getall("APIC"):
            if picture.type == 3:
                del tags[picture.HashKey]
        desc = "Cover"
        while "APIC:" + desc in tags:
            desc += " "
        tags.add(APIC(encoding=3, mime=mime, type=3, desc=desc, data=data))
        tags.save()
    else:
        from mutagen.flac import FLAC, Picture
        audio = FLAC(path)
        other = [p for p in audio.pictures if p.type != 3]
        audio.clear_pictures()
        picture = Picture()
        picture.type, picture.mime, picture.data = 3, mime, data
        audio.add_picture(picture)
        for existing in other:
            audio.add_picture(existing)
        audio.save()

class Player(QFrame):
    """The transport stays collapsed until a track or preview starts."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hide()
        self.setObjectName("card")
        self.media = None
        self.video = None
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 12, 6)
        self.toggle = _button("Pause", self._toggle)
        self.title = _label("", "heading")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.elapsed = _label("0:00 / 0:00")
        self.seek = QSlider(Qt.Horizontal)
        self.seek.actionTriggered.connect(lambda _: self.media.setPosition(self.seek.sliderPosition()))
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(75)
        self.volume.setFixedWidth(74)
        self.volume.setToolTip("Playback volume")
        self.volume.valueChanged.connect(lambda value: self.audio.setVolume(value / 100))
        row.addWidget(self.toggle)
        row.addWidget(self.title, 2)
        row.addWidget(self.seek, 3)
        row.addWidget(self.elapsed)
        row.addWidget(_label("Vol"))
        row.addWidget(self.volume)
        row.addWidget(_button("Stop", self.stop, "ghost"))

    def _init_media(self):
        from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.media = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(self.volume.value() / 100)
        self.media.setAudioOutput(self.audio)
        self.media.positionChanged.connect(self._position)
        self.media.durationChanged.connect(lambda value: self.seek.setRange(0, value))
        self.media.playbackStateChanged.connect(
            lambda state: self.toggle.setText("Pause" if self.media.isPlaying() else "Play"))
        self.media.mediaStatusChanged.connect(
            lambda status: self.stop() if status == QMediaPlayer.EndOfMedia else None)
        self.media.errorOccurred.connect(self._error)
        self.video = QDialog(self)
        self.video.setWindowTitle("TuneLab • Video")
        self.video.resize(640, 360)
        self.video.finished.connect(self.stop)
        frame = QVBoxLayout(self.video)
        frame.setContentsMargins(0, 0, 0, 0)
        self.screen = QVideoWidget()
        frame.addWidget(self.screen)

    def play(self, path):
        source = Path(path)
        if not source.is_file():
            QMessageBox.warning(self, "Player", "This file is no longer available.")
            return
        video = source.suffix.lower() in _VIDEO
        self._start(QUrl.fromLocalFile(str(source.absolute())), source.stem, video)

    def stream(self, url, video=False):
        self._start(QUrl(url), "Video preview" if video else "Audio preview", video)

    def _start(self, url, title, video):
        if self.media is None:
            try:
                self._init_media()
            except ImportError as exc:
                QMessageBox.warning(self, "Playback unavailable", str(exc))
                return
        self.stop()
        self.title.setText(title)
        self.title.setToolTip(title)
        self.seek.setRange(0, 0)
        self.elapsed.setText("0:00 / 0:00")
        self.media.setVideoOutput(self.screen if video else None)
        self.video.setVisible(video)
        self.show()
        self.media.setSource(url)
        self.media.play()

    def _position(self, value):
        def timestamp(ms):
            minutes, seconds = divmod(ms // 1000, 60)
            return f"{minutes}:{seconds:02}"
        if not self.seek.isSliderDown():
            self.seek.setValue(value)
        self.elapsed.setText(f"{timestamp(value)} / {timestamp(self.media.duration())}")

    def _toggle(self):
        if self.media.isPlaying():
            self.media.pause()
        else:
            self.media.play()

    def _error(self, code, message):
        if not self.isHidden():
            self.stop()
            QMessageBox.warning(self, "Playback failed", message or "Could not play this source.")

    def stop(self):
        self.hide()
        if self.media is not None:
            self.video.hide()
            self.media.stop()
            self.media.setSource(QUrl())
