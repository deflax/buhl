"""Exercise Signal Check's blocker and route rendering."""

import json
import unittest

from prompt_toolkit.buffer import Buffer
from rich.text import Text
from textual.content import Content

from vcpi.commands.signal_panel import SIGNAL_PANEL_REQUEST
from vcpi.models import NUM_TRACKS
from vcpi.presentation.tui.panels import _PanelApp
from vcpi.presentation.tui.signal_check import SignalCheckPanel


OWNER_FAILURE = "Audio owner failed: audio callback stopped making progress; owner stopped"


def make_app(*, name="Deck 1", notice=None, stages=None) -> _PanelApp:
    def request(_protocol: str, _data: dict[str, object]) -> list[str]:
        return [json.dumps({
            "track": 1,
            "tracks": [name] + [None] * (NUM_TRACKS - 1),
            "notice": notice if notice is not None else {"text": OWNER_FAILURE, "severity": "error", "panel": "audio"},
            "stages": stages if stages is not None else [{"label": "Master out", "text": "closed", "panel": "audio"}],
            "meters": {"track": None, "master": None},
        })]

    return _PanelApp({"signal": (SIGNAL_PANEL_REQUEST, SignalCheckPanel)}, "signal", Text("> "),
                     request, Buffer(), lambda key: None)


class SignalCheckPanelTests(unittest.IsolatedAsyncioTestCase):
    async def test_audio_owner_failure_is_visible_without_closing_panel(self):
        app = make_app()
        async with app.run_test(size=(110, 26)) as pilot:
            await pilot.pause()
            if app.pending is not None:
                await app.pending
                await pilot.pause()
            notice = app.screen.query_one("#signal-notice").render()
            assert isinstance(notice, Content)
            self.assertEqual(notice.plain, f"First known blocker · 4 Audio\n{OWNER_FAILURE}")
            await pilot.press("f1")
        self.assertEqual(app.return_value, [])

    async def test_empty_track_shows_tracks_destination_in_blocker_and_route(self):
        app = make_app(
            name=None,
            notice={"text": "Empty track", "severity": "warning", "panel": "tracks"},
            stages=[{"label": "Source", "text": "Empty", "panel": "tracks"}],
        )
        async with app.run_test(size=(110, 26)) as pilot:
            await pilot.pause()
            if app.pending is not None:
                await app.pending
                await pilot.pause()
            notice = app.screen.query_one("#signal-notice").render()
            route = app.screen.query_one("#signal-stages").render()
            self.assertEqual(notice.plain, "First known blocker · 3 Tracks\nEmpty track")
            self.assertIn("Source [3 Tracks]: Empty", route.plain)
            await pilot.press("f1")
        self.assertEqual(app.return_value, [])
