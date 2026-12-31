"""Loop takes through the capture ring, daemon commands, and deck playback."""

import io
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import patch

import numpy as np

from vcpi.audio.backend import require_native
from vcpi.commands.cli import HostCLI
from vcpi.deck_bank import make_catalog
from vcpi.host import VcpiCore


class LoopRecordingTests(unittest.TestCase):
    root: Path
    native: Any
    rate = 8000
    bpm = 384
    duration = 16 * 60 / bpm

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="vcpi-loop-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.native = require_native()

    def test_rec_toggles_the_original_track_and_syncs_the_actual_take(self):
        block = 256
        host = VcpiCore(sample_rate=self.rate, buffer_size=block,
                        session_path=str(self.root / "session.json"))
        self.addCleanup(host.shutdown, save=False)
        host._stop_deck_clock()
        host.timeline.bpm = 150
        host.loop_recorder.directory = self.root / "loops"
        output = io.StringIO()
        cli = HostCLI(host, stdout=output, owns_host=False)

        cli.onecmd("track 1 loop")
        cli.onecmd('track 2 loop --name "Synth loop"')
        cli.onecmd("focus 2")
        cli.onecmd("rec")
        self.assertIn("Loop track 2 has no active input", output.getvalue())
        self.assertEqual(host._loaded_track(1).deck["state"], "empty")
        host.engine.set_track_state(1, gain=0.36, eq_mid=2)
        worker = host._loaded_track(1).worker_pid

        path = str(self.root / "capture")
        writer = self.native.CueBuffer(path, block, True)
        adc = self.native.MultiOutput([], self.rate, block, [(writer, (2, 1))])
        frame = 0
        period = 3840  # 125 BPM at 8 kHz, independent of the 150 BPM mix.
        bar = 4 * period
        start = 3 * block - 27  # The first kick is already in the capture ring at Rec.
        second_start = start + bar + 2200
        pcm = np.zeros((second_start + 2 * bar + 6000, 2), dtype=np.float32)
        pcm[400:440] = 0.9  # Loud non-grid pickup just ahead of the first kick.
        for first, beats in ((start, 4), (second_start, 8)):
            pcm[first:first + beats * period] = (0.03, -0.07)
            for beat in range(beats):
                attack = first + beat * period
                if first == second_start and beat:
                    attack += 160  # Later hits agree the first detected transient is early.
                pcm[attack:attack + 80] = (0.65, -0.5) if beat % 4 == 0 else (0.26, -0.3)
        pad_start = second_start + 2 * bar + 2200
        pcm[pad_start:] = (0.18, -0.10)

        def finish_until(predicate):
            deadline = time.monotonic() + 3
            while True:
                host.loop_recorder.poll()
                track = host._loaded_track(1)
                if predicate(track):
                    return track
                self.assertLess(time.monotonic(), deadline, host.loop_recorder.status)
                time.sleep(0.005)

        def capture_until(end):
            nonlocal frame
            while frame < end:
                adc.capture_block(pcm[frame:frame + block])
                frame += block
                time.sleep(0.003)

        capture = {0: (path, None), 1: (path, 25.0)}
        with patch.object(host.outputs, "loop_capture", side_effect=capture.get):
            capture_until(3 * block)
            cli.onecmd("focus 3")
            cli.onecmd("rec")
            self.assertIn("Focused track 3 is not a loop track", output.getvalue())
            cli.onecmd("focus 2")
            host.midi.beatstep.on_midi(([0xF0, 0x7F, 0x7F, 0x06, 0x06, 0xF7], 0))
            cli.onecmd("focus 1")
            host.poll_beatstep_record()
            self.assertIn("Recording track 2.", host.loop_recorder.status)
            # Press a little early; the automatic tail still captures the whole bar.
            capture_until(start + bar - 360)
            self.assertEqual(host._loaded_track(1).deck["state"], "empty")
            cli.onecmd("rec status")
            self.assertIn("Recording track 2.", output.getvalue())
            cli.onecmd("rec")
            self.assertIn("Analyzing and saving loop for track 2.", output.getvalue())
            self.assertEqual(host._loaded_track(1).deck["state"], "empty")
            capture_until(start + bar + 1300)
            first = finish_until(lambda track: track.deck["play"])
            self.assertTrue(first.deck["sync"])
            self.assertAlmostEqual(first.deck["duration"], bar / self.rate)
            self.assertAlmostEqual(first.deck["bpm"], 125)
            self.assertEqual(first.deck["phase_offset"], 0)
            self.assertIn("Input latency 25.0 ms (0.062 beats @ 150 BPM)", host.loop_recorder.status)
            first_file = Path(first.deck["tracks"][0]["path"])
            wav = first_file.read_bytes()
            take = np.frombuffer(wav, "<f4", offset=wav.index(b"data", 36) + 8).reshape(-1, 2)
            self.assertEqual(len(take), bar)
            np.testing.assert_array_equal(take[:-40], pcm[start:start + bar - 40, ::-1])
            np.testing.assert_array_equal(take[-1], pcm[start - 1, ::-1])
            self.assertLess(float(np.max(np.abs(np.diff(take[-41:], axis=0)))), 0.01)

            capture_until(second_start - 256)
            host.loop_recorder.set_input_boost(1, 12)
            cli.onecmd("focus 2")
            cli.onecmd("rec")
            capture[1] = (path, None)  # Keep the reference from when this take started.
            capture_until(second_start + 2 * bar + 180)
            self.assertEqual(host._loaded_track(1).deck["tracks"][0]["path"], str(first_file))
            cli.onecmd("focus 1")
            host.midi.beatstep.on_midi(([0xF0, 0x7F, 0x7F, 0x06, 0x06, 0xF7], 0))
            host.poll_beatstep_record()
            capture_until(second_start + 2 * bar + 1600)
            second = finish_until(lambda track: track.deck["tracks"][0]["path"] != str(first_file))
            second_file = Path(second.deck["tracks"][0]["path"])
            boosted = second_file.read_bytes()
            boosted_take = np.frombuffer(boosted, "<f4", offset=boosted.index(b"data", 36) + 8)
            self.assertAlmostEqual(float(boosted_take.max()), 0.65 * 10 ** (12 / 20), places=5)
            self.assertEqual([entry["path"] for entry in second.deck["tracks"]],
                             [str(second_file), str(first_file)])
            self.assertEqual(second.deck["track_id"], second.deck["tracks"][0]["id"])
            output.seek(0)
            output.truncate()
            cli.onecmd("rec status")
            self.assertRegex(output.getvalue(), r"Saved · T2 · 2 bars · \d+\.\d BPM · phase \+0\.\d{3} beats")
            self.assertIn("Input latency 25.0 ms", output.getvalue())
            self.assertTrue(output.getvalue().strip().endswith(second_file.name))

            cli.onecmd("rec")
            capture_until(second_start + 2 * bar + 3800)
            cli.onecmd("rec")  # A beatless pad must not replace the good synced take.
            capture_until(second_start + 2 * bar + 5200)
            finish_until(lambda _: host.loop_recorder.progress is None)
            self.assertIn("unquantized", host.loop_recorder.status)
            self.assertEqual([entry["path"] for entry in host._loaded_track(1).deck["tracks"]],
                             [str(second_file), str(first_file)])
            self.assertNotIn("Input latency", host.loop_recorder.status)

        raw_file, = set(host.loop_recorder.directory.iterdir()) - {first_file, second_file}
        self.assertIn(raw_file.name, host.loop_recorder.status)
        wav = raw_file.read_bytes()
        raw = np.frombuffer(wav, "<f4", offset=wav.index(b"data", 36) + 8).reshape(-1, 2)
        np.testing.assert_array_equal(raw[-block:], pcm[pad_start:pad_start + block, ::-1])
        self.assertEqual(host._loaded_track(0).deck["state"], "empty")
        self.assertAlmostEqual(second.deck["duration"], 2 * bar / self.rate, delta=0.015)
        self.assertAlmostEqual(second.deck["bpm"], 125, delta=0.6)
        self.assertAlmostEqual(second.deck["phase_offset"], 0.028, delta=0.008)
        self.assertTrue(second.deck["sync"])
        self.assertEqual((second.worker_pid, second.name, second.source_type), (worker, "Synth loop", "loop"))
        self.assertAlmostEqual(second.gain, 0.36)
        self.assertAlmostEqual(second.eq_mid, 2)

        cli.onecmd("set 2 bar_offset -1")
        self.assertEqual(host._loaded_track(1).plugin.values["bar_offset"], -1)

        host.save_session()
        host.restore_session(start_audio=False)
        empty, restored = host._loaded_track(0), host._loaded_track(1)
        self.assertEqual(restored.source_type, "loop")
        self.assertTrue(restored.deck["play"])
        self.assertEqual(restored.deck["tracks"][0]["path"], str(second_file))
        self.assertEqual(restored.plugin.values["bar_offset"], -1)
        self.assertEqual(restored.plugin.values["phase_offset"], second.deck["phase_offset"])
        self.assertEqual((empty.source_type, empty.deck["state"]), ("loop", "empty"))

        # A fresh source discovers both usable WAVs without using session state.
        # Neither the raw recording nor copies attributed to other tracks belong.
        other_track = host.loop_recorder.directory / second_file.name.replace("-track-2-", "-track-12-")
        other_track.write_bytes(second_file.read_bytes())
        second_file.with_suffix(".part").write_bytes(second_file.read_bytes())
        raw_for_track = raw_file.name.replace("-track-1-", "-track-2-")
        (host.loop_recorder.directory / raw_for_track).write_bytes(raw_file.read_bytes())
        cli.onecmd('track 2 loop --name "Reopened loop"')
        reopened = host._loaded_track(1)
        self.assertEqual([entry["path"] for entry in reopened.deck["tracks"]],
                         [str(second_file), str(first_file)])
        self.assertFalse(reopened.deck["play"])
        self.assertAlmostEqual(reopened.deck["phase_offset"], second.deck["phase_offset"])
        cli.onecmd("set 2 index 2")
        requested = finish_until(lambda track: track.deck["requested_track_id"] == track.deck["tracks"][1]["id"])
        self.assertAlmostEqual(requested.deck["song_bpms"][requested.deck["requested_track_id"]], 125)
        # Without an output renderer, the request is visible but cannot commit.
        cli.onecmd("track 2 loop")
        selected = host._loaded_track(1)

        # A usable recording at an incompatible mix tempo still refreshes the
        # list without loading over the selected take.
        use_later = host.loop_recorder.directory / ("20990101-000000-track-2-" + "f" * 32 + "-bpm-125-phase-0.wav")
        use_later.write_bytes(first_file.read_bytes())
        host.timeline.bpm = 300
        target = SimpleNamespace(index=1, generation=selected.generation)
        status = host.loop_recorder._publish(target, use_later, 125, 4, 0)
        updated = host._loaded_track(1)
        self.assertIn("125.0 BPM · outside sync range", status)
        self.assertEqual(updated.deck["track_id"], selected.deck["track_id"])
        self.assertFalse(updated.deck["play"])
        self.assertEqual([entry["path"] for entry in updated.deck["tracks"]],
                         [str(use_later), str(second_file), str(first_file)])

        second_file.unlink()
        cli.onecmd("track 2 loop")
        self.assertEqual([entry["path"] for entry in host._loaded_track(1).deck["tracks"]],
                         [str(use_later), str(first_file)])

    def test_empty_deck_promotes_in_place_and_wraps_the_whole_take(self):
        block = 256
        plugin = self.native.Plugin(make_catalog("empty", [], loop_source=True), self.rate, block, "deck")
        transport = self.native.Transport(str(self.root / "transport"), block, True)
        runner = self.native.TrackRunner(transport, plugin, self.rate, block)
        self.addCleanup(runner.shutdown)
        np.testing.assert_array_equal(runner.render_once(), 0)

        path = self.root / "loop.wav"
        entry = {"id": "take", "path": str(path), "title": "Take", "loop_bpm": self.bpm}
        catalog = make_catalog("take", [entry], loop_source=True, play=True)
        with self.assertRaises((ValueError, RuntimeError)):
            plugin.update_deck_catalog(catalog)
        np.testing.assert_array_equal(runner.render_once(), 0)
        samples = np.full((round(self.rate * self.duration), 2), 0.25, dtype=np.float32)
        self.native.save_loop(str(path), samples, self.rate)
        plugin.update_deck_catalog(catalog)
        before = plugin.deck_status()
        self.assertEqual((before["track_id"], before["position"], before["beat_offset"]), ("take", 0, 0))
        for _ in range(len(samples) // block * 3):
            runner.render_once()
        self.assertGreater(plugin.deck_status()["song_wraps"], 1)
        audio = runner.render_once()
        self.assertGreater(float(audio.min()), 0.2)
        self.assertLess(float(audio.max()), 0.3)

    def test_synced_take_repeats_at_a_fixed_rate_and_rejoins_a_shifted_clock(self):
        block, source_bpm, mix_bpm = 128, 125, 150
        beat_frames = 60 * self.rate // source_bpm
        bar_frames = 4 * beat_frames
        path = self.root / "pulsed-loop.wav"
        samples = np.full((bar_frames, 2), 0.2, dtype=np.float32)
        samples[120:200] = 0.75
        self.native.save_loop(str(path), samples, self.rate)
        entry = {"id": "pulses", "path": str(path), "title": "Pulse take", "loop_bpm": source_bpm}
        plugin = self.native.Plugin(make_catalog("pulses", [entry], loop_source=True, play=True),
                                    self.rate, block, "deck")
        transport = self.native.Transport(str(self.root / "transport"), block, True)
        runner = self.native.TrackRunner(transport, plugin, self.rate, block)
        self.addCleanup(runner.shutdown)
        sampled_at = time.monotonic()
        start_beat = -0.025
        plugin.set_deck_clock(mix_bpm, start_beat, sampled_at)
        expected_speed = mix_bpm / source_bpm

        def render(seconds):
            chunks = []
            for i in range(round(seconds * self.rate / block)):
                chunks.append(runner.render_once()[:, 0])
                status = plugin.deck_status()
                self.assertTrue(status["sync_active"])
                self.assertAlmostEqual(status["playback_speed"], expected_speed, places=7)
                if i % 4 == 0:
                    time.sleep(0.0005)
            return np.concatenate(chunks)

        # Send a small phase step while rendered time is still close to wall
        # time, so it is below the ordinary deck's hard-snap threshold.
        render(0.064)
        refreshed_at = time.monotonic()
        stepped_beat = start_beat + (refreshed_at - sampled_at) * mix_bpm / 60 + 0.055
        plugin.set_deck_clock(mix_bpm, stepped_beat, refreshed_at)
        self.assertGreater(float(render(0.7).min()), 0.1)
        self.assertLess(abs(plugin.deck_status()["beat_phase_error"]), 0.006)

        audio = render(6.5)
        pulses = np.flatnonzero(np.diff((audio > 0.65).astype(np.int8), prepend=0) > 0)
        self.assertEqual(len(pulses), 4)
        np.testing.assert_allclose(np.diff(pulses), bar_frames / expected_speed, atol=1)
        self.assertGreater(float(audio.min()), 0.1)

    def test_first_take_and_replacement_enter_on_bar_not_quarter_note(self):
        block = 128
        plugin = self.native.Plugin(make_catalog("empty", [], loop_source=True), self.rate, block, "deck")
        transport = self.native.Transport(str(self.root / "transport"), block, True)
        runner = self.native.TrackRunner(transport, plugin, self.rate, block)
        self.addCleanup(runner.shutdown)
        beat_frames = round(60 * self.rate / self.bpm)
        entries = []

        def publish(name, value, phase=0):
            path = self.root / f"{name}.wav"
            self.native.save_loop(str(path), np.full((4 * beat_frames, 2), value, np.float32), self.rate)
            entries.insert(0, {"id": name, "path": str(path), "title": name, "loop_bpm": self.bpm})
            plugin.update_deck_catalog(make_catalog(
                name, entries, loop_source=True, play=True, sync=True, phase_offset=phase))

        plugin.set_deck_clock(320, 1.25, time.monotonic())
        publish("first", 0.25)
        for _ in range(29):  # Pass beats 2 and 3 while remaining short of beat 4.
            np.testing.assert_array_equal(runner.render_once(), 0)
        for _ in range(18):
            audio = runner.render_once()
        self.assertGreater(float(audio.min()), 0.2)
        self.assertAlmostEqual(plugin.deck_status()["playback_speed"], 320 / self.bpm, delta=0.01)

        publish("next", -0.25, phase=0.25)
        queued = plugin.deck_status()
        self.assertEqual((queued["track_id"], queued["position"], queued["state"]), ("next", 0, "loading"))
        self.assertEqual(queued["song_bpms"], {"first": self.bpm, "next": self.bpm})
        self.assertGreater(queued["song_states"]["first"]["position"], 0)
        for _ in range(19):  # The old take should still be audible past beat 5.
            self.assertGreater(float(runner.render_once().min()), 0.2)
        # The incoming phase starts its audio before beat 8, not at beat 8.
        for _ in range(12):
            audio = runner.render_once()
        self.assertLess(float(audio.max()), -0.2)
        self.assertEqual(plugin.deck_status()["track_id"], "next")

    def test_bar_offset_moves_whole_beats_at_a_live_boundary_in_both_directions(self):
        block, beat_frames = 128, 1280
        bpm = self.rate * 60 / beat_frames
        path = self.root / "beats.wav"
        levels = np.repeat(np.array([0.1, 0.2, 0.3, 0.4], dtype=np.float32), beat_frames)
        self.native.save_loop(str(path), np.repeat(levels[:, None], 2, axis=1), self.rate)
        entry = {"id": "beats", "path": str(path), "title": "Beat markers", "loop_bpm": bpm}
        plugin = self.native.Plugin(
            make_catalog("beats", [entry], loop_source=True, play=True, sync=True), self.rate, block, "deck")
        transport = self.native.Transport(str(self.root / "transport"), block, True)
        runner = self.native.TrackRunner(transport, plugin, self.rate, block)
        self.addCleanup(runner.shutdown)
        plugin.set_deck_clock(bpm, 0, time.monotonic())

        def render(blocks):
            audio = [runner.render_once() for _ in range(blocks)]
            self.assertGreater(float(np.min(np.concatenate(audio)[40:])), 0.05)
            return float(audio[-1].mean())

        # Two blocks either side of each boundary; allow the short blend, not a tempo ramp.
        self.assertAlmostEqual(render(5), 0.1, delta=0.005)
        plugin.set_parameter("bar_offset", -1)
        self.assertAlmostEqual(render(3), 0.1, delta=0.005)
        self.assertAlmostEqual(render(4), 0.3, delta=0.005)
        plugin.set_parameter("bar_offset", 1)
        self.assertAlmostEqual(render(10), 0.2, delta=0.005)
        plugin.set_parameter("bar_offset", -1)
        self.assertAlmostEqual(render(10), 0.1, delta=0.005)  # Shift forward through the take's wrap.
        plugin.set_parameter("bar_offset", 0)
        self.assertAlmostEqual(render(10), 0.1, delta=0.005)
        self.assertAlmostEqual(plugin.deck_status()["playback_speed"], 1, delta=0.005)
        for invalid in (-4, 4, 1.5):
            with self.subTest(value=invalid), self.assertRaisesRegex(ValueError, "bar_offset"):
                plugin.set_parameter("bar_offset", invalid)

        # A saved three-beat delay launches beat one on beat four, not on
        # the very next quarter note after the clock becomes available.
        restored = self.native.Plugin(
            make_catalog("beats", [entry], loop_source=True, play=True, sync=True, bar_offset=3),
            self.rate, block, "deck")
        restored_transport = self.native.Transport(str(self.root / "restored-transport"), block, True)
        restored_runner = self.native.TrackRunner(restored_transport, restored, self.rate, block)
        self.addCleanup(restored_runner.shutdown)
        np.testing.assert_array_equal(restored_runner.render_once(), 0)
        restored.set_deck_clock(bpm, 1.25, time.monotonic())
        for _ in range(16):
            np.testing.assert_array_equal(restored_runner.render_once(), 0)
        for _ in range(4):
            audio = restored_runner.render_once()
        self.assertAlmostEqual(float(audio.mean()), 0.1, delta=0.005)
