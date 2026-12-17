"""Signal checks for real Studio live playback and file export."""
import math
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

import downloader
import v3_tools as studio


class StretchTests(unittest.TestCase):
    def test_linked_uses_only_resampling(self):
        for speed in (.5, .85, .9, 1.2, 2):
            filters = studio._speed_filters(speed, round(12 * math.log2(speed), 2))
            self.assertEqual([f.split("=")[0] for f in filters], ["asetrate", "aresample"])
        self.assertFalse(studio._speed_filters(1, 0))

    def test_minimal_ffmpeg_keeps_tempo_in_range(self):
        with patch.object(studio, "_has_rubberband", return_value=False):
            for speed, pitch in ((.9, 1.1), (.5, 12), (2, -12)):
                filters = studio._speed_filters(speed, pitch)
                factors = [float(f.split("=")[1]) for f in filters if f.startswith("atempo=")]
                self.assertTrue(all(.5 <= f <= 2 for f in factors))
                self.assertAlmostEqual(math.prod(factors)*2**(pitch/12), speed, places=4)


@unittest.skipUnless(downloader.find_helper("ffmpeg", include_path=True), "Requires FFmpeg")
class StudioRenderTests(unittest.TestCase):
    rate = 44100

    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.track = self.directory / "beat.wav"
        t = np.arange(6*self.rate)/self.rate
        # Two steady notes plus short, high-frequency hits every half second.
        music = .24*np.sin(2*np.pi*440*t) + .17*np.sin(2*np.pi*147*t)
        music += .45*np.sin(2*np.pi*3200*t)*np.exp(-((t % .5-.25)/.006)**2)
        sf.write(self.track, np.column_stack([music, music]), self.rate)

    def render(self, speed, pitch, reverb=0, start=0, gain=0):
        settings = [start, 6, speed, reverb, gain, 0, 0, 0, pitch, 0]
        dest = self.directory / f"out-{speed}-{pitch}-{reverb}.wav"
        result = studio._edit(self.track, settings, False, False, "WAV", dest)
        audio, rate = sf.read(result)
        self.assertEqual(rate, self.rate)
        self.assertEqual(audio.shape[1], 2)
        self.assertTrue(np.isfinite(audio).all())
        self.assertLessEqual(np.max(abs(audio)), .981)
        return audio

    def test_independent_pitch_tempo_and_beat_spacing(self):
        if not studio._has_rubberband():
            self.skipTest("Requires FFmpeg with Rubber Band")
        for speed, pitch in ((.9, 1.1), (1.5, 0), (1, -4)):
            with self.subTest(speed=speed, pitch=pitch):
                audio = self.render(speed, pitch)
                self.assertAlmostEqual(len(audio)/self.rate, 6/speed, delta=.01)
                np.testing.assert_allclose(audio[:, 0], audio[:, 1], atol=1e-5)
                signal = audio[:, 0]
                peak = np.argmax(abs(np.fft.rfft(signal*np.hanning(len(signal)))))
                self.assertAlmostEqual(peak*self.rate/len(signal), 440*2**(pitch/12), delta=1)
                # Find the sharpest attack near each expected hit.
                steps = abs(np.diff(signal))
                for beat in (np.arange(12)*.5+.25)/speed:
                    i = round(beat*self.rate)
                    region = steps[i-2205:i+2205]
                    self.assertGreater(region.max(), .05)
                    self.assertLess(abs(region.argmax()-2205)/self.rate, .02)

    def test_aac_trim_and_linked_reverb_preview_matches_export(self):
        from v3_live import LivePreview
        clip = self.directory / "clip.mp4"
        studio._run("-i", self.track, "-c:a", "aac", clip)
        self.track = clip
        live = LivePreview(clip, (0, 6, .85, 40, 0, 0, 0, 0, -2.81, 0, False, False, True))
        chunks = []
        with patch("sounddevice.OutputStream") as stream:
            stream.return_value.write.side_effect = lambda block: chunks.append(block.copy())
            live.run()
        preview = np.vstack(chunks)
        self.assertAlmostEqual(len(preview), 6*self.rate/.85, delta=2)
        exported = self.render(.85, -2.81, reverb=40)
        np.testing.assert_allclose(preview, exported, atol=2e-6)
        loud = self.render(1, 0, start=2.25, gain=12, reverb=40)
        self.assertAlmostEqual(len(loud), 3.75*self.rate, delta=2)
        self.assertGreater(abs(loud).max(), .9)

    def test_export_without_reverb_runs_one_pass_and_never_replaces_files(self):
        source = self.track.read_bytes()
        output = self.directory / "test.wav"
        settings = [1, 3, 1, 0, 0, 0, 0, 0, 0, 0]
        with patch.object(studio, "_run", wraps=studio._run) as run:
            studio._edit(self.track, settings, False, False, "WAV", output)
            run.assert_called_once()
        data, rate = sf.read(output)
        self.assertEqual(len(data), 2 * rate)
        previous = output.read_bytes()
        with self.assertRaises(FileExistsError):
            studio._edit(self.track, settings, False, False, "WAV", output)
        self.assertEqual(output.read_bytes(), previous)
        self.assertEqual(self.track.read_bytes(), source)

    def test_reverb_preserves_one_or_two_final_stereo_frames(self):
        from pedalboard import Reverb
        audio, rate = sf.read(self.track, dtype="float32")
        expected = Reverb(room_size=.5, wet_level=.2, dry_level=.44)(audio, rate)
        for frames in (65537, 65538):
            with self.subTest(frames=frames):
                scratch = self.directory / "scratch.pcm"
                audio[:frames].astype("<f4").tofile(scratch)
                studio._apply_reverb(scratch, .4)
                result = np.fromfile(scratch, dtype="<f4").reshape(-1, 2)
                np.testing.assert_allclose(result, expected[:frames], atol=2e-6)

    def test_live_speed_pitch_and_reverb_share_one_continuous_stream(self):
        from v3_live import BLOCK, LivePreview, RATE
        state = (0, 6, 1, 0, 0, 0, 0, 0, 0, 0, False, False, False)
        live = LivePreview(self.track, state)
        buffers = []
        positions = []

        def capture(audio):
            buffers.append(audio.copy())
            positions.append(live.position)
            n = len(buffers)
            values = list(live.state)
            if n == 12:
                values[2] = .75
            if n == 48:
                values[8] = 5
            if n == 84:
                values[3] = 75
            live.state = tuple(values)
            if n == 104:
                live.stop()
            time.sleep(BLOCK / RATE)

        with patch("sounddevice.OutputStream") as stream:
            output = stream.return_value
            output.write.side_effect = capture
            live.run()
            stream.assert_called_once()
            output.start.assert_called_once()
            output.close.assert_called_once()
        self.assertEqual(len(buffers), 104)
        self.assertTrue(np.all(np.diff(positions) > 0))
        self.assertAlmostEqual(positions[47]-positions[37], 10*BLOCK*.75)
        for i, expected in ((32, 440), (68, 440 * 2**(5/12))):
            sample = np.vstack(buffers[i:i+16])[:, 0]
            peak = np.argmax(abs(np.fft.rfft(sample*np.hanning(len(sample)))))
            self.assertAlmostEqual(peak*RATE/len(sample), expected, delta=4)
        self.assertGreater(min(np.std(b) for b in buffers), .01)

    def test_live_reverb_keeps_the_tail_when_enabled_mid_note(self):
        from v3_live import BLOCK, LivePreview, RATE
        # Switch on the room just after the only input impulse. A reset at
        # the change would lose the reflected signal entirely.
        data = np.zeros((BLOCK*8, 2), dtype=np.float32)
        data[BLOCK-50] = .5
        sf.write(self.track, data, RATE)
        state = (0, len(data)/RATE, 1, 0, 0, 0, 0, 0, 0, 0, False, False, False)
        live = LivePreview(self.track, state)
        audio = []

        def enable_room(block):
            audio.append(block)
            live.state = state[:3] + (80,) + state[4:]

        with patch("sounddevice.OutputStream") as stream:
            stream.return_value.write.side_effect = enable_room
            live.run()
            stream.return_value.stop.assert_called_once()
        self.assertGreater(np.max(abs(np.vstack(audio[2:]))), .001)
