"""Exercise parameter edits and mouse routing when deck controls change shape."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from prompt_toolkit.buffer import Buffer
from rich.console import Console
from rich.text import Text
from textual.widgets import Input, OptionList

from vcpi.audio_state import ParameterSnapshot, PluginSnapshot, TrackSnapshot
from vcpi.commands.parameter_panel import PARAMETER_PANEL_REQUEST, parameter_panel_request
from vcpi.commands.track_setup import TRACK_SETUP_REQUEST
from vcpi.models import TrackFocus
from vcpi.presentation.tui import BANGFACE_YELLOW, DVAISKA_GREEN, VIOLACEA_VIOLET
from vcpi.presentation.tui.controls import TrackWorkspace
from vcpi.presentation.tui.panels import _PanelApp
from vcpi.server import VcpiServer
from vcpi.sessions.restore import FailedPlaylist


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
                                 set_track_state=self.set_track_state, running=True,
                                 track_peak=lambda index: (0.5, 0.1)[index], master_peak=0.25, master_gain=1.0,
                                 master_effects=[PluginSnapshot(3, name="Limiter")])
        engine.set_master_gain = lambda value: setattr(engine, "master_gain", value)
        self.cue_state = SimpleNamespace(armed=False, route=None, level=0.5, mix=0.0, error="")
        cue = SimpleNamespace(snapshot=lambda: self.cue_state,
                              set_level=lambda value: setattr(self.cue_state, "level", value))
        self.host = SimpleNamespace(engine=engine, track_focus=TrackFocus(), outputs=SimpleNamespace(cue=cue),
                                    loop_recorder=SimpleNamespace(progress=None),
                                    midi=SimpleNamespace(midimix=SimpleNamespace(refresh_leds=lambda _: None)),
                                    screen_pages=SimpleNamespace(activity=lambda _: None))
        self.host.failed_playlists = {}
        self.host.load_pd_patch = self.load_patch
        self.host.remove_effect = self.remove_effect
        self.host.remove_instrument = self.remove_instrument
        self.setup_edits = []
        self.server = VcpiServer(self.host, Path("unused.sock"))
        page = (PARAMETER_PANEL_REQUEST, TrackWorkspace)
        self.app = _PanelApp({"tracks": page, "audio": page}, "tracks", Text("> "), self.request, Buffer(),
                             lambda key: None)

    def set_parameter(self, index, name, value, *, fx_index=None):
        self.writes.append((name, value))
        self.host.engine.tracks[index].plugin.values[name] = value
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

    def load_patch(self, index, path):
        self.setup_edits.append(("load", index, path))
        old = self.host.engine.tracks[index]
        plugin = PluginSnapshot(4, parameters={"enabled": ParameterSnapshot(kind="bool")}, values={"enabled": True})
        self.host.engine.tracks[index] = TrackSnapshot(
            Path(path).stem, path, plugin, generation=old.generation + 1 if old else 1, source_type="pd")

    def remove_effect(self, index, slot):
        effects = self.host.engine.master_effects if index is None else self.host.engine.tracks[index].effects
        self.setup_edits.append(("remove", index, effects.pop(slot).name))

    def remove_instrument(self, index):
        self.setup_edits.append(("clear", index))
        self.host.engine.tracks[index] = None
        self.host.failed_playlists.pop(index, None)

    def request(self, protocol, data):
        if protocol == TRACK_SETUP_REQUEST:
            reply, _ = self.server._run_command(protocol + " " + json.dumps(data), "test")
            return reply.splitlines()
        return [json.dumps(parameter_panel_request(self.host, json.dumps(data)))]

    async def settle(self, pilot):
        await pilot.pause()
        while self.app.pending is not None:
            await self.app.pending
            await pilot.pause()

    async def test_long_track_name_keeps_one_browser_row_and_wraps_in_detail(self):
        name = "Cardinal:Wide 界界界界界界界界界界 track with a long descriptive name at the end"
        self.track.name = name
        self.lead.name = "plugdata:Lead"
        self.track.muted = self.track.solo = True
        async with self.app.run_test(size=(80, 26)) as pilot:
            await self.settle(pilot)
            tracks = self.app.screen.query_one("#parameter-tracks", OptionList)
            detail = self.app.screen.query_one("#selected-channel")
            narrow_row = tracks.render_line(0).text.rstrip()
            self.assertRegex(narrow_row, r"^01 [█·]{6} MS v…$")
            self.assertRegex(tracks.render_line(1).text, r"^02 [█·]{6} ·· p")
            self.assertEqual(detail.render().plain, f"Track 01 · {name}")
            self.assertGreater(detail.region.height, 1)

            await pilot.resize_terminal(130, 26)
            wide_row = tracks.render_line(0).text.rstrip()
            self.assertRegex(wide_row, r"^01 [█·]{6} MS vcv:Wide ")
            self.assertTrue(wide_row.endswith("…"))
            self.assertTrue(wide_row.startswith(narrow_row[:-1]))
            self.assertGreater(len(wide_row), len(narrow_row))
            self.assertIn("界", wide_row)
            self.assertRegex(tracks.render_line(1).text.rstrip(), r"^02 [█·]{6} ·· pd:Lead$")
            self.assertEqual(detail.region.height, 1)

            await pilot.press("down")
            await self.settle(pilot)
            self.assertEqual(detail.render().plain, "Track 02 · plugdata:Lead")

    async def test_playlist_keeps_track_browser_and_retains_song_selection_and_transport(self):
        self.track.deck.update(
            tracks=[{"id": str(i), "title": f"Song {i}"} for i in range(1, 13)],
            track_id="1", requested_track_id="1", duration=90,
            waveform=bytes((128, 255, 0, 128, 0, 0, 128, 0, 255, 0, 0, 0)))
        async with self.app.run_test(size=(100, 26)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            tracks = screen.query_one("#parameter-tracks", OptionList)
            playlist = screen.query_one("#deck-playlist", OptionList)
            toggle = screen.query_one("#deck-playlist-toggle")
            clear = screen.query_one("#workspace-release")
            timeline = screen.query_one("#deck-timeline")
            play = screen.query_one("#play_toggle")
            slider = screen.query("#track-parameters .parameter-slider").first()
            self.assertFalse(playlist.display)
            self.assertEqual(toggle.region.y, clear.region.y)
            self.assertEqual(toggle.region.x, clear.region.right + 1)
            self.assertLess(toggle.region.y, timeline.region.y)
            wave = timeline.render()
            width = timeline.content_size.width
            samples = [2 * (width + 1) + width * i // 8 for i in (1, 3, 5, 7)]
            self.assertEqual("".join(wave.plain[i] for i in samples), "███·")
            console = Console()
            styles = [wave.get_style_at_offset(console, i) for i in samples]
            self.assertEqual([style.color.name if style.color else None for style in styles],
                             [VIOLACEA_VIOLET.lower(), DVAISKA_GREEN.lower(), BANGFACE_YELLOW.lower(), None])
            self.assertTrue(styles[-1].dim)
            self.assertLess(play.region.y, slider.region.y)
            sidebar = tracks.region

            await pilot.press("f9")
            self.assertIs(self.app.screen, screen)
            await pilot.click(play)
            await self.settle(pilot)
            self.assertTrue(self.track.deck["play"])
            self.assertEqual(timeline.render().plain.splitlines()[:3], wave.plain.splitlines()[:3])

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
            self.assertTrue(screen.query_one("#track-parameters .parameter-switch").visible)
            self.assertEqual(self.host.track_focus.snapshot()[0], 0)
            await pilot.press("up")
            await self.settle(pilot)
            self.assertTrue(toggle.display)
            self.assertFalse(playlist.display)

    async def test_index_drag_only_loads_released_slot_and_clicks_still_work(self):
        async with self.app.run_test(size=(100, 26)) as pilot:
            await self.settle(pilot)
            slider = self.app.screen.query("#track-parameters .parameter-slider").first()
            await pilot.mouse_down(slider, offset=(slider.size.width // 2, 0))
            await self.settle(pilot)
            self.assertEqual(self.writes, [])

            await pilot.mouse_up(slider, offset=(slider.size.width - 1, 0))
            await self.settle(pilot)
            self.assertEqual(self.writes, [("index", 8)])
            await pilot.click("#track-parameters .parameter-switch")
            await self.settle(pilot)
            self.assertTrue(self.plugin.values["play"])

    async def test_seek_drag_applies_only_released_position(self):
        self.track.deck.update(loading=True, requested_index=2)
        async with self.app.run_test(size=(100, 26)) as pilot:
            await self.settle(pilot)
            slider = self.app.screen.query("#track-parameters .parameter-slider").last()
            await pilot.mouse_down(slider, offset=(slider.size.width // 2, 0))
            await self.settle(pilot)
            self.assertEqual(self.writes, [])

            await pilot.mouse_up(slider, offset=(slider.size.width - 1, 0))
            await self.settle(pilot)
            self.assertEqual(self.writes, [("seek", 30)])
            await pilot.click("#track-parameters .parameter-switch")
            await self.settle(pilot)
            self.assertTrue(self.plugin.values["play"])

    async def test_tracks_shortcuts_navigate_without_stealing_digits_from_edits(self):
        self.app._edit_prompt = lambda key: self.app.buffer.insert_text(key.data)
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            await pilot.press("f4")
            await self.settle(pilot)
            self.assertEqual(self.app.active_page, "audio")
            await pilot.press("3")
            await self.settle(pilot)
            self.assertEqual(self.app.active_page, "tracks")
            self.app.buffer.insert_text("get 1")
            await pilot.press("f4")
            await self.settle(pilot)
            self.assertEqual(self.app.active_page, "audio")
            self.assertEqual(self.app.buffer.text, "get 1")
            self.app.buffer.reset()
            await pilot.press("f3")
            await self.settle(pilot)
            self.assertEqual(self.app.active_page, "tracks")
            screen = self.app.screen
            tracks = screen.query_one("#parameter-tracks")
            self.assertIs(self.app.focused, tracks)
            await pilot.press("9", "4", "5")
            self.assertEqual(self.app.buffer.text, "945")
            self.app.buffer.reset()
            strip = screen.query_one("#mix-strip")

            entry = strip.query_one(Input)
            entry.focus()
            await pilot.press("ctrl+a", "0", ".", "5", "1")
            self.assertEqual(entry.value, "0.51")
            await pilot.press("enter")
            await self.settle(pilot)
            self.assertAlmostEqual(self.track.gain, 0.51)

            strip.query_one(".parameter-slider").focus()
            await pilot.press("1")
        self.assertEqual(self.app.return_value, [])

    async def test_mixer_fader_updates_before_release(self):
        async with self.app.run_test(size=(100, 30)) as pilot:
            await self.settle(pilot)
            fader = self.app.screen.query_one("#mix-strip .parameter-slider")
            meter = self.app.screen.query_one(".mixer-output")
            strip = self.app.screen.query_one("#mix-strip")
            self.assertLessEqual(meter.region.bottom, fader.region.y)
            self.assertEqual(meter.region.x, strip.region.x)
            width = meter.region.width
            self.assertEqual(width, strip.region.width)
            bar = meter.render().plain.splitlines()[1]
            self.assertGreater(bar.count("█"), width * 0.85)
            self.assertLess(bar.count("█"), width)
            await pilot.mouse_down(fader)
            await self.settle(pilot)
            self.assertEqual(self.track.gain, 0.0)

            await pilot.mouse_up(fader, offset=(fader.size.width - 1, 0))
            await self.settle(pilot)
            self.assertEqual(self.track.gain, 1.0)

            span = fader.size.width - 1
            midpoint = span // 2
            await pilot.click(fader, offset=(midpoint, 0))
            await self.settle(pilot)
            self.assertAlmostEqual(self.track.gain, midpoint / span)
            await pilot.press("right")
            await self.settle(pilot)
            self.assertAlmostEqual(self.track.gain, (midpoint + 1) / span)

            self.host.engine.track_peak = lambda index: 1.0 if index == 0 else 0.1
            await pilot.pause(TrackWorkspace.refresh_interval)
            await self.settle(pilot)
            self.assertEqual(meter.render().plain, "Audio Out !\n" + "█" * width)

            self.host.engine.running = False
            await pilot.pause(TrackWorkspace.refresh_interval)
            await self.settle(pilot)
            self.assertEqual(meter.render().plain, "Audio Out\n" + "·" * width)

            await pilot.resize_terminal(72, 24)
            await self.settle(pilot)
            self.assertLess(meter.region.width, width)
            self.assertEqual(meter.region.width, strip.region.width)
            self.assertEqual(meter.render().plain, "Audio Out\n" + "·" * strip.region.width)

    async def test_lost_release_and_tab_focus_do_not_leave_a_drag_active(self):
        async with self.app.run_test(size=(100, 26)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            slider = screen.query("#track-parameters .parameter-slider").first()
            play = screen.query_one("#track-parameters .parameter-switch")
            await pilot.mouse_down(slider, offset=(slider.size.width - 1, 0))
            await pilot.hover(play)
            await pilot.click(play)
            await self.settle(pilot)
            self.assertEqual(self.writes, [("play", True)])

            await pilot.mouse_down(slider, offset=(slider.size.width - 1, 0))
            await pilot.press("tab")
            await self.settle(pilot)
            self.assertIsNone(self.app.mouse_captured)
            self.assertIs(self.app.screen, screen)
            await pilot.press("shift+tab")
            await self.settle(pilot)
            self.assertIs(self.app.focused, slider)
            await pilot.click(play)
            await self.settle(pilot)
            self.assertEqual(self.writes, [("play", True), ("play", False)])

    async def test_source_mixer_and_inserts_keep_the_same_browsed_track(self):
        insert = PluginSnapshot(5, name="Delay", parameters={"bypass": ParameterSnapshot(kind="bool")},
                                values={"bypass": False})
        self.lead.effects.append(insert)
        deck_gain, lead_gain = self.track.gain, self.lead.gain
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            tracks = screen.query_one("#parameter-tracks", OptionList)
            tracks.focus()
            await pilot.press("down")
            await self.settle(pilot)
            parameter = screen.query_one("#track-parameters .parameter-switch")
            fader = screen.query_one("#mix-strip .parameter-slider")
            insert_switch = screen.query_one("#insert-parameters .parameter-switch")
            self.assertLess(parameter.region.y, fader.region.y)
            self.assertLess(fader.region.y, insert_switch.region.y)
            parameter.focus()
            await pilot.press("space", "tab", "left")
            await self.settle(pilot)
            self.assertTrue(self.lead.plugin.values["shape"])
            self.assertLess(self.lead.gain, lead_gain)
            self.assertEqual(self.track.gain, deck_gain)
            self.assertIs(self.app.screen, screen)
            self.assertEqual(tracks.highlighted, 1)
            self.assertEqual(self.host.track_focus.snapshot()[0], 0)
            self.assertRegex(tracks.get_option_at_index(1).prompt.plain, r"^02 ████·· ")
            meter = screen.query_one(".mixer-output")
            width = meter.region.width
            filled = width * 2 // 3
            self.assertEqual(meter.render().plain, "Audio Out\n" + "█" * filled + "·" * (width - filled))
            self.assertIs(self.app.focused, fader)

            sliders = list(screen.query("#mix-details .parameter-slider"))
            self.assertEqual(len(sliders), 4)
            eq, *_, delay = sliders
            await pilot.press("tab", "tab", "tab", "tab")
            self.assertIs(self.app.focused, eq)
            self.assertLess(fader.region.y, eq.region.y)
            self.assertLess(eq.region.y, insert_switch.region.y)
            await pilot.press("right")
            await self.settle(pilot)
            self.assertGreater(self.lead.eq_low, 0)
            delay.focus()
            await pilot.press("right")
            await self.settle(pilot)
            self.assertGreater(self.lead.delay_ms, 0)
            screen.query("#mix-strip .parameter-switch").first().focus()
            await pilot.press("space")
            await self.settle(pilot)
            self.assertTrue(self.lead.muted)
            self.assertIn("M", tracks.get_option_at_index(1).prompt.plain)

    async def test_master_and_cue_have_only_their_own_controls(self):
        deck_gain = self.track.gain
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            tracks = screen.query_one("#parameter-tracks", OptionList)
            tracks.focus()
            await pilot.press("end")
            await self.settle(pilot)
            await pilot.press("enter")
            master = screen.query_one("#mix-details .parameter-slider")
            self.assertIs(self.app.focused, master)
            await pilot.press("left")
            await self.settle(pilot)
            self.assertAlmostEqual(self.host.engine.master_gain, 1 - 1 / (master.size.width - 1))
            self.assertEqual(self.track.gain, deck_gain)
            self.assertFalse(screen.query_one("#mix-strip").display)
            self.assertEqual(len(screen.query("#track-parameters .parameter-row")), 0)

            tracks.focus()
            await pilot.press("up")
            await self.settle(pilot)
            self.assertIn("Open a cue output", screen.query_one("#mix-details Static").render().plain)
            self.cue_state.route = object()
            await pilot.press("ctrl+r")
            await self.settle(pilot)
            self.assertEqual(len(screen.query("#mix-details .parameter-row")), 3)
            await pilot.press("enter")
            self.assertIs(self.app.focused, screen.query_one("#mix-details .parameter-switch"))
            self.assertEqual(len(screen.query("#track-parameters .parameter-row")), 0)
            cue_level = screen.query("#mix-details .parameter-slider").first()
            span = cue_level.size.width - 1
            await pilot.click(cue_level, offset=(span // 2, 0))
            await self.settle(pilot)
            self.assertAlmostEqual(self.cue_state.level, (span // 2) / span)

    async def test_clearing_then_loading_a_patch_restores_inserts_on_the_same_track(self):
        self.host.engine.tracks.append(None)
        with TemporaryDirectory() as directory:
            self.host.patches_dir = Path(directory)
            path = self.host.patches_dir / "New lead.pd"
            path.touch()
            async with self.app.run_test(size=(80, 24)) as pilot:
                await self.settle(pilot)
                screen = self.app.screen
                tracks = screen.query_one("#parameter-tracks", OptionList)
                tracks.focus()
                await pilot.press("down")
                await self.settle(pilot)
                release = screen.query_one("#workspace-release")
                params = screen.query_one("#mix-details")
                self.assertGreater(params.region.width, 0)
                actions = screen.query_one("#track-actions", OptionList)
                heading = screen.query_one("#track-setup-heading")
                self.assertEqual(heading.render().plain, "Inserts")
                self.assertEqual([o.id for o in actions.options], ["fx"])
                self.assertIn("Lead", tracks.get_option_at_index(1).prompt.plain)
                await pilot.press("down")
                await self.settle(pilot)
                await pilot.press("enter")
                await self.settle(pilot)
                self.assertEqual([o.id for o in actions.options], ["pd", "vcv", "deck", "loop"])
                self.assertEqual(params.region.width, 0)
                self.assertIs(self.app.focused, actions)
                tracks.focus()
                await pilot.press("up")
                await self.settle(pilot)
                self.assertGreater(actions.region.width, 0)
                await pilot.click(release)
                await self.settle(pilot)
                await pilot.click("#track-confirm")
                await self.settle(pilot)
                self.assertIsNone(self.host.engine.tracks[1])
                self.assertEqual(params.region.width, 0)
                self.assertEqual(self.setup_edits, [("clear", 1)])
                self.assertEqual(heading.render().plain, "Source & Inserts")
                self.assertEqual([o.id for o in actions.options], ["pd", "vcv", "deck", "loop"])
                self.assertGreater(actions.region.width, 0)
                await pilot.click(actions, offset=(2, 1))
                self.assertEqual(tracks.highlighted, 1)
                await self.settle(pilot)
                assets = screen.query_one("#track-assets", OptionList)
                self.assertIn("New lead", assets.get_option_at_index(0).prompt.plain)
                await pilot.press("enter", "enter")
                await self.settle(pilot)
                self.assertEqual(self.setup_edits, [("clear", 1)])
                self.assertTrue(tracks.disabled)
                self.assertGreater(tracks.region.width, 0)
                await pilot.click("#track-confirm")
                await self.settle(pilot)

                self.assertIs(self.app.screen, screen)
                self.assertEqual(self.setup_edits, [("clear", 1), ("load", 1, path.stem)])
                self.assertEqual(heading.render().plain, "Inserts")
                self.assertEqual([o.id for o in actions.options], ["fx"])
                self.assertIn("New lead", tracks.get_option_at_index(1).prompt.plain)
                self.assertEqual(tracks.highlighted, 1)
                self.assertEqual(self.host.track_focus.snapshot()[0], 0)
                enabled = screen.query_one("#track-parameters .parameter-switch")
                await pilot.click(enabled)
                await self.settle(pilot)
                self.assertFalse(self.host.engine.tracks[1].plugin.values["enabled"])

    async def test_release_track_requires_confirmation_and_keeps_the_selected_slot(self):
        self.lead.effects.append(PluginSnapshot(5, name="Delay"))
        async with self.app.run_test(size=(80, 14)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            tracks = screen.query_one("#parameter-tracks", OptionList)
            release = screen.query_one("#workspace-release")
            self.assertEqual(release.styles.background.hex, self.app.current_theme.secondary.upper())
            tracks.focus()
            await pilot.press("down")
            await self.settle(pilot)
            await pilot.click(release)
            await self.settle(pilot)
            review = screen.query_one("#track-review")
            self.assertTrue(review.display)
            self.assertEqual(screen.query_one("#mix-details").region.width, 0)
            confirmation = review.query_one("VerticalScroll > Static").render().plain
            self.assertIn("Track 2", confirmation)
            self.assertIn("Delay", confirmation)
            self.assertEqual(self.setup_edits, [])
            self.assertTrue(await pilot.click("#track-cancel"))
            await self.settle(pilot)
            self.assertIs(self.host.engine.tracks[1], self.lead)
            self.assertGreater(screen.query_one("#track-actions").region.width, 0)
            self.assertGreater(screen.query_one("#mix-details").region.width, 0)

            await pilot.click(release)
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#track-confirm"))
            await self.settle(pilot)
            self.assertEqual(self.setup_edits, [("clear", 1)])
            self.assertIsNone(self.host.engine.tracks[1])
            self.assertIs(self.host.engine.tracks[0], self.track)
            self.assertEqual(tracks.highlighted, 1)
            self.assertEqual([o.id for o in screen.query_one("#track-actions", OptionList).options],
                             ["pd", "vcv", "deck", "loop"])
            self.assertFalse(release.display)

    async def test_unavailable_playlist_can_be_cleared_without_a_live_track(self):
        self.host.engine.tracks[0] = None
        self.host.failed_playlists[0] = FailedPlaylist(0, "Opening set", "No cached beat grid", "restore-1")
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            release = screen.query_one("#workspace-release")
            title = screen.query_one("#selected-channel")
            self.assertIn("Opening set (playlist unavailable)", title.render().plain)
            self.assertTrue(await pilot.click(release))
            await self.settle(pilot)
            review = screen.query_one("#track-review")
            self.assertIn("No cached beat grid", review.query_one("VerticalScroll > Static").render().plain)
            self.assertTrue(await pilot.click("#track-cancel"))
            await self.settle(pilot)
            self.assertEqual(self.setup_edits, [])
            self.assertTrue(await pilot.click(release))
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#track-confirm"))
            await self.settle(pilot)
            self.assertEqual(self.setup_edits, [("clear", 0)])
            self.assertIn("Empty track", title.render().plain)
            self.assertFalse(release.display)

    async def test_escape_cancels_an_inflight_setup_preview(self):
        started, release = Event(), Event()
        request = self.app._request
        preview_token = []

        def delayed_request(protocol, data):
            if protocol == TRACK_SETUP_REQUEST and data.get("action") == "preview":
                reply = request(protocol, data)
                preview_token.append(json.loads(reply[0])["token"])
                started.set()
                if not release.wait(5):
                    raise TimeoutError("Preview was not released")
                return reply
            return request(protocol, data)

        self.app._request = delayed_request
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            release_button = screen.query_one("#workspace-release")
            try:
                await pilot.click(release_button)
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                await pilot.press("escape")
            finally:
                release.set()
            await self.settle(pilot)
            self.assertIs(self.app.screen, screen)
            self.assertTrue(release_button.display)
            self.assertGreater(screen.query_one("#track-actions").region.width, 0)
            self.assertFalse(screen.query_one("#parameter-tracks").disabled)
            self.assertFalse(screen.query_one("#track-review").display)
            self.assertEqual(self.setup_edits, [])
            with self.assertRaisesRegex(ValueError, "no longer valid"):
                request(TRACK_SETUP_REQUEST, {"action": "apply", "token": preview_token[0]})

    async def test_setup_handles_cue_and_master_in_the_shared_channel_list(self):
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            tracks = screen.query_one("#parameter-tracks", OptionList)
            tracks.focus()
            await pilot.press("end", "up")
            await self.settle(pilot)
            self.assertIs(self.app.focused, tracks)
            self.assertEqual(screen.query_one("#track-status").region.width, 0)
            await pilot.press("down")
            await self.settle(pilot)
            actions = screen.query_one("#track-actions", OptionList)
            self.assertIs(self.app.focused, tracks)
            self.assertEqual([o.id for o in actions.options], ["fx"])
            self.assertEqual(screen.query_one("#track-setup-heading").render().plain, "Inserts")
            level = screen.query_one("#mix-details .parameter-slider")
            self.assertLess(level.region.y, actions.region.y)
            inserts = screen.query_one("#track-inserts", OptionList)
            inserts.focus()
            await pilot.press("enter")
            await self.settle(pilot)
            await pilot.click("#track-confirm")
            await self.settle(pilot)
            self.assertEqual(self.setup_edits, [("remove", None, "Limiter")])
            tracks.focus()
            await pilot.press("enter")
            self.assertIs(self.app.screen, screen)
            self.assertIs(self.app.focused, screen.query_one("#mix-details .parameter-slider"))

    async def test_loaded_track_insert_setup_is_reachable_below_the_parameters(self):
        insert = PluginSnapshot(5, name="Delay", parameters={"bypass": ParameterSnapshot(kind="bool")},
                                values={"bypass": False})
        self.lead.effects.append(insert)
        async with self.app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            screen = self.app.screen
            heading = screen.query_one("#track-setup-heading")
            self.assertEqual(heading.render().plain, "Inserts")
            self.assertGreaterEqual(heading.region.y, screen.query_one("#mix-details").region.bottom)
            await pilot.press("down")
            await self.settle(pilot)
            parameter = screen.query_one("#insert-parameters .parameter-switch")
            self.assertGreater(heading.region.y, parameter.region.bottom)
            actions = screen.query_one("#track-actions", OptionList)
            self.assertEqual(heading.render().plain, "Inserts")
            self.assertFalse(screen.query_one("#track-source").display)
            self.assertEqual([option.id for option in actions.options], ["fx"])
            parameter.focus()
            await pilot.press("tab", "tab")
            await self.settle(pilot)
            inserts = screen.query_one("#track-inserts", OptionList)
            self.assertIs(self.app.focused, inserts)
            self.assertTrue(await pilot.click(inserts, offset=(2, 1)))
            await self.settle(pilot)
            self.assertTrue(await pilot.click("#track-confirm"))
            await self.settle(pilot)
            self.assertEqual(self.setup_edits, [("remove", 1, "Delay")])
            self.assertFalse(inserts.display)
            self.assertIsNotNone(screen.query_one("#track-parameters .parameter-switch"))

    async def test_add_insert_review_is_clickable_on_a_short_deck_workspace(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Delay.vst3"
            path.touch()

            def load_effect(value, index):
                self.setup_edits.append(("add", index, value))
                self.host.engine.tracks[index].effects.append(PluginSnapshot(5, name=path.stem))

            self.host.load_effect = load_effect
            with patch("vcpi.commands.assets.iter_vst_plugin_paths", return_value=[path]):
                async with self.app.run_test(size=(80, 16)) as pilot:
                    await self.settle(pilot)
                    screen = self.app.screen
                    actions = screen.query_one("#track-actions", OptionList)
                    actions.scroll_visible(animate=False)
                    await pilot.pause()
                    self.assertTrue(await pilot.click(actions, offset=(2, 1)))
                    await self.settle(pilot)
                    await pilot.press("enter", "enter")
                    await self.settle(pilot)

                    review = screen.query_one("#track-review")
                    preview = review.query_one("VerticalScroll > Static")
                    self.assertIn("Add FX 1", preview.render().plain)
                    self.assertIn("Delay.vst3", preview.render().plain)
                    self.assertEqual(self.setup_edits, [])
                    self.assertTrue(await pilot.click("#track-confirm"))
                    await self.settle(pilot)
                    self.assertEqual(self.setup_edits, [("add", 0, str(path))])
                    self.assertFalse(review.display)
