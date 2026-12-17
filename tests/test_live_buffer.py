"""Exercise live preview buffering with real FFmpeg and no audio hardware."""
from pathlib import Path
import tempfile
import time
import unittest

import numpy as np
import soundfile as sf

import downloader
from v3_live import BLOCK, BUFFER_FRAMES, RATE, _Voice


@unittest.skipUnless(downloader.find_helper("ffmpeg", include_path=True), "Requires FFmpeg")
class LiveBufferTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "stereo.wav"
        # Deliberately uneven length to exercise the final partial block.
        self.data = np.random.default_rng(7).uniform(-.3, .3, (RATE*4+137, 2)).astype("float32")
        sf.write(self.path, self.data, RATE, subtype="FLOAT")
        self.voice = _Voice(self.path, 0, (1, 0))
        self.addCleanup(self.close_decoder)

    def close_decoder(self):
        self.voice.close()
        self.voice.thread.join(5)
        self.assertFalse(self.voice.thread.is_alive())

    def wait_for(self, end):
        deadline = time.monotonic() + 5
        while self.voice.ready < end and not self.voice.done.wait(.001):
            self.assertLess(time.monotonic(), deadline)
        self.assertIsNone(self.voice.error)
        self.assertGreaterEqual(self.voice.ready, end)

    def test_backpressure_and_close_with_full_buffer(self):
        self.wait_for(BUFFER_FRAMES)
        self.assertFalse(self.voice.done.wait(.05))
        self.assertEqual(self.voice.ready, BUFFER_FRAMES)
        self.assertLess(BUFFER_FRAMES, RATE)

    def test_wrapped_samples_follow_original_exactly(self):
        for start in range(0, len(self.data), BLOCK-17):
            end = min(start + BLOCK-17, len(self.data))
            index = self.voice.index(start)
            self.wait_for(end)
            np.testing.assert_array_equal(self.voice.samples(index, end-start), self.data[start:end])
        self.assertTrue(self.voice.done.wait(3))
