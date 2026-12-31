"""Exercise phrase capture from generic and dedicated MIDI through the panel protocol."""

import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from _test_context import enter_context
from vcpi.commands.sequencer_panel import SEQUENCER_PANEL_REQUEST, sequencer_panel_request
from vcpi.deps import HAS_MIDO, mido
from vcpi.host import VcpiCore
from vcpi.link import LinkSync
from vcpi.midi_ports import MidiPorts
from vcpi.models import InstrumentTrack, NUM_TRACKS, ScreenPages, TrackFocus
from vcpi.sequencer import Sequencer
from vcpi.server import VcpiServer, _CommandRequest
from vcpi.sessions import persistence
from vcpi.timeline import MusicalTimeline


@unittest.skipUnless(HAS_MIDO, "MIDI ingress requires mido")
class PhraseRecordingTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.timeline = MusicalTimeline(LinkSync(), clock=lambda: self.now)
        self.engine = SimpleNamespace(running=True, enqueue_midi=Mock(), channel_map={0: 0, 1: 1, 2: 2, 3: 3}, tracks=[
            SimpleNamespace(name="Lead", source_type="pd", generation=11),
            SimpleNamespace(name="Bass", source_type="vcv", generation=22),
            SimpleNamespace(name="Deck", source_type="deck", generation=33),
            SimpleNamespace(name="Loop", source_type="loop", generation=44),
            *([None] * (NUM_TRACKS - 4)),
        ])
        self.focus = TrackFocus()
        self.ports = MidiPorts(self.engine, self.timeline, self.focus, ScreenPages(), None)
        self.addCleanup(self.ports.close)
        root = Path(enter_context(self, TemporaryDirectory()))
        self.host = SimpleNamespace(engine=self.engine, timeline=self.timeline, midi=self.ports,
                                    session_path=root / "session.json")
        self.seq = self.host.sequencer = Sequencer(self.host)
        self.addCleanup(self.seq.stop)
        self.server = VcpiServer(self.host, Path("unused.sock"))
        # Bypass the driver only: the production port code still creates the controller and wires its callback.
        with patch("vcpi.midi_ports.list_midi_input_ports", return_value=["Keys"]), \
                patch("vcpi.midi_ports.MidiInputController.port_name", "Keys"), \
                patch("vcpi.midi_ports.MidiInputController.open"):
            self.keys = self.ports.open_input("Keys")
        enter_context(self, patch("vcpi.midi_ports.MidiInputController.port_name", "Keys"))

    def send(self, time, *raw):
        self.now = time
        self.keys.on_midi((list(raw), 0))

    def connect_beatstep(self):
        enter_context(self, patch("vcpi.midi_ports.BeatStepProController.input_port_name", "BeatStep Pro"))
        self.engine.tracks[4] = SimpleNamespace(name="Pluck", source_type="pd", generation=55)

    def beatstep(self, *raw):
        self.ports.beatstep.on_midi((list(raw), 0))

    def record(self, action, *, client="A", **fields):
        if action == "arm":
            fields.setdefault("source", "generic")
        if action == "options":
            fields.setdefault("track", 1)
        payload = json.dumps({"record": action, **fields})
        result, _ = self.server._run_command(SEQUENCER_PANEL_REQUEST + " " + payload, client)
        assert result is not None
        return json.loads(result)["recording"]

    def saved_take(self, track, name="take-01"):
        take = self.record("read")
        self.assertEqual((take["state"], take["track"], take["name"]), ("saved", track, name))
        return self.seq.launcher_snapshot()["phrases"][str(track)][name]

    def test_records_only_routed_notes_in_window_and_clips_held_notes(self):
        self.assertEqual(self.record("options")["targets"], [
            {"track": 1, "name": "Lead", "source": "generic"},
            {"track": 2, "name": "Bass", "source": "generic"},
        ])
        for track in (3, 4, 5):
            with self.subTest(track=track), self.assertRaisesRegex(ValueError, "Choose a VCV or Pd"):
                self.record("arm", track=track, length=3840)
        self.assertEqual(self.record("arm", track=1, length=3840)["bar"], 2)
        self.send(1.75, 0x90, 55, 96)  # Before the boundary, still audible live.
        self.send(2, 0x90, 60, 83)
        self.send(2, 0x90, 64, 103)
        self.send(2.125, 0x80, 55, 20)
        self.send(2.125, 0x91, 61, 110)  # Routed to a different instrument.
        self.send(2.25, 0x90, 60, 0)  # Velocity-zero note on is a release.
        self.send(2.375, 0xB0, 64, 127)  # Damper still reaches the synth, not the take.
        self.send(2.5, 0x80, 64, 30)
        self.send(3.75, 0x90, 67, 70)
        self.send(4, 0x90, 69, 90)  # End is exclusive.
        self.assertEqual(self.seq.launcher_snapshot()["phrases"], {})  # No publication on the MIDI thread.
        self.assertEqual(self.saved_take(1)["notes"],
                         [[0, 60, 480, 83], [0, 64, 960, 103], [3360, 67, 480, 70]])
        sent = [(call.args[0], call.args[1].type) for call in self.engine.enqueue_midi.call_args_list]
        self.assertEqual(sent, [(0, "note_on"), (0, "note_on"), (0, "note_on"), (0, "note_off"),
                                (1, "note_on"), (0, "note_off"), (0, "control_change"), (0, "note_off"),
                                (0, "note_on"), (0, "note_on")])
        self.assertEqual(self.seq.launcher_snapshot()["patterns"], {})
        self.assertIsNone(self.seq.launcher_view()["queued"])

    def test_two_bar_pd_take_hands_off_to_launcher_while_beatstep_keeps_clocking(self):
        self.ports.close_input("Keys")
        self.connect_beatstep()
        self.engine.tracks[5:7] = self.engine.tracks[2:4]  # Deck and loop on SEQ2 and DRUM.
        self.assertEqual(self.record("options")["targets"], [
            {"track": 5, "name": "Pluck", "source": "beatstep"},
        ])
        for track in (1, 6, 7):
            with self.subTest(track=track), self.assertRaisesRegex(ValueError, "Choose a VCV or Pd"):
                self.record("arm", track=track, length=7680, source="beatstep")

        self.timeline.stop()
        for pulse in range(48):
            self.now = pulse / 48
            self.beatstep(0xF8)
        self.assertEqual(self.timeline.active_source, "beatstep")
        self.now = 1
        self.beatstep(0xFA)
        self.beatstep(0xF8)
        self.record("arm", track=5, length=7680, source="beatstep")
        events = {
            90: (0x90, 55, 87),  # Before the first downbeat.
            96: (0x90, 60, 85),
            98: (0x80, 55, 0),
            99: (0x91, 60, 83),  # Neither deck nor loop can be played from a lane.
            100: (0x99, 36, 90),
            101: (0xBF, 21, 127),  # CONTROL still changes focus.
            108: (0x90, 60, 0),
            192: (0x90, 67, 93),
            204: (0x80, 67, 44),
            282: (0x90, 64, 77),
            288: (0x90, 60, 85),  # Hardware loops, but the take does not.
            289: (0x80, 64, 0),
            300: (0x80, 60, 0),
        }
        for pulse in range(1, 301):
            self.now = 1 + pulse / 48
            self.beatstep(0xF8)
            if pulse in events:
                self.beatstep(*events[pulse])
        self.assertEqual(self.focus.snapshot()[0], 1)
        self.assertEqual(self.saved_take(5)["notes"], [[0, 60, 480, 85], [3840, 67, 480, 93], [7440, 64, 240, 77]])
        self.seq.set_pattern("live", [(5, "take-01")])
        with patch.object(self.seq, "start"):  # Drive the actual scheduler from the test clock.
            self.seq.queue_pattern("live")
        # Mute the hardware note lane only; the same endpoint remains clock master.
        for pulse in range(301, 398):
            self.now = 1 + pulse / 48
            self.beatstep(0xF8)
            self.seq._tick(self.timeline.snapshot(), mido)
        self.assertEqual(self.timeline.active_source, "beatstep")
        self.assertEqual([(call.args[0], call.args[1].note) for call in self.engine.enqueue_midi.call_args_list
                          if call.args[1].type == "note_on"],
                         [(4, 55), (4, 60), (4, 67), (4, 64), (4, 60), (4, 60)])

    def test_overlapping_channel_and_track_do_not_blend_input_sources(self):
        self.connect_beatstep()
        self.engine.channel_map = {0: 4}
        self.assertEqual(self.record("options")["targets"], [
            {"track": 5, "name": "Pluck", "source": "generic"},
            {"track": 5, "name": "Pluck", "source": "beatstep"},
        ])
        self.record("arm", track=5, length=3840, source="beatstep")
        self.now = 2
        self.beatstep(0x90, 60, 77)
        self.send(2.125, 0x90, 60, 90)
        self.send(2.25, 0x80, 60, 0)
        with self.ports.route_change(0):
            self.engine.channel_map = {1: 4}
        self.now = 2.5
        self.beatstep(0x80, 60, 0)
        self.now = 4
        self.assertEqual(self.saved_take(5)["notes"], [[0, 60, 960, 77]])
        with self.ports.route_change(1):
            self.engine.channel_map = {0: 4}
        self.record("arm", track=5, length=3840)
        self.send(6, 0x90, 62, 90)
        self.beatstep(0x90, 60, 77)
        self.send(6.5, 0x80, 62, 0)
        self.now = 8
        self.assertEqual(self.saved_take(5, "take-02")["notes"], [[0, 62, 960, 90]])

    def test_only_selected_inlet_can_interrupt_a_take(self):
        with self.assertRaisesRegex(ValueError, "Connect BeatStep"):
            self.record("arm", track=5, length=3840, source="beatstep")
        self.connect_beatstep()
        self.record("arm", track=5, length=3840, source="beatstep")
        self.ports.close_input("Keys")
        self.assertEqual(self.record("read")["state"], "armed")
        self.ports.close_beatstep()
        self.assertEqual(self.record("read")["reason"], "MIDI input changed.")

    def test_generic_disconnect_aborts_only_in_flight(self):
        self.record("arm", track=1, length=3840)
        self.send(2, 0x90, 60, 90)
        self.ports.close_input("Keys")
        self.assertEqual(self.record("read")["state"], "cancelled")
        self.record("cancel")
        with self.assertRaisesRegex(ValueError, "Connect a generic"):
            self.record("arm", track=1, length=3840)

    def test_seq2_take_cannot_span_a_track_replacement(self):
        self.connect_beatstep()
        self.engine.tracks[5] = SimpleNamespace(name="Bass", source_type="vcv", generation=66)
        self.record("arm", track=6, length=3840, source="beatstep")
        self.now = 2
        self.beatstep(0x91, 48, 96)
        self.now = 2.25
        self.beatstep(0x81, 48, 0)
        self.assertEqual(self.record("read")["count"], 1)
        self.engine.tracks[5].generation += 1
        take = self.record("read")
        self.assertEqual((take["state"], take["count"]), ("cancelled", 0))

    def test_completed_drum_pass_survives_disconnect_and_track_replacement(self):
        self.connect_beatstep()
        self.engine.tracks[6] = SimpleNamespace(name="Kit", source_type="vcv", generation=77)
        self.record("arm", track=7, length=3840, source="beatstep")
        self.now = 2
        self.beatstep(0x99, 36, 94)
        self.now = 4
        self.ports.close_beatstep()
        self.engine.tracks[6] = None
        self.assertEqual(self.saved_take(7)["notes"], [[0, 36, 3840, 94]])

    def test_arm_waits_for_transport_and_stop_continue_cancels_the_take(self):
        self.timeline.stop()
        self.record("arm", track=1, length=3840)
        self.send(8, 0x90, 55, 90)
        self.assertEqual(self.record("read")["state"], "armed")
        self.timeline.start()
        self.send(10, 0x90, 60, 90)
        self.assertEqual(self.record("read")["state"], "recording")
        self.timeline.stop()
        self.timeline.resume()
        self.assertEqual(self.record("read")["reason"], "Transport stopped.")
        self.assertEqual(self.seq.launcher_snapshot()["phrases"], {})

    def test_stop_on_the_end_bar_keeps_the_whole_take(self):
        self.record("arm", track=1, length=3840)
        self.send(2, 0x90, 60, 90)
        self.now = 4
        self.timeline.stop()
        self.assertEqual(self.saved_take(1)["notes"], [[0, 60, 3840, 90]])

    def test_route_change_and_disconnect_do_not_leave_an_armed_take(self):
        self.record("arm", track=1, length=3840)
        self.record("cancel", client="B")
        self.assertEqual(self.record("read", client="B")["state"], "idle")
        with self.assertRaisesRegex(ValueError, "already open"):
            self.record("arm", track=2, length=3840, client="B")
        with self.ports.route_change(0):
            self.engine.channel_map = {0: 1, 1: 1}
        self.assertEqual(self.record("read")["reason"], "MIDI routing changed.")
        self.server._cmd_queue.put(_CommandRequest("", "A", Event(), [None, False], disconnected=True))
        self.server._drain_commands()
        self.assertEqual(self.record("arm", track=2, length=3840, client="B")["state"], "armed")

    def test_replacing_target_or_realigning_clock_aborts_instead_of_joining_takes(self):
        self.record("arm", track=1, length=3840)
        self.engine.tracks[0].generation += 1
        self.assertEqual(self.record("read")["reason"], "The target track changed.")
        self.record("cancel")
        self.record("arm", track=1, length=3840)
        self.send(2, 0x90, 60, 90)
        self.timeline.align()
        self.assertEqual(self.record("read")["reason"], "Clock position changed during recording.")

    def test_retrigger_of_the_same_pitch_makes_non_overlapping_gates(self):
        self.record("arm", track=1, length=3840)
        self.send(2, 0x90, 60, 90)
        self.send(2.25, 0x90, 60, 97)
        self.send(2.5, 0x80, 60, 0)
        self.now = 4
        self.assertEqual(self.saved_take(1)["notes"], [[0, 60, 480, 90], [480, 60, 480, 97]])

    def test_completed_take_saves_without_editor_and_leaves_playing_and_queued_patterns_alone(self):
        self.seq.set_phrase(1, "take-01", 3840, [(0, 55, 960, 99)])
        self.seq.set_pattern("verse", [(1, "take-01")])
        with patch.object(self.seq, "start"):
            self.seq.queue_pattern("verse")
        self.now = 2
        self.seq._tick(self.timeline.snapshot(), mido)
        self.seq.set_pattern("change", [(2, None)])
        with patch.object(self.seq, "start"):
            self.seq.queue_pattern("change")

        self.record("arm", track=1, length=3840)
        self.send(4, 0x90, 60, 80)
        self.send(4.5, 0x80, 60, 0)
        self.now = 6
        self.server._cmd_queue.put(_CommandRequest("", "A", Event(), [None, False], disconnected=True))
        self.server._drain_commands()  # No editor read; completion still wins over disconnect.
        self.assertEqual(self.record("read")["state"], "idle")
        self.assertEqual(self.seq.launcher_view()["active"], {1: "take-01"})
        self.assertEqual(self.seq.launcher_view()["queued"]["name"], "change")
        library = self.seq.launcher_snapshot()
        self.assertEqual(library["patterns"], {"verse": {"1": "take-01"}, "change": {"2": None}})
        self.assertEqual(library["phrases"]["1"]["take-01"]["notes"], [[0, 55, 960, 99]])
        self.assertEqual(library["phrases"]["1"]["take-02"]["notes"], [[0, 60, 960, 80]])
        self.assertFalse(self.host.session_path.exists())
        restarted = SimpleNamespace(engine=self.engine, timeline=self.timeline)
        restarted.sequencer = Sequencer(restarted)
        self.addCleanup(restarted.sequencer.stop)
        persistence.restore(restarted, self.host.session_path, recover_takes=True)
        self.assertEqual(restarted.sequencer.launcher_snapshot(), {
            "phrases": {"1": {"take-02": library["phrases"]["1"]["take-02"]}},
            "patterns": {},
        })

    def test_empty_pass_and_save_error_do_not_publish_a_phrase(self):
        self.record("arm", track=1, length=3840)
        self.now = 4
        self.assertEqual(self.record("read")["state"], "empty")
        self.assertEqual(self.seq.launcher_snapshot()["phrases"], {})

        self.record("arm", track=1, length=3840)
        self.send(6, 0x90, 60, 80)
        self.now = 8
        with patch("vcpi.sessions.phrase_takes.write_json", side_effect=OSError("disk full")):
            take = self.record("read")
        self.assertEqual(take["state"], "failed")
        self.assertIn("disk full", take["reason"])
        self.assertEqual(self.seq.launcher_snapshot()["phrases"], {})


@unittest.skipUnless(HAS_MIDO, "MIDI ingress requires mido")
class BeatStepHardwareRecordingTests(unittest.TestCase):
    def setUp(self):
        root = Path(enter_context(self, TemporaryDirectory()))
        self.host = VcpiCore(session_path=str(root / "session.json"))
        self.addCleanup(self.host.shutdown, save=False)
        self.host._stop_deck_clock()
        self.now = 0.0
        self.host.timeline._clock = lambda: self.now
        self.host.timeline.start()
        self.beatstep = self.host.midi.beatstep
        enter_context(self, patch.object(type(self.beatstep), "input_port_name", "BeatStep Pro"))
        enter_context(self, patch.object(self.host.engine, "enqueue_midi"))
        self.host.engine.tracks[0] = InstrumentTrack("Other synth", "", None, source_type="pd", generation=11)
        self.host.engine.tracks[4] = InstrumentTrack("Lead", "", None, source_type="pd", generation=55)
        self.host.engine.tracks[5] = InstrumentTrack("Bass", "", None, source_type="vcv", generation=66)
        self.recorder = self.host.midi.phrase_recorder

    def step(self, track):
        cc = self.beatstep.profile.button_numbers[track - 1]
        self.send(0xBF, cc, 127)
        self.send(0xBF, cc, 0)

    def send(self, *raw):
        self.beatstep.on_midi((list(raw), 0))

    def rec(self, *, dispatch=True):
        self.send(0xF0, 0x7F, 0x7F, 0x06, 0x06, 0xF7)
        if dispatch:
            self.host.poll_beatstep_record()

    def test_hardware_arm_pins_focus_and_records_the_configured_pass_without_a_panel(self):
        response = sequencer_panel_request(self.host, '{"record":"length","track":5,"length":7680}', "panel")
        self.assertEqual(response["recording"]["length"], 7680)
        self.step(5)
        self.rec(dispatch=False)
        self.step(6)
        self.host.poll_beatstep_record()
        take = self.recorder.read_beatstep()
        self.assertEqual((take["state"], take["track"], take["bar"], take["length"]), ("armed", 5, 2, 7680))
        self.assertEqual(self.recorder.capture_length(5), 3840)  # Track 6 stays at one bar.
        self.assertEqual(self.recorder.read("panel"), {"state": "idle"})

        self.now = 2
        self.send(0x90, 62, 92)
        self.send(0x91, 48, 80)
        self.now = 2.5
        self.send(0x80, 62, 0)
        self.send(0x81, 48, 0)
        self.now = 4
        self.host.sequencer.poll_recording()
        self.assertEqual(self.recorder.read_beatstep()["state"], "recording")
        self.now = 6
        self.host.sequencer.poll_recording()
        self.assertEqual(self.recorder.read_beatstep()["state"], "saved")
        self.assertEqual(self.host.sequencer.launcher_snapshot(), {
            "phrases": {"5": {"take-01": {"length": 7680, "notes": [[0, 62, 960, 92]]}}},
            "patterns": {},
        })
        self.assertIsNone(self.host.sequencer.launcher_view()["queued"])

    def test_second_press_cancels_hardware_take_but_leaves_panel_take_armed(self):
        self.step(5)
        self.rec()
        self.step(1)
        self.rec()
        self.assertEqual(self.recorder.read_beatstep()["state"], "cancelled")
        self.step(5)
        self.rec()
        self.now = 2
        self.send(0x90, 60, 90)
        self.step(6)
        self.rec()
        self.assertEqual(self.recorder.read_beatstep()["state"], "cancelled")
        self.now = 4
        self.host.sequencer.poll_recording()
        self.assertEqual(self.host.sequencer.launcher_snapshot()["phrases"], {})

        self.host.midi.arm_phrase_recording("panel", 4, 3840, source="beatstep")
        self.step(5)
        self.rec()
        self.assertEqual(self.recorder.read("panel")["state"], "armed")

    def test_rec_ignores_outside_lanes_empty_tracks_and_retired_targets(self):
        for track in (1, 7):
            with self.subTest(track=track):
                self.step(track)
                self.rec()
                self.assertEqual(self.recorder.read_beatstep()["state"], "idle")
        self.step(5)
        self.rec(dispatch=False)
        self.host.engine.tracks[4] = InstrumentTrack("New", "", None, source_type="pd", generation=56)
        self.host.poll_beatstep_record()
        self.assertEqual(self.recorder.read_beatstep()["state"], "idle")
