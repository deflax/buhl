"""Exercise parameter edits and mouse routing when deck controls change shape."""

import json
from threading import RLock
from types import SimpleNamespace
import unittest

from prompt_toolkit.buffer import Buffer
from rich.text import Text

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
        engine = SimpleNamespace(state_lock=RLock(), tracks=[self.track], set_parameter=self.set_parameter,
                                 set_track_state=self.set_track_state, running=False, master_gain=1.0)
        cue = SimpleNamespace(snapshot=lambda: SimpleNamespace(armed=False, route=None))
        self.host = SimpleNamespace(engine=engine, track_focus=TrackFocus(), outputs=SimpleNamespace(cue=cue))
        self.app = _PanelApp({"f5": (MIXER_PANEL_REQUEST, MixerPanel), "f6": (PARAMETER_PANEL_REQUEST, ParameterPanel)},
                             "f6", Text("> "), self.request, Buffer(), lambda key: None)

    def set_parameter(self, index, name, value, *, fx_index):
        self.writes.append((name, value))
        self.plugin.values[name] = value
        if name == "index" or (name == "seek" and self.track.deck.get("loading")):
            if self.track.deck.get("loading"):
                self.plugin.values["index"] = self.track.deck.pop("requested_index")
                self.track.deck["loading"] = False
            self.plugin.parameters["seek"].range = (0, 90)
        return value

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
