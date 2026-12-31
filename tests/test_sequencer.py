"""Shared-timeline scheduling behavior without audio hardware or sleeps."""
from dataclasses import replace
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from vcpi import deps
from vcpi.link import LinkSync
from vcpi.patterns import TICKS_PER_BEAT as PPQ
from vcpi.sequencer import Sequencer, midi_to_note_name, note_name_to_midi
from vcpi.timeline import MusicalTimeline


class _SequencerFixture(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.events = []
        self.timeline = MusicalTimeline(LinkSync(), clock=lambda: self.now)
        engine = SimpleNamespace(
            running=True,
            tracks=[SimpleNamespace(generation=index + 10, source_type="pd") for index in range(8)],
            enqueue_midi=lambda track, message, generation=None:
                self.events.append((self.now, track, message, generation)),
        )
        self.seq = Sequencer(SimpleNamespace(engine=engine, timeline=self.timeline))
        self.addCleanup(self.seq.stop)

    def tick(self, when=None):
        if when is not None:
            self.now = when
        return self.seq._tick(self.timeline.snapshot(), deps.mido)

    def ons(self, track=0):
        return [(time, message.note) for time, ti, message, _ in self.events
                if ti == track and message.type == "note_on"]

    def offs(self, track=0):
        return [(time, message.note) for time, ti, message, _ in self.events
                if ti == track and message.type == "note_off"]


class PatternLaunchTests(_SequencerFixture):
    def setUp(self):
        super().setUp()
        self.tracks = self.seq._host.engine.tracks
        self.tracks[0].source_type = "vcv"
        self.tracks[2].source_type = "deck"
        self.tracks[3].source_type = "loop"
        self.tracks[4] = None

    def phrase(self, name, beats, *notes, track=1):
        self.seq.set_phrase(track, name, beats * PPQ, [
            (int(start * PPQ), pitch, int(length * PPQ), velocity)
            for start, pitch, length, velocity in notes
        ])

    def launch(self, name):
        with patch.object(self.seq, "start"):
            self.seq.queue_pattern(name)

    def test_partial_launch_keeps_three_bar_phrase_phase_and_releases_chord(self):
        self.phrase("chord", 8, (0, 60, 6, 90), (0, 64, 6, 80))
        self.phrase("bass", 12, (0, 48, 1, 100), (4, 50, 1, 100), (8, 52, 1, 100), track=2)
        self.seq.set_pattern("groove", [(1, "chord"), (2, "bass")])
        self.seq.set_pattern("break", [(1, None)])
        self.now = 0.25
        self.launch("groove")
        self.tick(1.99)
        self.assertEqual(self.events, [])
        self.tick(2)
        self.assertEqual(self.ons(), [(2, 60), (2, 64)])
        self.assertEqual(self.ons(1), [(2, 48)])
        self.assertEqual([msg.velocity for _, t, msg, _ in self.events if t == 0], [90, 80])
        self.tick(2.5)
        self.launch("break")
        self.tick(4)
        self.tick(4.5)
        self.tick(6)
        self.tick(6.5)
        self.tick(8)
        self.assertEqual(self.offs(), [(4, 60), (4, 64)])
        self.assertEqual(self.ons(1), [(2, 48), (4, 50), (6, 52), (8, 48)])
        self.assertEqual({track for _, track, _, _ in self.events}, {0, 1})

    def test_rejects_non_instrument_targets_and_rejects_entire_changed_launch(self):
        self.phrase("note", 4, (0, 60, 1, 100))
        with self.assertRaisesRegex(ValueError, "Unknown phrase: note on track 2"):
            self.seq.set_pattern("wrong-track", [(2, "note")])
        self.phrase("note", 4, (0, 48, 1, 100), track=2)
        self.seq.set_pattern("good", [(1, "note"), (2, "note")])
        self.launch("good")
        for track in (3, 4, 5):
            with self.subTest(track=track):
                self.seq.set_pattern("bad", [(1, "note"), (track, None)])
                with self.assertRaisesRegex(ValueError, "must have a VCV or Pd"):
                    self.launch("bad")
                self.assertEqual(self.seq.launcher_view()["queued"]["name"], "good")
        self.tracks[1] = self.tracks[3]
        self.tick(2)
        self.assertEqual(self.events, [])
        self.assertIn("track 2 changed", self.seq.launcher_view()["notice"])

    def test_replace_and_cancel_queue_without_changing_active_phrase(self):
        self.phrase("first", 4, (0, 60, 3, 100))
        self.phrase("second", 4, (0, 62, 3, 100))
        self.seq.set_pattern("a", [(1, "first")])
        self.seq.set_pattern("b", [(1, "second")])
        self.launch("a")
        self.launch("b")
        self.tick(2)
        self.launch("a")
        self.assertTrue(self.seq.cancel_pattern())
        self.tick(4)
        self.assertEqual(self.ons(), [(2, 62), (4, 62)])
        self.assertIsNone(self.seq.launcher_view()["queued"])

    def test_stop_and_continue_does_not_replay_chord_or_backfill_expired_gates(self):
        self.phrase("part", 4, (0, 60, 2, 100), (0, 64, 3, 100), (3, 67, 0.25, 100))
        self.seq.set_pattern("set", [(1, "part")])
        self.launch("set")
        self.tick(2)
        self.tick(2.25)
        self.timeline.stop()
        self.timeline.resume()
        self.tick()
        self.tick(3.75)
        self.assertEqual(self.ons(), [(2, 60), (2, 64)])
        self.assertEqual(self.offs(), [(2.25, 60), (2.25, 64)])
        self.tick(4)
        self.assertEqual(self.ons()[-2:], [(4, 60), (4, 64)])

    def test_edit_publishes_next_bar_and_leaves_other_phase_intact(self):
        self.phrase("a", 8, (0, 60, 8, 100))
        self.phrase("a", 12, (2, 48, 1, 100), (6, 50, 1, 100), track=2)
        self.seq.set_pattern("set", [(1, "a"), (2, "a")])
        self.launch("set")
        self.tick(2)
        self.tick(3)
        self.phrase("a", 8, (0, 62, 8, 100))
        self.tick(3.99)
        self.assertEqual(self.offs(), [])
        self.tick(4)
        self.tick(5)
        self.assertEqual(self.offs(), [(4, 60)])
        self.assertEqual(self.ons(), [(2, 60), (4, 62)])
        self.assertEqual(self.ons(1), [(3, 48), (5, 50)])

    def test_pending_launch_rebases_after_transport_reset(self):
        self.phrase("a", 4, (0, 60, 1, 100))
        self.seq.set_pattern("set", [(1, "a")])
        self.tick(10.2)
        self.launch("set")
        self.timeline.start()
        self.tick(10.2)
        self.tick(12.19)
        self.assertEqual(self.events, [])
        self.tick(12.2)
        self.assertEqual(self.ons(), [(12.2, 60)])

    def test_unavailable_audio_defers_launch_to_another_bar(self):
        self.phrase("a", 4, (0, 60, 2, 100))
        self.seq.set_pattern("set", [(1, "a")])
        self.launch("set")
        self.seq._host.engine.running = False
        self.tick(2)
        self.seq._host.engine.running = True
        self.tick(2.25)
        self.assertEqual(self.events, [])
        self.tick(4)
        self.assertEqual(self.ons(), [(4, 60)])

    def test_cut_releases_only_the_selected_phrase_and_keeps_clock_running(self):
        self.phrase("chord", 4, (0, 60, 4, 100), (0, 64, 4, 100))
        self.phrase("bass", 4, (0, 48, 4, 100), track=2)
        self.seq.set_pattern("groove", [(1, "chord"), (2, "bass")])
        self.launch("groove")
        self.tick(2)
        self.seq.detach_track(0)
        self.assertEqual(self.offs(), [(2, 60), (2, 64)])
        self.assertEqual(self.offs(1), [])
        self.tick(4)
        self.assertEqual(self.ons(), [(2, 60), (2, 64)])
        self.assertEqual(self.ons(1), [(2, 48), (4, 48)])
        self.assertTrue(self.timeline.running)

    def test_backward_clock_handover_keeps_active_phrase_in_phase_without_replay(self):
        self.phrase("a", 8, (0, 60, 2, 100), (1, 62, 1, 100), (5, 65, 1, 100))
        self.seq.set_pattern("set", [(1, "a")])
        self.now = 49.5
        self.launch("set")
        self.tick(50)  # First note at beat 100.
        before = self.timeline.snapshot()
        self.seq._tick(replace(before, beat=8, revision=before.revision + 1, revision_beat=8), deps.mido)
        self.seq._tick(before, deps.mido)
        self.assertEqual(self.ons(), [(50, 60)])
        self.assertEqual(self.offs(), [(50, 60)])
        self.now = 50.5
        self.seq._tick(replace(before, beat=9, revision=before.revision + 1, revision_beat=8), deps.mido)
        self.assertEqual(self.ons()[-1], (50.5, 65))


class NoteNamesTests(unittest.TestCase):
    def test_octave_crossing_accidentals(self):
        notes = ("Cb4", "B#4", "cb", "b#", "Cb0", "B#8")
        self.assertEqual([midi_to_note_name(note_name_to_midi(note)) for note in notes],
                         ["B3", "C5", "B3", "C5", "B-1", "C9"])
        for note in ("Cb-1", "B#9"):
            with self.subTest(note=note), self.assertRaisesRegex(ValueError, "out of range"):
                note_name_to_midi(note)


if __name__ == "__main__":
    unittest.main()
