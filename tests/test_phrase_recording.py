"""Exercise phrase capture from generic MIDI bytes through the panel protocol."""

import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from _test_context import enter_context
from vcpi.commands.sequencer_panel import SEQUENCER_PANEL_REQUEST
from vcpi.deps import HAS_MIDO
from vcpi.link import LinkSync
from vcpi.midi_ports import MidiPorts
from vcpi.models import NUM_TRACKS, ScreenPages, TrackFocus
from vcpi.sequencer import Sequencer
from vcpi.server import VcpiServer, _CommandRequest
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
        self.ports = MidiPorts(self.engine, self.timeline, TrackFocus(), ScreenPages(), None)
        self.addCleanup(self.ports.close)
        self.host = SimpleNamespace(engine=self.engine, timeline=self.timeline, midi=self.ports)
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

    def record(self, action, *, client="A", **fields):
        if action == "read":
            fields["bank"] = 1
        payload = json.dumps({"record": action, **fields})
        result, _ = self.server._run_command(SEQUENCER_PANEL_REQUEST + " " + payload, client)
        assert result is not None
        return json.loads(result)["recording"]

    def test_records_only_routed_notes_in_window_and_clips_held_notes(self):
        self.assertEqual(self.record("options")["targets"], [{"track": 1, "name": "Lead"}, {"track": 2, "name": "Bass"}])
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
        self.assertEqual(self.record("read")["state"], "ready")
        self.assertEqual(self.record("use")["notes"], [[0, 60, 480, 83], [0, 64, 960, 103], [3360, 67, 480, 70]])
        sent = [(call.args[0], call.args[1].type) for call in self.engine.enqueue_midi.call_args_list]
        self.assertEqual(sent, [(0, "note_on"), (0, "note_on"), (0, "note_on"), (0, "note_off"),
                                (1, "note_on"), (0, "note_off"), (0, "control_change"), (0, "note_off"),
                                (0, "note_on"), (0, "note_on")])
        self.assertEqual(self.seq.launcher_snapshot(), {"phrases": {}, "patterns": {}})
        self.assertIsNone(self.seq.launcher_view()["queued"])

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
        with self.assertRaisesRegex(ValueError, "no recorded take"):
            self.record("use")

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
        self.record("read")
        notes = self.record("use")["notes"]
        self.assertEqual(notes, [[0, 60, 480, 90], [480, 60, 480, 97]])
        self.seq.set_phrase("played", 3840, notes)
