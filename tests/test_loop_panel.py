"""Exercise the Params recorder through its socket and terminal controls."""

import asyncio
from concurrent.futures import Future
from dataclasses import replace
import json
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from prompt_toolkit.buffer import Buffer
from rich.text import Text

from _test_context import enter_context
from vcpi.audio.outputs import OutputRouting
from vcpi.audio.routes import AudioRoute
from vcpi.commands.parameter_panel import PARAMETER_PANEL_REQUEST
from vcpi.loop_recording import LoopRecorder, RecordingProgress
from vcpi.models import InstrumentTrack, NUM_TRACKS, TrackFocus
from vcpi.presentation.tui.panels import _PanelApp
from vcpi.presentation.tui.parameters import ParameterPanel
from vcpi.server import VcpiServer


class LoopPanelTests(unittest.TestCase):
    outputs: OutputRouting
    host: SimpleNamespace
    route: AudioRoute
    recorder: LoopRecorder
    take: Future
    server: VcpiServer

    def setUp(self):
        tracks = [InstrumentTrack("Keys loop", "", None, source_type="loop", generation=3,
                                  deck={"play": True, "track_id": "previous"}),
                  InstrumentTrack("Bass loop", "", None, source_type="loop", generation=4)]
        engine = SimpleNamespace(tracks=tracks + [None] * (NUM_TRACKS - len(tracks)),
                                 running=True, _closed=False, _failure=None, _health=[1], state_lock=RLock())
        focus = TrackFocus()
        self.outputs = OutputRouting(engine, focus)
        self.host = SimpleNamespace(engine=engine, track_focus=focus, outputs=self.outputs,
                                    timeline=SimpleNamespace(cached_snapshot=SimpleNamespace(bpm=120),
                                                             clock_timeline=lambda: (120, 0, 0)))
        self.route = AudioRoute("Stage Box", "ALSA", (3, 4))
        self.outputs._primary = (self.route.endpoint, None, None, {}, [])
        self.outputs.input_preferences.update({0: self.route, 1: self.route})
        self.outputs.input_routes.update(self.outputs.input_preferences)
        self.outputs._capture_paths.update({0: "capture-1", 1: "capture-2"})
        self.recorder = self.host.loop_recorder = LoopRecorder(self.host)
        self.addCleanup(self.recorder.close)
        self.take = Future()
        self.submit = enter_context(self, patch.object(self.recorder._worker, "submit", side_effect=[self.take, Future()]))
        self.server = VcpiServer(self.host, Path("unused.sock"))

    def request(self, **payload):
        output, _ = self.server._run_command(PARAMETER_PANEL_REQUEST + " " + json.dumps(payload), "params")
        return json.loads(output)

    def test_queued_capture_cancels_when_its_source_is_replaced(self):
        self.record()
        self.assertIn("Next take queued for track 2", self.record(track=2)["recording"])
        self.host.engine.tracks[1].generation += 1
        self.take.set_result(None)
        self.recorder.poll()
        view = self.request()
        self.assertIsNone(view["recording"])
        self.assertIn("track 2 changed", view["loop"]["result"].lower())
        self.assertEqual(self.submit.call_count, 1)

    def record(self, preview=None, *, track=1):
        target = (preview or self.request(track=track))["loop"]
        return self.request(action="record", **{key: target[key] for key in ("track", "generation", "capture")})

    def test_record_and_queue_keep_their_own_targets_and_prior_playback(self):
        view = self.request()
        self.assertIn("Stage Box", view["loop"]["capture"])
        self.assertEqual(view["loop"]["action"], "record")
        self.submit.assert_not_called()
        armed = self.record(view)
        self.assertIn("armed for track 1", armed["recording"])
        self.assertTrue(self.host.engine.tracks[0].deck["play"])
        self.assertEqual(self.host.engine.tracks[0].deck["track_id"], "previous")

        # Select a different Params track without moving shared CLI/MIDI focus.
        queued = self.record(track=2)
        self.assertIn("armed for track 1", queued["recording"])
        self.assertIn("Next take queued for track 2", queued["recording"])
        self.assertIn("Queue full", queued["loop"]["blocker"])
        self.assertEqual(self.host.track_focus.snapshot()[0], 0)
        self.assertEqual(self.submit.call_count, 1)
        self.take.set_result(None)
        self.recorder.poll()
        next_view = self.request()
        self.assertEqual(next_view["track"], 1)
        self.assertIn("armed for track 2", next_view["recording"])
        self.assertIsNone(self.recorder.queued_track)
        _, take, *_ = self.submit.call_args.args
        self.assertEqual(take.path, "capture-2")

    def test_record_target_survives_focus_change_but_rejects_replaced_track_or_input(self):
        preview = self.request(track=2)
        self.host.track_focus.select(3)
        self.host.engine.tracks[1].generation += 1
        with self.assertRaisesRegex(ValueError, "loop track changed"):
            self.record(preview)
        current = self.request(track=2)
        changed = replace(self.route, channels=(5, 6))
        self.outputs.input_routes[1] = self.outputs.input_preferences[1] = changed
        with self.assertRaisesRegex(ValueError, "capture input changed"):
            self.record(current)
        self.assertEqual(self.request(track=2)["loop"]["action"], "record")
        self.submit.assert_not_called()
        self.assertIn("armed for track 2", self.record(track=2)["recording"])
        self.assertEqual(self.host.track_focus.snapshot()[0], 3)

    def test_readiness_distinguishes_waiting_capture_from_a_recordable_target(self):
        self.assertIsNone(self.request(track=3)["loop"])
        with self.assertRaisesRegex(ValueError, "loop track changed"):
            self.request(track=3, action="record", generation=3, capture="closed")
        preview = self.request()
        self.outputs.input_routes.pop(0)
        view = self.request()["loop"]
        self.assertIn("Stage Box", view["capture"])
        self.assertIsNone(view["action"])
        self.assertIn("F2", view["blocker"])
        with self.assertRaisesRegex(ValueError, "Capture input is not ready"):
            self.record(preview)
        self.outputs.input_routes[0] = self.route
        self.host.engine.running = self.host.engine._health[0] = False
        self.assertIsNone(self.request()["loop"]["action"])
        self.host.engine.running = self.host.engine._health[0] = True
        self.host.timeline.cached_snapshot.bpm = 19
        view = self.request()["loop"]
        self.assertIsNone(view["action"])
        self.assertIn("F9", view["blocker"])
        self.submit.assert_not_called()

    def test_params_recorder_is_track_local_with_global_take_status(self):
        async def drive():
            def request(protocol, payload):
                reply, _ = self.server._run_command(protocol + " " + json.dumps(payload), "params")
                return reply.splitlines()

            app = _PanelApp({"f6": (PARAMETER_PANEL_REQUEST, ParameterPanel)}, "f6", Text("> "),
                            request, Buffer(), lambda key: None)
            self.host.engine.tracks[2] = InstrumentTrack("Deck", "", None, source_type="deck")
            async with app.run_test(size=(80, 24)) as pilot:
                async def settle():
                    await pilot.pause()
                    if app.pending is not None:
                        await app.pending
                        await pilot.pause()

                await settle()
                screen = app.screen
                tracks = screen.query_one("#parameter-tracks")
                toggle = screen.query_one("#loop-toggle")
                status = screen.query_one("#recording-status")
                await pilot.press("down")
                await settle()
                self.assertTrue(toggle.display)
                self.assertFalse(status.display)
                await pilot.press("f8")
                self.assertIs(app.screen, screen)
                await pilot.press("enter")
                self.assertIs(app.focused, toggle)
                await pilot.press("enter", "tab")
                record = screen.query_one("#loop-record")
                self.assertIs(app.focused, record)
                self.assertIn("Stage Box", screen.query_one("#loop-capture").render().plain)
                self.submit.assert_not_called()

                await pilot.press("enter")
                await settle()
                self.assertIn("armed for track 2", status.render().plain)
                self.assertEqual(self.host.track_focus.snapshot()[0], 0)
                self.assertEqual(self.submit.call_args.args[1].path, "capture-2")
                await pilot.click(toggle)
                self.assertEqual(record.region.height, 0)
                self.assertTrue(status.display)

                tracks.focus()
                await pilot.press("up")
                await settle()
                await pilot.click(toggle)
                self.assertEqual(str(record.label), "Queue Next Take")
                await pilot.click(record)
                await settle()
                self.assertIn("Next take queued for track 1", status.render().plain)
                self.assertTrue(record.disabled)

                tracks.focus()
                await pilot.press("down", "down")
                await settle()
                for phase, text in (("recording", "Recording track 2: 2 bars left."),
                                    ("saving", "Saving loop for track 2.")):
                    self.recorder._progress = RecordingProgress(2, phase, 2)
                    tracks.focus()
                    await pilot.press("ctrl+r")
                    await settle()
                    self.assertIn(text, status.render().plain)
                self.assertFalse(toggle.display)

        asyncio.run(drive())
