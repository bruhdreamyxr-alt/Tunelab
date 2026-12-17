"""Bounded, live Studio playback. Only the worker thread writes to the device."""
from pathlib import Path
import subprocess
import tempfile
import threading

import numpy as np
from pedalboard import Reverb

import downloader
from v3_tools import _run, _selection, _speed_filters


RATE = 44100
BLOCK = 1024
LIMIT = 20 * RATE
BUFFER_FRAMES = 32 * BLOCK
PHASE_RADIUS = 160


def _prepare(source, target, state):
    """Decode at most 40 source seconds for a 20 second audition at up to 2x."""
    start, end = state[:2]
    normalize, reverse = state[10:12]
    if reverse:
        start = max(start, end - 40)
    before, filters = _selection(start, min(end, start + 40))
    if reverse:
        filters.append("areverse")
    if state[5]:
        filters.append(f"bass=g={state[5]}")
    if state[9]:
        filters.append(f"treble=g={state[9]}")
    if normalize:
        filters.extend(["loudnorm=I=-16:TP=-1.5:LRA=11", "aresample=44100"])
    _run(*before, "-i", source, "-map", "0:a:0", "-af", ",".join(filters),
         "-c:a", "pcm_f32le", target)


class _Voice:
    """Stream one rate/pitch pair into a bounded buffer, off the playback thread."""
    def __init__(self, path, position, pair):
        self.pair = pair
        self.speed, pitch = pair
        # A little pre-roll lets the stretcher settle before the crossfade.
        self.origin = max(0, int(position) - RATE // 10)
        # Absolute frame numbers keep the playhead independent of wraparound.
        self.audio = np.empty((BUFFER_FRAMES, 2), dtype="<f4")
        self.space = threading.Condition()
        self.first = 0
        self.ready = 0
        self.error = None
        self.closed = False
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._fill, args=(path, pitch))
        self.thread.start()

    def _fill(self, path, pitch):
        try:
            filters = _speed_filters(self.speed, pitch) or ["anull"]
            args = [downloader.find_helper("ffmpeg", include_path=True), "-v", "error",
                    "-ss", str(self.origin/RATE), "-i", str(path),
                    "-af", ",".join(filters), "-t", "21", "-f", "f32le", "-"]
            with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
                try:
                    while True:
                        with self.space:
                            self.space.wait_for(lambda: self.closed or
                                                self.ready + BLOCK <= self.first + BUFFER_FRAMES)
                            if self.closed:
                                break
                        # Only the producer touches the unpublished portion.
                        slot = self.ready % BUFFER_FRAMES
                        count = proc.stdout.readinto(self.audio[slot:slot+BLOCK])
                        if not count:
                            if proc.wait() or not self.ready:
                                raise RuntimeError("Could not process this preview.")
                            break
                        if count % self.audio.strides[0]:
                            raise RuntimeError("Incomplete audio frame in preview.")
                        self.ready += count // self.audio.strides[0]
                finally:
                    if proc.poll() is None:
                        proc.kill()
        except Exception as exc:
            self.error = exc
        finally:
            self.done.set()

    def index(self, position):
        index = round((position - self.origin) / self.speed)
        # Reserve the phase search window when retiring played frames. A
        # pending decoder can also skip ahead while it catches up to playback.
        with self.space:
            self.first = max(0, index - PHASE_RADIUS)
            self.space.notify()
        return index

    def samples(self, start, size):
        slot = start % BUFFER_FRAMES
        head = self.audio[slot:slot+size]
        if len(head) == size:
            return head
        return np.concatenate((head, self.audio[:size-len(head)]))

    def close(self):
        with self.space:
            self.closed = True
            self.space.notify()

    def blend(self, dry, offset):
        # Equal-pitch voices can cancel each other if their phases differ.
        # Find a nearby matching phase, moving both stereo channels together.
        size = len(dry)
        radius = min(PHASE_RADIUS, offset, self.ready - offset - size)
        if radius > 0 and size == BLOCK:
            region = self.samples(offset-radius, size + 2*radius)
            scores = np.correlate(region[:, 0], dry[:, 0]) + np.correlate(region[:, 1], dry[:, 1])
            peak = scores.max()
            if peak > 0 and scores[radius] < .9 * peak:
                penalty = np.abs(np.arange(-radius, radius+1)) * (.2 * peak / radius)
                shift = int(np.argmax(scores - penalty)) - radius
                self.origin -= shift * self.speed
                offset += shift
        ramp = np.linspace(0, 1, size, dtype=np.float32)[:, None]
        dry += ramp * (self.samples(offset, size) - dry)


class LivePreview:
    def __init__(self, source, state):
        self.source = source
        self.initial = self.state = state
        self.stopped = threading.Event()
        self.position = 0.0
        self.frames = 0
        self.error = ""

    def stop(self):
        self.stopped.set()

    def run(self):
        import sounddevice as sd
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selection.wav"
            _prepare(self.source, path, self.initial)
            if not self.stopped.is_set():
                output = sd.OutputStream(samplerate=RATE, channels=2, dtype="float32",
                                         blocksize=BLOCK, latency="low")
                try:
                    self.stream(path, output)
                    if not self.stopped.is_set():
                        output.stop()
                finally:
                    output.close()

    def stream(self, path, output):
        current = pending = None
        retiring = []
        room = Reverb(room_size=.5, wet_level=.5, dry_level=0)
        wet = self.state[3] / 100
        gain = 10 ** (self.state[4] / 20)
        duration = self.initial[1] - self.initial[0]
        try:
            current = _Voice(path, 0, (self.state[2], self.state[8]))
            while self.frames < LIMIT and not self.stopped.is_set():
                state = self.state
                pair = state[2], state[8]
                if pending and pending.error:
                    raise pending.error
                if current.error:
                    raise current.error
                if not pending and pair != current.pair:
                    pending = _Voice(path, self.position, pair)
                index = current.index(self.position)
                size = min(BLOCK, LIMIT - self.frames)
                if current.ready < index + (size if self.frames else 4*BLOCK):
                    if not current.done.is_set():
                        self.stopped.wait(.002)
                        continue
                    size = min(size, current.ready - index)
                    if size <= 0:
                        break
                dry = current.samples(index, size).copy()
                if pending:
                    offset = pending.index(self.position)
                    if pending.ready >= offset + size + 2*BLOCK or pending.done.is_set():
                        if pair != current.pair and pending.ready >= offset+size:
                            # Both buffers start at the same source instant, even
                            # when settings changed while the new voice started.
                            pending.blend(dry, offset)
                            current, pending = pending, current
                        # Never wait for a decoder process to exit between writes.
                        pending.close()
                        retiring = [v for v in retiring if not v.done.is_set()]
                        retiring.append(pending)
                        pending = None

                next_gain = 10 ** (state[4] / 20)
                scale = np.linspace(gain, next_gain, size, dtype=np.float32)
                gain = next_gain
                if state[6]:
                    scale *= np.minimum(1, (self.frames + np.arange(size)) / (state[6]*RATE))
                if state[7]:
                    remaining = (duration*RATE - self.position) / current.speed - np.arange(size)
                    scale *= np.clip(remaining / (state[7]*RATE), 0, 1)
                dry *= scale[:, None]
                # Keep the room running even at 0% so turning it up has a tail.
                next_wet = state[3] / 100
                mix = np.linspace(wet, next_wet, size, dtype=np.float32)[:, None]
                wet = next_wet
                padded = dry if size == BLOCK else np.pad(dry, ((0, BLOCK-size), (0, 0)))
                echo = room(padded, RATE, reset=False)[:size]
                audio = dry * (1 - .3 * mix) + echo * mix
                if not self.frames:
                    output.start()
                output.write(np.clip(audio, -.98, .98))
                self.position += size * current.speed
                self.frames += size
        finally:
            for voice in (current, pending, *retiring):
                if voice:
                    voice.close()
                    voice.thread.join()
