"""Serial downloads with persistent per-item output settings for TuneLab 3."""
import logging
import hashlib
from functools import wraps
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import time

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar,
    QPushButton, QVBoxLayout,
)

import downloader as dl
import library_db
from download_queue import load_pending_queue


def _open_queue():
    db = library_db._connect(timeout=1)
    db.row_factory = sqlite3.Row
    try:
        # Import once. The old JSON queue is left intact for users switching back.
        with db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='transfer_queue'").fetchone():
                db.execute("BEGIN")
                db.execute("""CREATE TABLE transfer_queue(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT, video INTEGER,
                    quality TEXT, folder TEXT, error TEXT DEFAULT '', priority INTEGER DEFAULT 0,
                    UNIQUE(url,video,quality,folder))""")
                pending = load_pending_queue()
                for item in pending if isinstance(pending, list) else []:
                    if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"].strip():
                        video = bool(item.get("is_video"))
                        db.execute("INSERT OR IGNORE INTO transfer_queue(url,video,quality,folder) VALUES(?,?,?,?)",
                                   (item["url"].strip(), video, dl.performance_config["max_video_resolution"]
                                    if video else dl.get_audio_format(), dl.get_download_folder()))
    except Exception:
        db.close()
        raise
    return db


def _publish(source, folder):
    """Publish without overwriting any existing file, even on a name collision."""
    index = 1
    while True:
        name = source.name if index == 1 else f"{source.stem} ({index}){source.suffix}"
        target = folder / name
        try:
            try:
                os.link(source, target)
            except FileExistsError:
                raise
            except OSError:  # e.g. a FAT-formatted external drive
                with source.open("rb") as src, target.open("xb") as dst:
                    try:
                        shutil.copyfileobj(src, dst)
                        dst.flush()
                    except Exception:
                        dst.close()
                        target.unlink(missing_ok=True)
                        raise
            return target
        except FileExistsError:
            index += 1


def _transfer(job, progress):
    folder = Path(job["folder"])
    if not folder.is_dir():
        raise FileNotFoundError(f"Destination unavailable: {folder}")
    # Isolate downloader cleanup, file detection and tagging from unrelated files.
    with tempfile.TemporaryDirectory(dir=folder, prefix=".tl-") as stage:
        dl.set_download_folder(stage)
        if job["video"]:
            dl.set_performance_config({"max_video_resolution": job["quality"]})
            download = dl.download_video_mp4
        else:
            dl.set_audio_format(job["quality"])
            download = dl.download_track
        errors, successes = [], []
        download(job["url"], lambda *_: None, successes.append, errors.append,
                 progress_callback=progress)
        if dl.is_download_cancel_requested():
            raise dl.DownloadCancelled()
        produced = dl.pick_produced_media_file(stage)
        if not successes or not produced or not Path(produced).stat().st_size:
            raise RuntimeError(errors[-1] if errors else "No media file was produced")
        meta = dl.get_last_dl_metadata() or {}
        if not job["video"] and produced.lower().endswith((".mp3", ".flac")) and meta:
            try:
                dl.write_id3_tags(produced, **{k: meta.get(k, "") for k in
                                  ("artist", "title", "album", "genre", "year", "artwork_path")})
            except Exception:
                logging.exception("Could not write tags")
        if dl.is_download_cancel_requested():
            raise dl.DownloadCancelled()
        path = _publish(Path(produced), folder)
        for sidecar in Path(stage).iterdir():
            if sidecar.suffix.lower() in {".jpg", ".png", ".webp", ".jpeg"}:
                try:
                    _publish(sidecar, folder)
                except OSError:
                    logging.exception("Could not save artwork")
        key = hashlib.sha256(os.fsencode(os.path.normcase(str(path)))).hexdigest()
        return dict(url=job["url"], media_key=job["url"]+"#file-"+key,
                    filepath=str(path), status="done",
                    title=str(meta.get("title") or path.stem), artist=str(meta.get("artist") or ""),
                    completed_at=time.time(), is_video=bool(job["video"]),
                    quality=job["quality"])


def _queue_action(action):
    """Keep storage errors out of Qt slots and never fall back to a volatile queue."""
    @wraps(action)
    def guarded(self, *args, **kwargs):
        if self._closing or self._db is None:
            return None
        try:
            return action(self, *args, **kwargs)
        except sqlite3.Error as exc:
            self._storage_error(exc)
            return None
    return guarded


class QueuePanel(QFrame):
    completed = Signal()
    _progress = Signal(int)
    _finished = Signal(object, str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self._db = None
        self._active = None
        self._running = self._closing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(5)
        header = QHBoxLayout()
        self.heading = QLabel("Queue", objectName="heading")
        header.addWidget(self.heading, 1)
        self.toggle = QPushButton("Start", objectName="ghost")
        self.toggle.clicked.connect(self._toggle)
        layout.addLayout(header)
        self.empty = QFrame(objectName="queueEmpty")
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setSpacing(8)
        empty_layout.addStretch()
        self.empty_icon = QLabel(alignment=Qt.AlignCenter)
        empty_layout.addWidget(self.empty_icon)
        self.empty_text = QLabel("No downloads queued", objectName="muted", alignment=Qt.AlignCenter)
        self.empty_text.setWordWrap(True)
        empty_layout.addWidget(self.empty_text)
        empty_layout.addStretch()
        layout.addWidget(self.empty, 1)
        self.items = QListWidget()
        self.items.setMinimumSize(0, 0)
        self.items.setFrameShape(QFrame.Shape.NoFrame)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.items.currentRowChanged.connect(self._selection)
        layout.addWidget(self.items, 1)
        self.bar = QProgressBar()
        self.bar.setFixedHeight(5)
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        self.bar.valueChanged.connect(lambda n: self.heading.setText(f"Queue   {n}%"))
        header.setSpacing(2)
        self.next_btn = QPushButton("First", objectName="ghost")
        self.next_btn.setToolTip("Move selected download to the front of the queue")
        self.retry = QPushButton("Retry", objectName="ghost")
        self.remove = QPushButton("Remove", objectName="ghost")
        for button, handler in ((self.next_btn, self._prioritize), (self.retry, self._retry),
                                (self.remove, self._remove)):
            button.clicked.connect(handler)
            header.addWidget(button)
        header.addWidget(self.toggle)
        self._progress.connect(self.bar.setValue)
        self._finished.connect(self._done)
        try:
            self._db = _open_queue()
            self._refresh()
        except sqlite3.Error as exc:
            self._storage_error(exc)

    def _storage_error(self, exc, published=None):
        logging.error("Queue database error: %s", exc)
        self._running = False
        if self.busy():
            # Keep Cancel accessible. Let the in-flight job finish and try
            # committing it before deciding whether storage is unavailable.
            self.heading.setText("Queue storage busy")
            return
        self.heading.setText("Queue unavailable")
        self.empty_text.setText("File saved. Check your folder before restarting the queue."
                                if published else "Could not access the queue. Check storage and restart TuneLab.")
        self.empty_text.setToolTip(str(exc))
        self.empty.show()
        for widget in (self.items, self.bar, self.retry, self.next_btn, self.remove, self.toggle):
            widget.hide()
        if self._db is not None:
            self._db.close()
            self._db = None

    def busy(self):
        return self._active is not None

    def shutdown(self):
        self._closing = True
        self._running = False
        if self.busy():
            dl.request_cancel_download()
        elif self._db is not None:
            self._db.close()
            self._db = None

    @_queue_action
    def enqueue(self, urls: list[str], video: bool, quality: str, folder: str, start: bool):
        folder = os.path.abspath(folder or dl.get_download_folder())
        before = self._db.total_changes
        with self._db:
            self._db.executemany(
                "INSERT OR IGNORE INTO transfer_queue(url,video,quality,folder) VALUES(?,?,?,?)",
                [(url.strip(), video, quality, folder) for url in urls if url.strip()])
        added = self._db.total_changes - before
        if start and self.toggle.isEnabled():
            self._running = True
        self._advance()
        return added

    def _selected(self):
        item = self.items.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _selection(self):
        row = self._selected()
        self.next_btn.setVisible(bool(row and not row["error"] and
                                      self.items.currentRow() > int(self.busy())))
        self.retry.setVisible(bool(row and row["error"]))
        self.remove.setVisible(bool(row and row["id"] != self._active))

    def _refresh(self):
        selected = self._selected()
        rows = self._db.execute("""SELECT * FROM transfer_queue
            ORDER BY id IS ? DESC, error != '', priority DESC, id""", (self._active,)).fetchall()
        self.items.blockSignals(True)
        self.items.clear()
        current = 0
        for index, row in enumerate(rows):
            if selected and selected["id"] == row["id"]:
                current = index
            preset = dl.AUDIO_FORMATS.get(row["quality"], {}).get("label", row["quality"])
            state = ("Failed" if row["error"] else "Saving" if row["id"] == self._active
                     else str(index + 1).zfill(2))
            item = QListWidgetItem(f"{state}   ·   {preset}   ·   {row['url']}")
            item.setToolTip("\n".join(filter(None, [row["error"], row["url"], row["folder"]])))
            item.setData(Qt.ItemDataRole.UserRole, dict(row))
            self.items.addItem(item)
        self.items.setCurrentRow(current)
        self.items.blockSignals(False)
        self.heading.setText(f"Queue   {self.bar.value()}%" if self.busy() else
                             f"Queue   {len(rows)}" if rows else "Queue")
        self.items.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.toggle.setVisible(any(not row["error"] for row in rows))
        if not self.busy():
            self.toggle.setText("Start")
        elif self.toggle.isEnabled():
            self.toggle.setText("Cancel")
        self.bar.setVisible(self.busy())
        self._selection()

    @_queue_action
    def _toggle(self):
        if self.busy():
            self._running = False
            dl.request_cancel_download()
            self.toggle.setText("Stopping…")
            self.toggle.setEnabled(False)
        else:
            self._running = True
            self._advance()

    @_queue_action
    def _prioritize(self):
        selected = self._selected()
        if not selected or selected["id"] == self._active or selected["error"]:
            return
        with self._db:
            self._db.execute("""UPDATE transfer_queue SET priority=
                (SELECT MAX(priority)+1 FROM transfer_queue) WHERE id=?""", (selected["id"],))
        self._refresh()

    @_queue_action
    def _remove(self):
        selected = self._selected()
        if not selected or selected["id"] == self._active:
            return
        with self._db:
            self._db.execute("DELETE FROM transfer_queue WHERE id=?", (selected["id"],))
        self._refresh()

    @_queue_action
    def _retry(self):
        selected = self._selected()
        if not selected or not selected["error"]:
            return
        with self._db:
            self._db.execute("""UPDATE transfer_queue SET error='', priority=
                (SELECT MAX(priority)+1 FROM transfer_queue) WHERE id=?""", (selected["id"],))
        if self.toggle.isEnabled():
            self._running = True
        self._advance()

    def _advance(self):
        if self._running and not self.busy():
            job = self._db.execute("""SELECT * FROM transfer_queue WHERE error=''
                                    ORDER BY priority DESC,id LIMIT 1""").fetchone()
            if job:
                self._active = job["id"]
                self.bar.setValue(0)
                dl.begin_download_session()
                threading.Thread(target=self._worker, args=(dict(job),), name="TuneLab transfer").start()
            else:
                self._running = False
        self._refresh()

    def _worker(self, job):
        previous = dl._DOWNLOAD_FOLDER_OVERRIDE, dl.get_audio_format(), dl.performance_config["max_video_resolution"]
        last = -1

        def progress(fraction):
            nonlocal last
            try:
                value = max(0, min(100, int(100 * float(fraction))))
            except (TypeError, ValueError, OverflowError):
                return
            if value != last:
                self._progress.emit(value)
                last = value

        entry = None
        error = ""
        cancelled = False
        try:
            entry = _transfer(job, progress)
        except Exception as exc:
            cancelled = isinstance(exc, dl.DownloadCancelled) or dl.is_download_cancel_requested()
            error = str(exc)[:500] or "Transfer failed"
        finally:
            dl.set_download_folder(previous[0])
            dl.set_audio_format(previous[1])
            dl.set_performance_config({"max_video_resolution": previous[2]})
            self._finished.emit(entry, error, cancelled)

    @Slot(object, str, bool)
    def _done(self, entry, error, cancelled):
        job_id, self._active = self._active, None
        if cancelled:
            self._running = False
        try:
            with self._db:
                if entry:
                    # The Library entry and queue removal must commit together.
                    library_db.write_entry(self._db, entry)
                    self._db.execute("DELETE FROM transfer_queue WHERE id=?", (job_id,))
                elif not cancelled:
                    self._db.execute("UPDATE transfer_queue SET error=? WHERE id=?", (error, job_id))
            if self._closing:
                self.shutdown()
                return
            self.toggle.setEnabled(True)
            self._advance()
        except sqlite3.Error as exc:
            self._storage_error(exc, entry)
            return
        if entry:
            self.completed.emit()
