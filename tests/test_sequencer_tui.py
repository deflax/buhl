"""Exercise F6 draft editing through the real panel request handler."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from prompt_toolkit.buffer import Buffer
from rich.text import Text
from textual.widgets import Input, OptionList, Select

from vcpi.commands.sequencer_panel import SEQUENCER_PANEL_REQUEST, sequencer_panel_request
from vcpi.deps import HAS_MIDO
from vcpi.link import LinkSync
from vcpi.midi_ports import MidiPorts
from vcpi.models import NUM_TRACKS, ScreenPages, TrackFocus
from vcpi.presentation.tui.panels import _PanelApp
from vcpi.presentation.tui.sequencer import SequencerPanel
from vcpi.sequencer import Sequencer
from vcpi.timeline import MusicalTimeline


class SequencerEditorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 0.0
        host = SimpleNamespace(
            session_path=Path(self.enterContext(TemporaryDirectory())) / "session.json",
            timeline=MusicalTimeline(LinkSync(), clock=lambda: self.now),
            engine=SimpleNamespace(running=True, enqueue_midi=Mock(), channel_map={0: 0}, tracks=[
                SimpleNamespace(name="Lead", source_type="pd", generation=1),
                SimpleNamespace(name="Bass", source_type="vcv", generation=1),
                *([None] * (NUM_TRACKS - 2)),
            ]),
        )
        host.engine.tracks[4] = SimpleNamespace(name="BeatStep Lead", source_type="pd", generation=2)
        host.midi = MidiPorts(host.engine, host.timeline, TrackFocus(), ScreenPages(), None)
        self.ports = host.midi
        self.addCleanup(host.midi.close)
        self.recorder = host.midi.phrase_recorder
        self.beatstep = host.midi.beatstep
        self.beatstep._port._name = "BeatStep Pro"
        self.beatstep._port._port = Mock()
        self.sequencer = host.sequencer = Sequencer(host)
        self.addCleanup(self.sequencer.stop)
        self.launch = self.enterContext(patch.object(self.sequencer, "start"))

        def request(_protocol, payload):
            try:
                return [json.dumps(sequencer_panel_request(host, json.dumps(payload), "test-panel"))]
            except ValueError as error:
                return [str(error)]

        self.app = _PanelApp({"sequencer": (SEQUENCER_PANEL_REQUEST, SequencerPanel)},
                             "sequencer", Text("> "), request, Buffer(), lambda key: None)

    def fill(self, **fields):
        for id, value in fields.items():
            self.app.screen.query_one(f"#seq-{id.replace('_', '-')}", Input).value = value

    async def settle(self, pilot):
        await pilot.pause()
        if self.app.pending is not None:
            await self.app.pending
            await pilot.pause()

    async def test_create_chord_and_pattern_then_edit_without_launching(self):
        async with self.app.run_test(size=(100, 25)) as pilot:
            await self.settle(pilot)
            self.assertTrue(self.app.screen.query_one("#seq-pattern-draft").display)
            self.assertTrue(await pilot.click("#seq-tab-phrases"))
            await self.settle(pilot)
            self.fill(name="stab", length="8", note_start="0", pitches="C4+E4", note_length="1/2",
                      note_velocity="90")
            self.assertTrue(await pilot.click("#seq-apply-note"))
            self.assertTrue(await pilot.click("#seq-save-definition"))
            await self.settle(pilot)
            saved = self.sequencer.launcher_snapshot()
            self.assertEqual(saved["phrases"]["1"]["stab"],
                             {"length": 7680, "notes": [[0, 60, 480, 90], [0, 64, 480, 90]]})

            events = self.app.screen.query_one("#seq-phrase-notes", OptionList)
            events.focus()
            await pilot.press("home", "enter")
            self.fill(note_velocity="75")
            self.assertTrue(await pilot.click("#seq-apply-note"))
            self.assertTrue(await pilot.click("#seq-save-definition"))
            await self.settle(pilot)
            self.assertEqual(self.sequencer.launcher_snapshot()["phrases"]["1"]["stab"]["notes"][0], [0, 60, 480, 75])

            self.assertTrue(await pilot.click("#seq-tab-patterns"))
            await self.settle(pilot)
            self.fill(name="break")
            assignment = self.app.screen.query_one("#seq-assignment", Select)
            assignment.value = "stab"
            await pilot.pause()
            tracks = self.app.screen.query_one("#seq-pattern-tracks", OptionList)
            tracks.focus()
            await pilot.press("down")
            self.assertEqual(assignment.value, "")
            assignment.focus()
            await pilot.press("enter", "end", "enter")
            self.assertEqual(assignment.value, "off")
            self.assertTrue(await pilot.click("#seq-save-definition"))
            await self.settle(pilot)
            self.assertEqual(self.sequencer.launcher_snapshot()["patterns"], {"break": {"1": "stab", "2": None}})
            tracks.focus()
            await pilot.press("end", "home")
            assignment.value = ""
            await pilot.pause()
            self.assertEqual(self.sequencer.launcher_snapshot()["patterns"]["break"]["1"], "stab")
            self.assertTrue(await pilot.click("#seq-save-definition"))
            await self.settle(pilot)
            self.assertEqual(self.sequencer.launcher_snapshot()["patterns"], {"break": {"2": None}})
            self.assertEqual(self.sequencer.launcher_view()["active"], {})
            self.assertIsNone(self.sequencer.launcher_view()["queued"])
            self.launch.assert_not_called()
            self.assertTrue(await pilot.click("#seq-launch"))
            await self.settle(pilot)
            self.assertEqual(self.sequencer.launcher_view()["queued"]["name"], "break")

    async def test_same_name_on_two_tracks_opens_the_right_notes(self):
        self.sequencer.set_phrase(1, "riff", 3840, [(0, 60, 480, 80)])
        async with self.app.run_test(size=(100, 25)) as pilot:
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-tab-phrases"))
            slot = self.app.screen.query_one("#seq-phrase-track", Select)
            slot.value = 2
            await pilot.pause()
            self.fill(name="riff", length="8", note_start="0", pitches="D4", note_length="1")
            self.assertTrue(await pilot.click("#seq-apply-note"))
            slot.value = 1
            await pilot.pause()
            self.assertEqual(slot.value, 2)
            self.assertTrue(await pilot.click("#seq-save-definition"))
            await self.settle(pilot)
            phrases = self.sequencer.launcher_snapshot()["phrases"]
            self.assertEqual(phrases["2"]["riff"]["notes"], [[0, 62, 960, 100]])
            slot.value = 1
            await pilot.pause()
            self.app.screen.query_one("#seq-record", Select).value = "riff"
            await pilot.pause()
            self.assertEqual(self.app.screen.query_one("#seq-length", Input).value, "4")
            self.app.screen.query_one("#seq-phrase-notes", OptionList).focus()
            await pilot.press("home", "enter")
            self.assertEqual(self.app.screen.query_one("#seq-pitches", Input).value, "C4")

    async def test_set_capture_length_without_input_remembers_only_that_track(self):
        async with self.app.run_test(size=(100, 25)) as pilot:
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-tab-phrases"))
            slot = self.app.screen.query_one("#seq-phrase-track", Select)
            slot.value = 2
            await pilot.pause()
            self.assertTrue(await pilot.click("#seq-record-midi"))
            await self.settle(pilot)
            self.assertTrue(self.app.screen.query_one("#seq-record-arm").disabled)
            self.fill(record_length="8")
            self.assertTrue(await pilot.click("#seq-record-set-length"))
            await self.settle(pilot)
            self.assertEqual(self.recorder.read("test-panel")["state"], "idle")
            for track, expected in ((5, "4"), (2, "8")):
                self.assertTrue(await pilot.click("#seq-record-back"))
                await self.settle(pilot)
                slot.value = track
                await pilot.pause()
                self.assertTrue(await pilot.click("#seq-record-midi"))
                await self.settle(pilot)
                self.assertEqual(self.app.screen.query_one("#seq-record-length", Input).value, expected)

    @unittest.skipUnless(HAS_MIDO, "MIDI ingress requires mido")
    async def test_hardware_capture_refreshes_choices_without_taking_over_draft(self):
        async with self.app.run_test(size=(100, 25)) as pilot:
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-tab-phrases"))
            self.app.screen.query_one("#seq-phrase-track", Select).value = 5
            await pilot.pause()
            self.fill(name="lead", note_start="0", pitches="C4", note_length="1")
            pitches = self.app.screen.query_one("#seq-pitches", Input)
            pitches.focus()
            status = self.app.screen.query_one("#seq-beatstep")
            self.ports.arm_beatstep_recording(4)
            self.app.screen._read()
            await self.settle(pilot)
            self.assertIn("armed", str(status.render()))
            self.assertFalse(self.app.screen.query_one("#seq-midi-take").display)
            self.now = 2
            self.beatstep.on_midi(([0x90, 62, 92], 0))
            self.now = 4
            self.sequencer.poll_recording()
            self.app.screen._read()
            await self.settle(pilot)
            self.assertIn("saved take-01", str(status.render()))
            self.assertTrue(pitches.has_focus)
            self.assertEqual(pitches.value, "C4")
            self.assertTrue(await pilot.click("#seq-apply-note"))
            self.assertTrue(await pilot.click("#seq-save-definition"))
            await self.settle(pilot)
            self.assertEqual(set(self.sequencer.launcher_snapshot()["phrases"]["5"]), {"lead", "take-01"})
            self.app.screen.query_one("#seq-record", Select).value = "take-01"
            await pilot.pause()
            self.assertEqual(self.app.screen.query_one("#seq-name", Input).value, "take-01")
            self.launch.assert_not_called()

    @unittest.skipUnless(HAS_MIDO, "MIDI ingress requires mido")
    async def test_recorder_needs_a_route_to_the_selected_track_and_no_draft_name(self):
        async with self.app.run_test(size=(100, 25)) as pilot:
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-tab-phrases"))
            slot = self.app.screen.query_one("#seq-phrase-track", Select)
            slot.value = 3
            await pilot.pause()
            self.assertTrue(await pilot.click("#seq-record-midi"))
            await self.settle(pilot)
            self.assertTrue(self.app.screen.query_one("#seq-record-arm").disabled)
            self.assertTrue(await pilot.click("#seq-record-back"))
            await self.settle(pilot)
            slot.value = 5
            await pilot.pause()
            self.assertTrue(await pilot.click("#seq-record-midi"))
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-record-arm"))
            await self.settle(pilot)
            self.now = 2
            self.beatstep.on_midi(([0x90, 62, 92], 0))
            self.now = 4
            self.app.screen._read()
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-record-back"))
            await self.settle(pilot)
            self.assertEqual(self.app.screen.query_one("#seq-record", Select).value, "take-01")
            self.assertEqual(self.sequencer.launcher_snapshot()["phrases"]["5"]["take-01"]["notes"],
                             [[0, 62, 3840, 92]])

    @unittest.skipUnless(HAS_MIDO, "MIDI ingress requires mido")
    async def test_record_saves_new_take_preserving_draft_and_departure_cancels_armed_take(self):
        self.sequencer.set_phrase(5, "take-01", 3840, [(0, 60, 480, 80)])
        async with self.app.run_test(size=(100, 25)) as pilot:
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-tab-phrases"))
            await self.settle(pilot)
            self.app.screen.query_one("#seq-phrase-track", Select).value = 5
            await pilot.pause()
            records = self.app.screen.query_one("#seq-record", Select)
            records.value = "take-01"
            await pilot.pause()
            self.fill(length="8", note_start="1", pitches="E4", note_length="1/2")
            self.assertTrue(await pilot.click("#seq-record-midi"))
            await self.settle(pilot)
            self.assertEqual(self.app.screen.query_one("#seq-record-track", Select).value, (5, "beatstep"))
            self.fill(record_length="4")
            self.assertTrue(await pilot.click("#seq-record-arm"))
            await self.settle(pilot)
            self.assertEqual(self.recorder.read("test-panel")["state"], "armed")
            self.now = 2
            self.beatstep.on_midi(([0x90, 62, 92], 0))
            self.now = 2.5
            self.beatstep.on_midi(([0x80, 62, 0], 0))
            self.now = 4
            self.app.screen._read()
            await self.settle(pilot)
            phrases = self.sequencer.launcher_snapshot()["phrases"]["5"]
            self.assertEqual(phrases["take-01"]["notes"], [[0, 60, 480, 80]])
            self.assertEqual(phrases["take-02"], {"length": 3840, "notes": [[0, 62, 960, 92]]})
            self.assertEqual(self.sequencer.launcher_snapshot()["patterns"], {})
            self.assertTrue(await pilot.click("#seq-record-back"))
            await self.settle(pilot)
            self.assertEqual(records.value, "take-01")
            self.assertEqual(self.app.screen.query_one("#seq-length", Input).value, "8")
            self.assertEqual(self.app.screen.query_one("#seq-pitches", Input).value, "E4")
            self.assertTrue(await pilot.click("#seq-apply-note"))
            self.assertTrue(await pilot.click("#seq-save-definition"))
            await self.settle(pilot)
            self.assertEqual(self.sequencer.launcher_snapshot()["phrases"]["5"]["take-01"]["notes"],
                             [[0, 60, 480, 80], [960, 64, 480, 100]])
            records.value = "take-02"
            await pilot.pause()
            self.assertEqual(self.app.screen.query_one("#seq-length", Input).value, "4")
            self.launch.assert_not_called()
            self.assertTrue(await pilot.click("#seq-record-midi"))
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-record-arm"))
            await self.settle(pilot)
            await pilot.press("f1")
        self.assertEqual(self.recorder.read("test-panel")["state"], "idle")