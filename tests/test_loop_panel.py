"""Exercise inline loop recording through the socket and terminal controls."""

import asyncio
from concurrent.futures import Future
from dataclasses import replace
import json
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from prompt_toolkit.buffer import Buffer
from rich.text import Text

from _test_context import enter_context
from vcpi.audio.outputs import OutputRouting
from vcpi.audio.routes import AudioRoute
from vcpi.commands.parameter_panel import PARAMETER_PANEL_REQUEST
from vcpi.loop_recording import LoopRecorder
from vcpi.models import InstrumentTrack, NUM_TRACKS, TrackFocus
from vcpi.presentation.tui.controls import TrackWorkspace
from vcpi.presentation.tui.panels import _PanelApp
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
                                  deck={"play": True, "track_id": "previous",
                                        "tracks": [{"id": "previous", "title": "Previous take"}]}),
                  InstrumentTrack("Bass loop", "", None, source_type="loop", generation=4)]
        engine = SimpleNamespace(tracks=tracks + [None] * (NUM_TRACKS - len(tracks)),
                                 running=True, input_latency_ms=None, _closed=False, _failure=None,
                                 track_peak=lambda _: 0, master_peak=0,
                                 _health=[1], state_lock=RLock())
        focus = TrackFocus()
        self.outputs = OutputRouting(engine, focus)
        self.host = SimpleNamespace(engine=engine, track_focus=focus, outputs=self.outputs,
                                    buffer_size=256, sample_rate=44100)
        self.host.failed_playlists = {}
        self.route = AudioRoute("Stage Box", "ALSA", (3, 4))
        self.outputs._primary = (self.route.endpoint, None, None, {}, [])
        self.outputs.input_preferences.update({0: self.route, 1: self.route})
        self.outputs.input_routes.update(self.outputs.input_preferences)
        self.meter = Mock()
        self.meter.capture_peak.return_value = None
        self.outputs._capture_buffers.update({0: ("capture-1", self.meter), 1: ("capture-2", self.meter)})
        self.recorder = self.host.loop_recorder = LoopRecorder(self.host)
        self.addCleanup(self.recorder.close)
        self.take = Future()
        self.submit = enter_context(self, patch.object(self.recorder._worker, "submit", return_value=self.take))
        self.native = enter_context(self, patch("vcpi.loop_recording.require_native", return_value=Mock())).return_value
        self.server = VcpiServer(self.host, Path("unused.sock"))

    def request(self, **payload):
        output, _ = self.server._run_command(PARAMETER_PANEL_REQUEST + " " + json.dumps(payload), "params")
        return json.loads(output)

    def record(self, preview=None, *, track=1):
        target = (preview or self.request(track=track))["loop"]
        return self.request(action="record", **{key: target[key] for key in ("track", "generation", "capture")})

    def stop(self, preview):
        target = preview["loop"]
        return self.request(action="stop", **{key: target[key] for key in ("track", "generation", "capture")})

    def test_boost_range_track_scope_and_take_lock(self):
        target = self.request(track=1)["loop"]
        fields = {key: target[key] for key in ("track", "generation", "capture")}
        for boost in (-1, 13, True):
            with self.subTest(boost=boost), self.assertRaisesRegex(ValueError, "0 to \\+12 dB"):
                self.request(action="boost", boost_db=boost, **fields)
        self.meter.capture_peak.return_value = 0.5
        view = self.request(action="boost", boost_db=12, **fields)["loop"]
        self.assertAlmostEqual(view["peak_dbfs"], 5.9794, places=4)
        self.assertEqual(self.request(track=2)["loop"]["boost_db"], 0)
        self.record()
        with self.assertRaisesRegex(ValueError, "Stop and save"):
            self.request(action="boost", boost_db=0, **fields)
        self.assertEqual(self.request()["loop"]["boost_db"], 12)

    def test_other_track_cannot_interrupt_the_take_and_stop_survives_input_loss(self):
        view = self.request()
        self.assertIn("Stage Box", view["loop"]["capture"])
        self.assertEqual(view["loop"]["action"], "record")
        self.submit.assert_not_called()
        recording = self.record(view)
        self.assertIn("Recording track 1.", recording["recording"])
        self.assertEqual(recording["loop"]["action"], "stop")
        self.assertTrue(self.host.engine.tracks[0].deck["play"])
        self.assertEqual(self.host.engine.tracks[0].deck["track_id"], "previous")

        other = self.request(track=2)
        self.assertIn("Recording track 1.", other["recording"])
        self.assertIsNone(other["loop"]["action"])
        with self.assertRaisesRegex(ValueError, "No recording to stop"):
            self.stop(other)
        self.host.track_focus.select(3)
        self.outputs.input_routes.pop(0)
        self.assertEqual(self.request(track=1)["loop"]["action"], "stop")
        saving = self.stop(recording)
        self.assertIn("Analyzing and saving loop for track 1.", saving["recording"])
        self.assertIsNone(saving["loop"]["action"])
        self.assertEqual(self.submit.call_count, 1)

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
        self.assertIn("Recording track 2.", self.record(track=2)["recording"])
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
        self.assertIn("F4", view["blocker"])
        with self.assertRaisesRegex(ValueError, "Capture input is not ready"):
            self.record(preview)
        self.outputs.input_routes[0] = self.route
        self.host.engine.running = self.host.engine._health[0] = False
        self.assertIsNone(self.request()["loop"]["action"])
        self.assertFalse(self.request()["loop"]["input_live"])
        self.host.engine.running = self.host.engine._health[0] = True
        self.assertEqual(self.request()["loop"]["action"], "record")
        self.submit.assert_not_called()

    def test_inline_recorder_is_track_local_with_global_take_status(self):
        async def drive():
            def request(protocol, payload):
                reply, _ = self.server._run_command(protocol + " " + json.dumps(payload), "params")
                return reply.splitlines()

            app = _PanelApp({"tracks": (PARAMETER_PANEL_REQUEST, TrackWorkspace)}, "tracks", Text("> "),
                            request, Buffer(), lambda key: None)
            self.host.engine.tracks[2] = InstrumentTrack("Deck", "", None, source_type="deck",
                                                        deck={"track_id": "song", "duration": 30})
            async with app.run_test(size=(80, 24)) as pilot:
                async def settle():
                    await pilot.pause()
                    while app.pending is not None:
                        await app.pending
                        await pilot.pause()

                await settle()
                screen = app.screen
                tracks = screen.query_one("#parameter-tracks")
                record = screen.query_one("#loop-record")
                play = screen.query_one("#play_toggle")
                cue = screen.query_one("#cue")
                set_cue = screen.query_one("#cue_set")
                status = screen.query_one("#recording-status")
                toggle = screen.query_one("#deck-playlist-toggle")
                clear = screen.query_one("#workspace-release")
                playlist = screen.query_one("#deck-playlist")
                self.assertEqual(toggle.region.y, clear.region.y)
                self.assertEqual(toggle.region.x, clear.region.right + 1)
                await pilot.click(toggle)
                self.assertIs(app.focused, playlist)
                self.assertIn("Previous take", playlist.get_option_at_index(0).prompt.plain)
                self.assertGreater(playlist.region.height, 7)
                self.assertGreater(play.region.height, 0)
                self.assertFalse(record.display)
                self.assertEqual(screen.query_one("#loop-level").region.height, 0)
                await pilot.press("escape")
                self.assertIs(app.focused, toggle)
                self.assertTrue(record.display)
                self.assertGreater(screen.query_one("#loop-level").region.height, 0)
                tracks.focus()
                await pilot.press("down")
                await settle()
                self.assertFalse(status.display)
                self.assertFalse(toggle.display)
                await pilot.press("enter")
                self.assertIs(app.focused, record)
                self.assertEqual(str(record.label), "Rec")
                self.assertEqual(record.region.y, play.region.y)
                self.assertEqual(cue.region.height, 0)
                self.assertEqual(set_cue.region.height, 0)
                self.assertGreater(tracks.region.width, 0)
                self.assertIn("Stage Box", screen.query_one("#loop-capture").render().plain)
                self.submit.assert_not_called()
                meter = screen.query_one("#loop-level")
                width = meter.region.width
                self.assertEqual(width, meter.parent.content_size.width)
                self.assertEqual(meter.render().plain, "Rec In · Unavailable\n" + "·" * width)
                self.meter.capture_peak.return_value = 10 ** (-30 / 20)
                tracks.focus()
                await pilot.press("ctrl+r")
                await settle()
                self.assertEqual(meter.render().plain,
                                 "Rec In · -30.0 dBFS\n" + "█" * (width // 2) + "·" * (width - width // 2))
                self.meter.capture_peak.return_value = 0.95
                await pilot.click("#loop-boost-up")
                await settle()
                self.assertIn("+1 dB", screen.query_one("#loop-boost-value").render().plain)
                caption, bar = meter.render().plain.splitlines()
                self.assertRegex(caption, r"^Rec In · \+\d+\.\d dBFS OVER$")
                self.assertEqual(bar, "█" * width)
                await pilot.resize_terminal(72, 24)
                await settle()
                self.assertLess(meter.region.width, width)
                self.assertEqual(meter.region.width, meter.parent.content_size.width)
                self.assertEqual(meter.render().plain, caption + "\n" + "█" * meter.region.width)
                await pilot.resize_terminal(80, 24)
                await settle()
                await pilot.click("#loop-boost-down")
                await settle()
                self.assertNotIn("OVER", screen.query_one("#loop-level").render().plain)
                record.focus()

                await pilot.press("enter")
                await settle()
                self.assertIn("Recording track 2.", status.render().plain)
                self.assertEqual(self.host.track_focus.snapshot()[0], 0)
                self.native.CueBuffer.assert_called_once_with("capture-2", 256, False)
                self.assertEqual(str(record.label), "Stop Recording")
                self.assertTrue(screen.query_one("#loop-boost-up").disabled)
                self.assertTrue(record.display)
                self.assertGreater(tracks.region.width, 0)

                tracks.focus()
                await pilot.press("up")
                await settle()
                self.assertTrue(record.display)
                self.assertTrue(record.disabled)
                self.assertIn("Recording track 2.", status.render().plain)

                tracks.focus()
                await pilot.press("down")
                await settle()
                await pilot.click(record)
                await settle()
                self.assertIn("Analyzing and saving loop for track 2.", status.render().plain)
                self.assertTrue(record.disabled)
                tracks.focus()
                await pilot.press("down")
                await settle()
                self.assertFalse(record.display)
                self.assertGreater(cue.region.height, 0)
                self.assertGreater(set_cue.region.height, 0)
                self.assertIn("Analyzing and saving loop for track 2.", status.render().plain)

        asyncio.run(drive())
