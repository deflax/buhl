"""Sample-exact recording and WAV alignment without an audio device."""
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from vcpi.audio.backend import require_native


class LoopCaptureTests(unittest.TestCase):
    rate, frames = 44100, 64

    def setUp(self):
        self.native = require_native()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def capture(self):
        path = str(self.root / "input.mmap")
        writer = self.native.CueBuffer(path, self.frames, True)
        device = self.native.MultiOutput([], self.rate, self.frames, capture=[(writer, (3, 1))])
        self.addCleanup(device.stop)
        return device, self.native.CueBuffer(path, self.frames, False)

    def test_input_peak_uses_selected_channels_without_consuming_the_take(self):
        device, reader = self.capture()
        self.assertIsNone(reader.capture_peak())
        reader.begin_recording()
        block = np.tile(np.array([0.125, 0.875, -0.25], np.float32), (self.frames, 1))
        device.capture_block(block)
        self.assertEqual(reader.capture_peak(), 0.25)
        output = np.empty((self.frames, 2), np.float32)
        self.assertEqual(reader.read_recording(output), self.frames)
        np.testing.assert_array_equal(output, block[:, [2, 0]])
        for _ in range(4):
            device.capture_block(np.zeros_like(block))
        self.assertEqual(reader.capture_peak(), 0)
        device.stop()
        self.assertIsNone(reader.capture_peak())

    def test_press_boundaries_exclude_earlier_and_later_blocks_across_wrap(self):
        device, reader = self.capture()
        blocks = np.arange(10 * self.frames * 3, dtype=np.float32).reshape(10, self.frames, 3) / 4096
        for block in blocks[:6]:
            device.capture_block(block)
        reader.begin_recording()
        output = np.full((4 * self.frames, 2), -1, dtype=np.float32)
        self.assertEqual(reader.read_recording(output), 0)
        device.capture_block(blocks[6])
        self.assertEqual(reader.read_recording(output[:11]), 11)
        for block in blocks[7:9]:
            device.capture_block(block)
        reader.end_recording()
        device.capture_block(blocks[9])
        self.assertEqual(reader.read_recording(output[11:]), 3 * self.frames - 11)
        self.assertEqual(reader.read_recording(output), 0)
        np.testing.assert_array_equal(output[:3 * self.frames], blocks[6:9].reshape(-1, 3)[:, [2, 0]])
        np.testing.assert_array_equal(output[3 * self.frames:], -1)

    def test_reset_and_overrun_invalidate_take_until_rearmed(self):
        device, reader = self.capture()
        output = np.empty((self.frames, 2), np.float32)
        block = np.full((self.frames, 3), 0.125, np.float32)
        reader.begin_recording()
        device.stop()  # Even a reset at the same head, with no samples yet.
        with self.assertRaisesRegex(RuntimeError, "reset"):
            reader.read_recording(output)
        reader.begin_recording()
        for _ in range(9):
            device.capture_block(block)
        with self.assertRaisesRegex(RuntimeError, "overrun"):
            reader.read_recording(output)
        reader.begin_recording()
        device.capture_block(block)
        self.assertEqual(reader.read_recording(output), self.frames)
        np.testing.assert_array_equal(output, 0.125)

    def test_reject_implicit_output_copies_without_consuming_input(self):
        device, reader = self.capture()
        reader.begin_recording()
        device.capture_block(np.full((self.frames, 3), 0.5, np.float32))
        output = np.empty((self.frames, 2), np.float32)
        for invalid in (output[::2], np.empty(output.shape, np.float64), output.ravel()):
            with self.assertRaises((TypeError, ValueError)):
                reader.read_recording(invalid)
        self.assertEqual(reader.read_recording(output), self.frames)
        np.testing.assert_array_equal(output, 0.5)

    def test_wav_preserves_downbeat_and_stereo_samples(self):
        audio = np.arange(60, dtype=np.float32).reshape(-1, 2) / 64
        path = self.root / "take.tmp"
        audio.flags.writeable = False
        self.native.save_loop(str(path), audio, self.rate)
        wav = path.read_bytes()
        self.assertEqual(wav[:4], b"RIFF")
        self.assertEqual(struct.unpack_from("<I", wav, 4)[0], len(wav) - 8)
        self.assertEqual(wav[8:16], b"WAVEfmt ")
        self.assertEqual(struct.unpack_from("<HHI", wav, 20), (3, 2, self.rate))
        data = wav.index(b"data", 36)
        self.assertEqual(struct.unpack_from("<I", wav, data + 4)[0], audio.nbytes)
        saved = np.frombuffer(wav, "<f4", offset=data + 8).reshape(-1, 2)
        np.testing.assert_array_equal(saved, audio)

    def test_wav_does_not_overwrite_existing_take(self):
        audio = np.zeros((64, 2), np.float32)
        path = self.root / "silence.wav"
        self.native.save_loop(str(path), audio, self.rate)
        silence = path.read_bytes()
        audio[17:25] = 0.75
        with self.assertRaises(RuntimeError):
            self.native.save_loop(str(path), audio, self.rate)
        self.assertEqual(path.read_bytes(), silence)
