"""Exercise F6 draft editing through the real panel request handler."""

import json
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
            timeline=MusicalTimeline(LinkSync(), clock=lambda: self.now),
            engine=SimpleNamespace(running=True, enqueue_midi=Mock(), channel_map={0: 0}, tracks=[
                SimpleNamespace(name="Lead", source_type="pd", generation=1),
                SimpleNamespace(name="Bass", source_type="vcv", generation=1),
                *([None] * (NUM_TRACKS - 2)),
            ]),
        )
        host.engine.tracks[4] = SimpleNamespace(name="BeatStep Lead", source_type="pd", generation=2)
        host.midi = MidiPorts(host.engine, host.timeline, TrackFocus(), ScreenPages(), None)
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
            self.assertEqual(saved["phrases"]["stab"], {"length": 7680, "notes": [[0, 60, 480, 90], [0, 64, 480, 90]]})

            events = self.app.screen.query_one("#seq-phrase-notes", OptionList)
            events.focus()
            await pilot.press("home", "enter")
            self.fill(note_velocity="75")
            self.assertTrue(await pilot.click("#seq-apply-note"))
            self.assertTrue(await pilot.click("#seq-save-definition"))
            await self.settle(pilot)
            self.assertEqual(self.sequencer.launcher_snapshot()["phrases"]["stab"]["notes"][0], [0, 60, 480, 75])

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
            assignment.value = "off"
            await pilot.pause()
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

    @unittest.skipUnless(HAS_MIDO, "MIDI ingress requires mido")
    async def test_record_use_and_save_are_separate_and_departure_discards_an_armed_take(self):
        self.sequencer.set_phrase("take", 3840, [(0, 60, 480, 80)])
        async with self.app.run_test(size=(100, 25)) as pilot:
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-tab-phrases"))
            await self.settle(pilot)
            self.app.screen.query_one("#seq-record", Select).value = "take"
            await pilot.pause()
            self.assertTrue(await pilot.click("#seq-record-midi"))
            await self.settle(pilot)
            self.assertEqual(self.app.screen.query_one("#seq-record-track", Select).value, (5, "beatstep"))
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
            self.assertTrue(await pilot.click("#seq-record-use"))
            await self.settle(pilot)
            self.assertEqual(self.sequencer.launcher_snapshot()["phrases"]["take"]["notes"], [[0, 60, 480, 80]])
            self.assertTrue(await pilot.click("#seq-save-definition"))
            await self.settle(pilot)
            self.assertEqual(self.sequencer.launcher_snapshot()["phrases"]["take"],
                             {"length": 3840, "notes": [[0, 62, 960, 92]]})
            self.launch.assert_not_called()
            self.assertTrue(await pilot.click("#seq-record-midi"))
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#seq-record-arm"))
            await self.settle(pilot)
            await pilot.press("f1")
        self.assertEqual(self.recorder.read("test-panel")["state"], "idle")