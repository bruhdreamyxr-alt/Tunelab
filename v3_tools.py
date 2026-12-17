"""Local audio editor and batch conversion pages for the Qt shell."""
from pathlib import Path
from functools import lru_cache
import math
import os
import subprocess
import tempfile

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot, QUrl, QSignalBlocker
from PySide6.QtGui import QColor, QPainter, QPalette, QDesktopServices, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QListWidget, QListWidgetItem, QSizePolicy,
    QVBoxLayout, QWidget, QStyle, QStyleOptionSpinBox,
)

import aep_convert
import downloader
from v3_design import button, icon, label

AUDIO = {
    "MP3": ["-c:a", "libmp3lame", "-q:a", "2"],
    "WAV": ["-c:a", "pcm_s24le"],
    "FLAC": ["-c:a", "flac"],
    "M4A": ["-c:a", "aac", "-b:a", "256k"],
    "AAC": ["-c:a", "aac", "-b:a", "256k"],
    "OGG": ["-c:a", "libvorbis", "-q:a", "6"],
}
H264 = ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264",
        "-pix_fmt", "yuv420p", "-crf", "19", "-c:a", "aac"]
VIDEO = {
    "MP4": H264 + ["-movflags", "+faststart"],
    "MOV": H264,
    "MKV": H264,
    "WebM": ["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0", "-c:a", "libopus"],
    "GIF": ["-vf", "fps=12,scale=min(720\\,iw):-1", "-an"],
}
PROJECT = "After Effects"
MEDIA = "Media (*.mp3 *.wav *.flac *.m4a *.ogg *.aac *.opus *.aiff *.mp4 *.mov *.mkv *.webm *.avi);;All files (*)"


def _run(*args, tool="ffmpeg"):
    exe = downloader.find_helper(tool, include_path=True)
    if not exe:
        raise RuntimeError(f"Missing {tool}. Check your installation.")
    result = subprocess.run(
        [exe, "-v", "error", *map(str, args)], capture_output=True,
        stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace").strip() or f"{tool} failed")
    return result.stdout


def _encode(src, destination, fmt, *, audio_filter=None, input_args=()):
    if fmt in AUDIO:
        args = ["-map", "0:a:0", *AUDIO[fmt]]
        if audio_filter:
            args.extend(["-af", audio_filter])
    else:
        args = ["-map", "0:V:0"]
        if fmt != "GIF":
            args += ["-map", "0:a:0?"]
        args += VIDEO[fmt]
    # Publish only complete files. Never overwrite a source or previous export.
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        rendered = Path(tmp) / ("render." + fmt.lower())
        _run("-n", *input_args, "-i", src, *args, rendered)
        if os.name == "nt":
            rendered.rename(destination)
        else:
            os.link(rendered, destination)


def _inspect(path):
    import numpy as np
    duration = float(_run("-show_entries", "format=duration", "-of", "csv=p=0",
                          path, tool="ffprobe"))
    if not np.isfinite(duration) or duration <= 0:
        raise ValueError("This file has no playable audio.")
    data = _run("-i", path, "-map", "0:a:0", "-ac", 1, "-ar", 2000, "-f", "s16le", "-")
    peaks = np.abs(np.frombuffer(data, dtype="<i2").astype(np.float32))
    if not peaks.size:
        raise ValueError("This file has no playable audio.")
    peaks = np.maximum.reduceat(peaks, np.arange(0, peaks.size, max(1, peaks.size // 700)))
    return duration, (peaks / max(1, peaks.max())).tolist()


@lru_cache(maxsize=1)
def _has_rubberband():
    return b" rubberband " in _run("-filters")


def _speed_filters(speed, pitch):
    """Change duration and pitch once, keeping left and right in sync."""
    if speed == 1 and not pitch:
        return []
    # Pitch is displayed to 0.01 semitones. Avoid a second, tiny time
    # correction when the user requested natural record-like playback.
    linked = abs(pitch - 12 * math.log2(speed)) <= .005001
    if not linked and _has_rubberband():
        return [f"rubberband=tempo={speed}:pitch={2 ** (pitch / 12)}"
                ":channels=together:pitchq=quality:transients=mixed"]

    # Direct resampling for linked playback. On minimal FFmpeg builds we
    # can also use this path plus only the necessary tempo correction.
    rate = round(44100 * (speed if linked else 2 ** (pitch / 12)))
    filters = []
    if rate != 44100:
        filters.extend([f"asetrate={rate}", "aresample=44100:filter_size=128:phase_shift=12"])
    if not linked:
        tempo = speed * 44100 / rate
        if not .5 <= tempo <= 2:
            filters.append(f"atempo={math.sqrt(tempo)}")
            tempo = math.sqrt(tempo)
        filters.append(f"atempo={tempo}")
    return filters


def _selection(start, end):
    """Shared seek and sample-accurate trim for live playback and export."""
    length = end - start
    if length <= 0:
        raise ValueError("End time must be after start time.")
    # Let compressed audio decode a little before the cut. Seeking to zero
    # explicitly skips the first AAC packet on some MP4 inputs.
    seek = max(0, start - 1)
    before = ["-ss", seek] if seek else []
    filters = [f"atrim=start={start-seek}:duration={length}", "asetpts=PTS-STARTPTS",
               "aresample=44100:filter_size=64", "aformat=sample_fmts=fltp:channel_layouts=stereo"]
    return before, filters


def _apply_reverb(pcm, mix):
    """Process only our temporary stereo PCM, reusing its space for the mix."""
    import soundfile as sf
    from pedalboard import Reverb

    # Pedalboard's dry gain is twice dry_level. Blend from unity.
    effect = Reverb(room_size=0.5, wet_level=mix * .5, dry_level=.5 - .15 * mix)
    with sf.SoundFile(pcm, "r+", format="RAW", subtype="FLOAT", endian="LITTLE",
                      channels=2, samplerate=44100) as audio:
        for block in audio.blocks(blocksize=65536, dtype="float32"):
            count = len(block)
            if count <= audio.channels:
                # Pedalboard infers channel order from the smaller dimension.
                import numpy as np
                block = np.pad(block, ((0, audio.channels + 1 - count), (0, 0)))
            mixed = effect(block, audio.samplerate, reset=False)
            audio.seek(-count, os.SEEK_CUR)
            audio.write(mixed[:count])


def _edit(path, settings, normalize, reverse, fmt, dest):
    """Export a full selection. LivePreview owns all preview playback."""
    start, end, speed, wet, gain, bass, fade_in, fade_out, pitch, treble = settings
    before, filters = _selection(start, end)
    seconds = (end - start) / speed
    filters.extend(_speed_filters(speed, pitch))
    filters.append("asetpts=N/SR/TB")
    if reverse:
        filters.append("areverse")
    if bass:
        filters.append(f"bass=g={bass}")
    if treble:
        filters.append(f"treble=g={treble}")
    if normalize:
        filters += ["loudnorm=I=-16:TP=-1.5:LRA=11", "aresample=44100"]
    if gain:
        filters.append(f"volume={gain}dB")
    if fade_in:
        filters.append(f"afade=t=in:d={min(seconds, fade_in)}")
    if fade_out:
        filters.append(f"afade=t=out:st={max(0,seconds-fade_out)}:d={min(seconds,fade_out)}")
    # Keep headroom for peaks from the stretcher, EQ and reverb. With
    # auto-level disabled, quiet passages retain their original level.
    limiter = "alimiter=limit=0.98:level=0:latency=1"
    if wet:
        with tempfile.TemporaryDirectory() as tmp:
            pcm = Path(tmp) / "edit.pcm"
            # A headerless float stream supports in-place updates and large
            # exports without RIFF metadata or file-size restrictions.
            raw = ["-f", "f32le", "-ar", "44100", "-ac", "2"]
            _run(*before, "-i", path, "-map", "0:a:0",
                 "-af", ",".join(filters), *raw, pcm)
            _apply_reverb(pcm, wet / 100)
            _encode(pcm, dest, fmt, audio_filter=limiter, input_args=raw)
    else:
        if speed != 1 or pitch or gain > 0 or bass > 0 or treble > 0:
            filters.append(limiter)
        _encode(path, dest, fmt, audio_filter=",".join(filters), input_args=before)
    return dest


class _Signals(QObject):
    done = Signal(object, str)


class _Task(QRunnable):
    def __init__(self, work):
        super().__init__()
        self.work = work
        self.signals = _Signals()

    def run(self):
        try:
            result = self.work()
        except Exception as exc:
            self.signals.done.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.done.emit(result, "")


def _label(text, role="muted"):
    return label(text, role)


def _button(name, callback, role="ghost"):
    return button(name, callback, role)


def _card(layout, stretch=0):
    frame = QFrame()
    frame.setObjectName("card")
    layout.addWidget(frame, stretch)
    box = QVBoxLayout(frame)
    box.setContentsMargins(16, 14, 16, 14)
    box.setSpacing(10)
    return box


def _row(layout, *widgets):
    row = QHBoxLayout()
    for widget in widgets:
        if widget is None:
            row.addStretch()
        else:
            row.addWidget(widget)
    layout.addLayout(row)
    return row


class _Page(QWidget):
    busy = False

    def __init__(self, parent):
        super().__init__(parent)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(12)
        self.status = _label("")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setAcceptDrops(True)

    def message(self, text):
        self.status.setToolTip(text)
        self.status.setText(self.status.fontMetrics().elidedText(
            text.splitlines()[0], Qt.ElideMiddle, max(self.status.width(), 190)))

    def submit(self, work, callback):
        self.busy = True
        self.setEnabled(False)
        self.callback = callback
        task = _Task(work)
        task.signals.done.connect(self.finished)
        QThreadPool.globalInstance().start(task)

    @Slot(object, str)
    def finished(self, result, error):
        self.busy = False
        self.setEnabled(True)
        self.callback(result, error)

    def dragEnterEvent(self, event):
        if not self.busy and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()
                 if url.isLocalFile() and Path(url.toLocalFile()).is_file()]
        if paths and not self.busy:
            self.add_paths(paths)
            event.acceptProposedAction()


def _accent(widget):
    colors = getattr(widget.window(), "colors", None)
    return QColor(colors[2]) if colors else widget.palette().color(QPalette.Highlight)


class _DropZone(QWidget):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(90)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        tint = _accent(self)
        mark = icon("Converter", tint.name(), 26)
        tint.setAlpha(85 if self.underMouse() else 45)
        painter.setPen(QPen(tint, 1, Qt.DashLine))
        tint.setAlpha(14 if self.underMouse() else 6)
        painter.setBrush(tint)
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 9, 9)
        mid = self.height() // 2
        mark.paint(painter, self.width() // 2 - 13, mid - 27, 26, 26)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(0, mid + 5, self.width(), 24, Qt.AlignCenter,
                         "Drop files here or click to browse")
        painter.end()

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()


class _Wave(QWidget):
    seek = Signal(float)

    def __init__(self):
        super().__init__()
        self.peaks = []
        self.region = (0, 1)
        self.setMinimumHeight(54)
        self.setToolTip("Click to set the start. Right-click to set the end.")

    def mousePressEvent(self, event):
        if self.peaks:
            ratio = event.position().x() / self.width()
            self.seek.emit(-ratio if event.button() == Qt.RightButton else ratio)

    def paintEvent(self, event):
        painter = QPainter(self)
        palette = self.palette()
        mid = self.height() // 2
        color = _accent(self)
        dim = palette.color(QPalette.WindowText)
        dim.setAlpha(75)
        for x in range(2, self.width(), 4 if self.peaks else 6):
            t = x / self.width()
            if self.peaks:
                peak = self.peaks[int(t * len(self.peaks))]
            else:
                # Decorative outline of the drop area, not a loaded recording.
                envelope = math.sin(math.pi*t) ** 2
                peak = envelope * (.18 + .35 * abs(math.sin(21*t)) + .20 * math.cos(175*t))
                dim = QColor(color)
                dim.setAlpha(int(35 + 110 * envelope))
            height = max(1, int(peak * (mid - 2)))
            painter.setPen(color if self.peaks and self.region[0] <= t <= self.region[1] else dim)
            painter.drawRect(x, mid - height, 1, height * 2)
        painter.end()


class _Knob(QDoubleSpinBox):
    """Keep the native spin hit areas, with readable symbols in dark themes."""
    def paintEvent(self, event):
        super().paintEvent(event)
        options = QStyleOptionSpinBox()
        self.initStyleOption(options)
        painter = QPainter(self)
        for control, text in ((QStyle.SC_SpinBoxUp, "+"), (QStyle.SC_SpinBoxDown, "−")):
            area = self.style().subControlRect(QStyle.CC_SpinBox, options, control, self)
            painter.fillRect(area, self.palette().base())
            painter.setPen(self.palette().text().color())
            painter.drawText(area, Qt.AlignCenter, text)
        painter.end()


class Studio(_Page):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = None
        self.player = None
        self.duration = 0
        track = _card(self.box, 1)
        self.name = _label("Drop a track here", "heading")
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        _row(track, self.name, _button("Choose audio", self.browse, "primary")).setStretch(0, 1)
        self.wave = _Wave()
        track.addWidget(self.wave, 1)
        self.wave.seek.connect(self.seek)
        effects = _card(self.box)
        reset = _button("Reset", lambda: self.preset(1, 0))
        self.undo = _button("Undo", lambda: self.restore(-1))
        self.redo = _button("Redo", lambda: self.restore(1))
        _row(effects, _label("Sound", "heading"), None, self.undo, self.redo,
             _button("Slowed + reverb", lambda: self.preset(.85, 40)), reset)
        grid = QGridLayout()
        grid.setHorizontalSpacing(9)
        effects.addLayout(grid)
        self.values = []
        trims = QHBoxLayout()
        track.addLayout(trims)
        controls = [
            ("Start", 0, 0, .1, " s"), ("End", 0, 0, .1, " s"),
            ("Speed", .5, 2, .05, "×"), ("Reverb", 0, 100, 5, "%"),
            ("Gain", -24, 12, 1, " dB"), ("Bass", -12, 12, 1, " dB"),
            ("Fade in", 0, 60, .5, " s"), ("Fade out", 0, 60, .5, " s"),
            ("Pitch", -12, 12, .1, " st"), ("Treble", -12, 12, 1, " dB"),
        ]
        positions = [2, 8, 4, 3, 6, 7, 5, 9]
        for i, (name, low, high, step, unit) in enumerate(controls):
            spin = _Knob()
            spin.setDecimals(2 if step < 1 else 0)
            spin.setRange(low, high)
            spin.setSingleStep(step)
            spin.setSuffix(unit)
            spin.setAccessibleName(name)
            if name == "Pitch":
                spin.setToolTip("Pitch shift in semitones, independent of speed")
            spin.setKeyboardTracking(False)
            spin.setMinimumHeight(30)
            spin.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.values.append(spin)
            if i < 2:
                trims.addWidget(_label(name))
                trims.addWidget(spin, 1)
            else:
                row, col = divmod(positions.index(i), 4)
                grid.addWidget(_label(name), row, col * 2)
                grid.addWidget(spin, row, col * 2 + 1)
        self.normalize = QCheckBox("Normalize volume")
        self.reverse = QCheckBox("Reverse")
        self.linked = QCheckBox("Link speed and pitch")
        self.linked.setToolTip("Like a record player. Slower lowers pitch, faster raises it.")
        _row(effects, self.linked, self.normalize, self.reverse, None)
        self.fmt = QComboBox()
        self.fmt.addItems(list(AUDIO))
        self.preview = _button("Preview 20s", self.play)
        self.export = _button("Export audio", self.save, "primary")
        _row(self.box, self.status, self.preview, self.fmt, self.export).setStretch(0, 1)
        self.history = []
        self.index = -1
        self.restoring = False
        self.preset(1, 0)
        for spin in self.values:
            spin.valueChanged.connect(self.record)
        for check in (self.normalize, self.reverse, self.linked):
            check.toggled.connect(self.record)
        self.status.setText("Choose audio to begin")

    def record(self):
        if self.restoring:
            return
        pitch = self.values[8]
        linked = self.linked.isChecked()
        pitch.setEnabled(not linked)
        if linked:
            with QSignalBlocker(pitch):
                pitch.setValue(12 * math.log2(self.values[2].value()))
        state = tuple(s.value() for s in self.values) + (
            self.normalize.isChecked(), self.reverse.isChecked(), linked)
        if not self.history or self.history[self.index] != state:
            self.history = (self.history[:self.index + 1] + [state])[-100:]
            self.index = len(self.history) - 1
        self.undo.setEnabled(self.index > 0)
        self.redo.setEnabled(self.index < len(self.history) - 1)
        if self.player:
            self.player.state = state
        self.refresh()

    def restore(self, direction):
        self.index += direction
        self.apply_state(self.history[self.index])

    def apply_state(self, state):
        self.restoring = True
        for spin, value in zip(self.values, state):
            spin.setValue(value)
        self.normalize.setChecked(state[-3])
        self.reverse.setChecked(state[-2])
        self.linked.setChecked(state[-1])
        self.restoring = False
        self.record()

    def preset(self, speed, wet):
        self.apply_state((0, self.duration, speed, wet, 0, 0, 0, 0,
                          12 * math.log2(speed), 0, False, False, speed != 1))

    def refresh(self):
        start, end = [s.value() for s in self.values[:2]]
        ready = self.source is not None and end > start
        self.export.setEnabled(ready)
        self.preview.setEnabled(ready or self.player is not None)
        if self.duration:
            self.wave.region = (start/self.duration, end/self.duration)
            self.wave.update()
            if self.player:
                if any(self.player.initial[i] != self.player.state[i] for i in (0, 1, 5, 9, 10, 11)):
                    self.message("Live · Trim, EQ, normalize and reverse apply next play")
                else:
                    self.message("Live preview · Adjust speed, pitch or reverb")
            elif ready:
                seconds = (end - start) / self.values[2].value()
                self.message(f"{end-start:.2f} s selected  →  {seconds:.2f} s output")
            else:
                self.message("Choose a later end time")

    def seek(self, ratio):
        self.values[int(ratio < 0)].setValue(abs(ratio)*self.duration)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose audio", "", MEDIA)
        if path:
            self.load_file(path)

    def add_paths(self, paths):
        self.load_file(paths[0])

    def load_file(self, path):
        if self.busy:
            return
        self.stop()
        path = Path(path).absolute()
        self.message("Reading waveform…")
        def loaded(result, error):
            if error:
                self.message(error)
                return
            self.source = path
            self.duration, self.wave.peaks = result
            self.name.setText(path.name)
            self.name.setToolTip(str(path))
            for spin in self.values[:2]:
                spin.setMaximum(self.duration)
            self.history.clear()
            self.index = -1
            self.preset(1, 0)
        self.submit(lambda: _inspect(path), loaded)

    def save(self):
        fmt = self.fmt.currentText()
        suggested = self.source.with_name(self.source.stem + "_edit." + fmt.lower())
        path, _ = QFileDialog.getSaveFileName(
            self, "Export a new copy", str(suggested), f"{fmt} (*.{fmt.lower()})",
            options=QFileDialog.DontConfirmOverwrite)
        if path:
            dest = Path(path)
            if dest.suffix.lower() != "." + fmt.lower():
                dest = Path(path + "." + fmt.lower())
            if dest.exists():
                self.message("Name already taken. Choose a new file name.")
                return
            self.render(dest)

    def stop(self):
        if self.player:
            player, self.player = self.player, None
            player.stop()
            self.preview.setText("Preview 20s")
            self.refresh()

    def play(self):
        if self.player:
            self.stop()
            return
        from v3_live import LivePreview
        player = self.player = LivePreview(self.source, self.history[self.index])
        self.preview.setText("Stop")
        self.refresh()

        def play_stream():
            try:
                player.run()
            except Exception as exc:
                player.error = str(exc) or "Playback unavailable"
            return player

        task = _Task(play_stream)
        task.signals.done.connect(self.preview_finished)
        QThreadPool.globalInstance().start(task)

    @Slot(object, str)
    def preview_finished(self, player, error):
        if player is self.player:
            self.stop()
            if player.error:
                self.message(player.error)

    def render(self, dest):
        self.stop()
        self.message("Exporting…")
        args = (self.source, [s.value() for s in self.values], self.normalize.isChecked(),
                self.reverse.isChecked(), self.fmt.currentText(), dest)
        self.submit(lambda: _edit(*args), self.rendered)

    def rendered(self, result, error):
        if error:
            self.message(error)
        else:
            self.message(f"Saved {result}")

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)


def _convert(path, folder, fmt, unsafe):
    if fmt.isdigit():
        year = int(fmt)
        destination = aep_convert.output_path_for(str(path), year, str(folder))
        info = aep_convert.convert(str(path), year, destination, allow_unsafe=unsafe)
        label = aep_convert.describe_version(info["src_version"])
        return Path(destination), label + " → AE " + fmt
    name = path.stem + "_converted"
    dest = folder / (name + "." + fmt.lower())
    n = 2
    while dest.exists():
        dest = folder / (name + f"_{n}." + fmt.lower())
        n += 1
    _encode(path, dest, fmt)
    return dest, fmt


class Converter(_Page):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.folder = None
        settings = _card(self.box)
        self.mode = QComboBox()
        self.mode.addItems(["Audio", "Video", PROJECT])
        self.fmt = QComboBox()
        self.fmt.setMinimumWidth(110)
        _row(settings, _label("Convert to", "heading"), None, self.mode, self.fmt)
        self.unsafe = QCheckBox("Allow best-effort header changes")
        self.unsafe.setToolTip("Newer features may prevent opening a copy in an older release.")
        settings.addWidget(self.unsafe)
        self.info = _label("")
        self.info.setWordWrap(True)
        settings.addWidget(self.info)
        files = _card(self.box, 1)
        self.count = _label("Source files", "heading")
        _row(files, self.count, None, _button("Clear", self.clear),
             _button("Remove", self.remove), _button("Add files", self.browse, "primary"))
        self.items = QListWidget()
        self.items.setSelectionMode(QListWidget.ExtendedSelection)
        self.items.itemDoubleClicked.connect(self.reveal)
        self.placeholder = _DropZone()
        self.placeholder.clicked.connect(self.browse)
        files.addWidget(self.placeholder, 1)
        files.addWidget(self.items, 1)
        self.destination = _button("Beside each original", self.choose_folder)
        self.destination.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        _row(files, _label("Save copies"), self.destination,
             _button("Reset", self.reset_folder)).setStretch(1, 1)
        self.action = _button("Convert files", self.start, "primary")
        _row(self.box, self.status, self.action).setStretch(0, 1)
        self.mode.currentTextChanged.connect(self.configure)
        self.configure(self.mode.currentText())

    def configure(self, mode):
        self.fmt.clear()
        if mode == PROJECT:
            self.fmt.addItems([str(y) for y in aep_convert.TARGET_VERSIONS])
            self.fmt.setCurrentText("2024")
            self.info.setText("AEP and FFX copies get a new version label. Newer features may still be incompatible.")
        else:
            self.fmt.addItems(list(AUDIO if mode == "Audio" else VIDEO))
            self.info.setText("Extract audio from videos or convert audio tracks." if mode == "Audio"
                              else "Convert videos to MP4, MOV, MKV, WebM or a silent GIF.")
        self.unsafe.setChecked(False)
        self.unsafe.setVisible(mode == PROJECT)
        self.refresh()

    def refresh(self):
        count = self.items.count()
        self.count.setText(f"Source files  ·  {count}" if count else "Source files")
        self.placeholder.setVisible(not count)
        self.items.setVisible(bool(count))
        self.action.setEnabled(bool(count))
        self.status.setText("Original files are preserved")

    def browse(self):
        mask = "After Effects (*.aep *.ffx)" if self.mode.currentText() == PROJECT else MEDIA
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files", "", mask)
        self.add_paths([Path(p) for p in paths])

    def clear(self):
        self.items.clear()
        self.refresh()

    def remove(self):
        for item in self.items.selectedItems():
            self.items.takeItem(self.items.row(item))
        self.refresh()

    def paths(self):
        return [self.items.item(i).data(Qt.UserRole) for i in range(self.items.count())]

    def add_paths(self, paths):
        seen = set(self.paths())
        if not seen and paths and paths[0].suffix.lower() in (".aep", ".ffx"):
            self.mode.setCurrentText(PROJECT)
        for path in paths:
            if path in seen:
                continue
            seen.add(path)
            item = QListWidgetItem(path.name)
            item.setData(Qt.UserRole, path)
            item.setToolTip(str(path))
            item.setSizeHint(item.sizeHint().expandedTo(self.items.fontMetrics().size(0, " ") * 2))
            self.items.addItem(item)
        self.refresh()

    def reveal(self, item):
        path = item.data(Qt.UserRole + 1) or item.data(Qt.UserRole)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Save copies in")
        if folder:
            self.folder = Path(folder)
            self.destination.setToolTip(folder)
            self.destination.setText(self.destination.fontMetrics().elidedText(
                folder, Qt.ElideMiddle, self.destination.width()-36))

    def reset_folder(self):
        self.folder = None
        self.destination.setToolTip("")
        self.destination.setText("Beside each original")

    def start(self):
        paths = self.paths()
        projects = self.mode.currentText() == PROJECT
        if any((path.suffix.lower() in (".aep", ".ffx")) != projects for path in paths):
            self.message("Convert After Effects files separately from media.")
            return
        self.failures = 0
        self.position = 0
        for i, path in enumerate(paths):
            item = self.items.item(i)
            item.setText(path.name)
            item.setToolTip(str(path))
            item.setData(Qt.UserRole + 1, None)
        self.next_file()

    def next_file(self):
        count = self.items.count()
        if self.position == count:
            self.message(f"{count-self.failures} saved   ·   {self.failures} failed   ·   Double-click a row to open its folder")
            return
        item = self.items.item(self.position)
        self.items.scrollToItem(item)
        path = item.data(Qt.UserRole)
        self.message(f"Converting {self.position+1} of {count}   ·   {path.name}")
        args = path, self.folder or path.parent, self.fmt.currentText(), self.unsafe.isChecked()
        self.submit(lambda: _convert(*args), self.converted)

    def converted(self, result, error):
        item = self.items.item(self.position)
        path = item.data(Qt.UserRole)
        if error:
            self.failures += 1
            item.setText(f"Failed   ·   {path.name}   ·   {error.splitlines()[0]}")
            item.setToolTip(error)
        else:
            dest, label = result
            item.setText(f"Saved   ·   {label}   ·   {dest.name}")
            item.setToolTip(str(dest))
            item.setData(Qt.UserRole + 1, dest)
        self.position += 1
        self.next_file()
