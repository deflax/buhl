"""Exercise Signal Check's rendering of audio owner failures."""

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


def make_app() -> _PanelApp:
    def request(_protocol: str, _data: dict[str, object]) -> list[str]:
        return [json.dumps({
            "track": 1,
            "tracks": ["Deck 1"] + [None] * (NUM_TRACKS - 1),
            "notice": {"text": OWNER_FAILURE, "severity": "error", "panel": "f2"},
            "stages": [{"label": "Master out", "text": "closed", "panel": "f2"}],
            "meters": {"track": None, "master": None},
        })]

    return _PanelApp({"f11": (SIGNAL_PANEL_REQUEST, SignalCheckPanel)}, "f11", Text("> "),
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
            self.assertEqual(notice.plain, f"First known blocker · F2 Audio\n{OWNER_FAILURE}")
            await pilot.press("f1")
        self.assertEqual(app.return_value, [])
