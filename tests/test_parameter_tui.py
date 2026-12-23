"""Exercise parameter edits and mouse routing when deck controls change shape."""

import json
from threading import RLock
from types import SimpleNamespace
import unittest

from prompt_toolkit.buffer import Buffer
from rich.text import Text
from textual.widgets import OptionList

from vcpi.audio_state import ParameterSnapshot, PluginSnapshot, TrackSnapshot
from vcpi.commands.mixer import MIXER_PANEL_REQUEST, mixer_panel_request
from vcpi.commands.parameter_panel import PARAMETER_PANEL_REQUEST, parameter_panel_request
from vcpi.models import TrackFocus
from vcpi.presentation.tui.mixer import MixerPanel
from vcpi.presentation.tui.panels import _PanelApp
from vcpi.presentation.tui.parameters import ParameterPanel


class ParameterMouseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.writes = []
        self.plugin = PluginSnapshot(1, parameters={
            "index": ParameterSnapshot(kind="int", range=(1, 8)),
            "seek": ParameterSnapshot(range=(0, 30)),
            "play": ParameterSnapshot(kind="bool"),
        }, values={"index": 1, "seek": 0, "play": False})
        self.track = TrackSnapshot("Deck", "", self.plugin, source_type="deck")
        self.lead = TrackSnapshot("Lead", "", PluginSnapshot(2, parameters={
            "shape": ParameterSnapshot(kind="bool"),
        }, values={"shape": False}), source_type="pd")
        engine = SimpleNamespace(state_lock=RLock(), tracks=[self.track, self.lead],
                                 set_parameter=self.set_parameter, deck_command=self.deck_command,
                                 set_track_state=self.set_track_state, running=False, master_gain=1.0)
        cue = SimpleNamespace(snapshot=lambda: SimpleNamespace(armed=False, route=None))
        self.host = SimpleNamespace(engine=engine, track_focus=TrackFocus(), outputs=SimpleNamespace(cue=cue),
                                    loop_recorder=SimpleNamespace(progress=None))
        self.app = _PanelApp({"f5": (MIXER_PANEL_REQUEST, MixerPanel), "f6": (PARAMETER_PANEL_REQUEST, ParameterPanel)},
                             "f6", Text("> "), self.request, Buffer(), lambda key: None)

    def set_parameter(self, index, name, value, *, fx_index=None):
        self.writes.append((name, value))
        self.plugin.values[name] = value
        if name == "index" and self.track.deck.get("tracks"):
            self.track.deck.update(loading=True, requested_track_id=self.track.deck["tracks"][value - 1]["id"])
            return value
        if name == "index" or (name == "seek" and self.track.deck.get("loading")):
            if self.track.deck.get("loading"):
                self.plugin.values["index"] = self.track.deck.pop("requested_index")
                self.track.deck["loading"] = False
            self.plugin.parameters["seek"].range = (0, 90)
        return value

    def deck_command(self, index, action, *, expected_song_id):
        track = self.host.engine.tracks[index]
        if action == "play_toggle" and track.deck["track_id"] == expected_song_id:
            track.deck["play"] = not track.deck.get("play", False)
            return True
        return False

    def set_track_state(self, index, **fields):
        track = self.host.engine.tracks[index]
        for field, value in fields.items():
            setattr(track, field, value)
        return track

    def request(self, protocol, data):
        handler = parameter_panel_request if protocol == PARAMETER_PANEL_REQUEST else mixer_panel_request
        return [json.dumps(handler(self.host, json.dumps(data)))]

    async def settle(self, pilot):
        await pilot.pause()
        if self.app.pending is not None:
            await self.app.pending
            await pilot.pause()

    async def test_playlist_keeps_track_browser_and_retains_song_selection_and_transport(self):
        self.track.deck.update(
            tracks=[{"id": str(i), "title": f"Song {i}"} for i in range(1, 13)],
            track_id="1", requested_track_id="1", duration=90, waveform=b"\x80\x00\x00")
        async with self.app.run_test(size=(100, 26)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            tracks = screen.query_one("#parameter-tracks", OptionList)
            playlist = screen.query_one("#deck-playlist", OptionList)
            toggle = screen.query_one("#deck-playlist-toggle")
            timeline = screen.query_one("#deck-timeline")
            play = screen.query_one("#play_toggle")
            slider = screen.query(".parameter-slider").first()
            self.assertFalse(playlist.display)
            self.assertGreater(toggle.region.x, play.region.x)
            self.assertLess(toggle.region.y, timeline.region.y)
            self.assertLess(play.region.y, slider.region.y)
            sidebar = tracks.region

            await pilot.press("f7")
            self.assertIs(self.app.screen, screen)
            await pilot.click(play)
            await self.settle(pilot)
            self.assertTrue(self.track.deck["play"])

            tracks.focus()
            await pilot.press("enter")
            self.assertIs(self.app.focused, toggle)
            await pilot.press("enter")
            self.assertIs(self.app.focused, playlist)
            self.assertEqual(tracks.region.width, sidebar.width)
            self.assertGreaterEqual(playlist.region.x, tracks.region.right)
            self.assertEqual(slider.region.height, 0)
            await pilot.press("shift+tab", "shift+tab")
            self.assertIs(self.app.focused, tracks)
            await pilot.press("enter")
            self.assertIs(self.app.focused, playlist)
            self.assertLess(timeline.region.y, playlist.region.y)
            self.assertLess(playlist.region.y, play.region.y)
            self.assertGreater(playlist.region.height, 7)
            height = playlist.region.height
            await pilot.resize_terminal(100, 34)
            self.assertEqual(playlist.region.height, height + 8)
            await pilot.press("end", "enter")
            await self.settle(pilot)
            self.assertEqual(self.writes, [("index", 12)])
            self.assertTrue(play.disabled)
            self.assertIn("Requested", playlist.get_option_at_index(11).prompt.plain)
            await pilot.press("escape")
            self.assertIs(self.app.screen, screen)
            self.assertIs(self.app.focused, toggle)
            self.assertFalse(playlist.display)
            self.assertGreater(timeline.region.height, 0)
            self.assertGreater(tracks.region.width, 0)
            self.assertGreater(slider.region.height, 0)
            await pilot.click(toggle)
            self.assertIs(self.app.focused, playlist)
            await pilot.click("#deck-back")
            self.assertIs(self.app.focused, toggle)

            await pilot.click(toggle)
            await pilot.press("shift+tab", "shift+tab", "down")
            await self.settle(pilot)
            self.assertIs(self.app.focused, tracks)
            self.assertFalse(playlist.display)
            self.assertEqual(timeline.region.height, 0)
            self.assertFalse(toggle.display)
            self.assertTrue(screen.query_one(".parameter-switch").visible)
            self.assertEqual(self.host.track_focus.snapshot()[0], 0)
            await pilot.press("up")
            await self.settle(pilot)
            self.assertTrue(toggle.display)
            self.assertFalse(playlist.display)

    async def test_index_drag_only_loads_released_slot_and_clicks_still_work(self):
        async with self.app.run_test(size=(100, 26)) as pilot:
            await self.settle(pilot)
            slider = self.app.screen.query(".parameter-slider").first()
            await pilot.mouse_down(slider, offset=(slider.size.width // 2, 0))
            await self.settle(pilot)
            self.assertEqual(self.writes, [])

            await pilot.mouse_up(slider, offset=(slider.size.width - 1, 0))
            await self.settle(pilot)
            self.assertEqual(self.writes, [("index", 8)])
            await pilot.click(".parameter-switch")
            await self.settle(pilot)
            self.assertTrue(self.plugin.values["play"])

    async def test_seek_drag_applies_only_released_position(self):
        self.track.deck.update(loading=True, requested_index=2)
        async with self.app.run_test(size=(100, 26)) as pilot:
            await self.settle(pilot)
            slider = self.app.screen.query(".parameter-slider").last()
            await pilot.mouse_down(slider, offset=(slider.size.width // 2, 0))
            await self.settle(pilot)
            self.assertEqual(self.writes, [])

            await pilot.mouse_up(slider, offset=(slider.size.width - 1, 0))
            await self.settle(pilot)
            self.assertEqual(self.writes, [("seek", 30)])
            await pilot.click(".parameter-switch")
            await self.settle(pilot)
            self.assertTrue(self.plugin.values["play"])

    async def test_mixer_fader_updates_before_release(self):
        async with self.app.run_test(size=(100, 26)) as pilot:
            await self.settle(pilot)
            await pilot.press("f5")
            await self.settle(pilot)
            fader = self.app.screen.query(".parameter-slider").first()
            await pilot.mouse_down(fader)
            await self.settle(pilot)
            self.assertEqual(self.track.gain, 0.0)

            await pilot.mouse_up(fader, offset=(fader.size.width - 1, 0))
            await self.settle(pilot)
            self.assertEqual(self.track.gain, 1.0)

    async def test_lost_release_and_page_switch_do_not_leave_a_drag_active(self):
        async with self.app.run_test(size=(100, 26)) as pilot:
            await self.settle(pilot)
            slider = self.app.screen.query(".parameter-slider").first()
            await pilot.mouse_down(slider, offset=(slider.size.width - 1, 0))
            await pilot.hover(".parameter-switch")
            await pilot.click(".parameter-switch")
            await self.settle(pilot)
            self.assertEqual(self.writes, [("play", True)])

            await pilot.mouse_down(slider, offset=(slider.size.width - 1, 0))
            await pilot.press("f5")
            await self.settle(pilot)
            self.assertEqual(self.app.active_page, "f5")
            await pilot.press("f6")
            await self.settle(pilot)
            await pilot.click(".parameter-switch")
            await self.settle(pilot)
            self.assertEqual(self.writes, [("play", True), ("play", False)])
