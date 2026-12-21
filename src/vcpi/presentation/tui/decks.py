"""Browse deck playlists with a waveform and transport for the loaded song."""

from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import Button, Label, OptionList, Static
from textual.widgets.option_list import Option

from vcpi.presentation.terminal_text import terminal_literal
from vcpi.presentation.tui.deck_timeline import DeckTimeline
from vcpi.presentation.tui.loop_recorder import LoopRecorderControls


_SongRow = tuple[int, str, float | None, str]


def _time(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}:{seconds:02d}"


def _line(text: str) -> Text:
    return Text(text, no_wrap=True, overflow="ellipsis")


class DeckControls(Vertical):
    class Apply(Message):
        def __init__(self, payload: dict[str, object]):
            super().__init__()
            self.payload = payload

    DEFAULT_CSS = """
    DeckControls { height: auto; margin-bottom: 1; }
    DeckControls #deck-header { height: 1; }
    DeckControls #deck-header Label { width: 1fr; }
    DeckControls #deck-playlist-toggle { width: 17; }
    DeckControls #loop-toggle { width: 16; }
    DeckControls .deck-heading { height: 1; }
    DeckControls #deck-playlist { height: auto; max-height: 7; }
    DeckControls .deck-actions { height: 1; }
    DeckControls .deck-actions Button { min-width: 8; width: auto; margin-right: 1; }
    DeckControls #deck-status { height: 1; color: $warning; }
    """

    def __init__(self):
        super().__init__()
        self.display = False
        self._deck: dict[str, Any] | None = None
        self._song_scope: tuple[int, int] | None = None
        self._rows: dict[str, _SongRow] = {}
        self._playlist = OptionList(id="deck-playlist")
        self._playlist.display = False
        self._playlist_toggle = Button("Show Playlist", id="deck-playlist-toggle",
                                       classes="panel-action panel-view-toggle")
        self._playlist_toggle.display = False
        self._recorder = LoopRecorderControls()
        self._heading = Label("Deck", classes="panel-heading", markup=False)
        self._song_id = Static(classes="deck-heading", markup=False)
        self._timeline = DeckTimeline(id="deck-timeline")
        self._timeline.display = False
        self._loaded = Static(classes="deck-heading", markup=False)
        self._transport = Static(classes="deck-heading", markup=False)
        self._requested = Static(classes="deck-heading", markup=False)
        self._play = Button("Play", id="play_toggle", classes="panel-action", disabled=True)
        self._cue = Button("Cue", id="cue", classes="panel-action", disabled=True)
        self._cue_set = Button("Set Cue", id="cue_set", classes="panel-action", disabled=True)
        self._status = Static(id="deck-status", markup=False)

    def compose(self) -> ComposeResult:
        yield Horizontal(self._heading, self._playlist_toggle, self._recorder.toggle, id="deck-header")
        yield self._loaded
        yield self._transport
        yield self._requested
        yield self._song_id
        yield self._timeline
        yield self._playlist
        yield Horizontal(self._play, self._cue, self._cue_set, classes="deck-actions")
        yield self._status
        yield self._recorder

    def focus_first(self) -> bool:
        if self._rows:
            self._playlist_toggle.focus()
        elif self._recorder.toggle.display:
            self._recorder.toggle.focus()
        elif self.display and not self._play.disabled:
            self._play.focus()
        else:
            return False
        return True

    def _apply(self, action: str, song_id: str, **fields: object) -> None:
        deck = self._deck
        assert deck is not None
        self.post_message(self.Apply({"track": deck["track"], "generation": deck["generation"],
                                      "song_id": song_id, "action": action, **fields}))

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        deck = self._deck
        if deck is None or deck["failed"] or event.option.id not in self._rows:
            return
        slot, _, _, marker = self._rows[event.option.id]
        if marker not in {"Excluded", "Requested"} and not (
                event.option.id == deck["loaded"] and not deck["switching"]):
            self._apply("select", event.option.id, slot=slot)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button is self._recorder.toggle:
            self._recorder.toggle_details()
            return
        if event.button is self._playlist_toggle:
            self._set_playlist_open(not self._playlist.display)
            return
        if event.button not in (self._play, self._cue, self._cue_set):
            return
        deck = self._deck
        if deck and deck["loaded"] and not deck["switching"] and not deck["failed"]:
            self._apply(event.button.id, deck["loaded"])

    def show_recorder(self, target: dict[str, Any] | None) -> None:
        self._recorder.show_target(target)

    def show_deck(self, deck: dict[str, Any] | None) -> None:
        if deck == self._deck:
            return
        self._deck = deck
        self.display = deck is not None
        self._show_playlist(deck)
        self._timeline.show_deck(deck)
        if deck is None:
            return
        loaded = deck["loaded"]
        self._song_id.display = self._transport.display = bool(loaded)
        enabled = bool(deck and loaded and not deck["switching"] and not deck["failed"])
        self._requested.display = bool(deck and deck["requested"] in self._rows)
        for button in (self._play, self._cue, self._cue_set):
            button.disabled = not enabled
        self._status.display = bool(deck["error"])
        self._play.label = "Pause" if deck["playing"] else "Play"
        if loaded:
            self._song_id.update(_line("ID: " + terminal_literal(loaded)))
            transport = "Playing" if deck["playing"] else "Paused"
            if deck["state"] in {"buffering", "ended"}:
                transport += f" ({deck['state']})"
            position, duration = _time(deck["position"]), _time(deck["duration"])
            cue = "unset" if deck["cue"] is None else _time(deck["cue"])
            self._loaded.update(_line("Loaded: " + terminal_literal(deck["title"] or loaded)))
            self._transport.update(_line(f"{transport}  {position}/{duration}  ·  Cue {cue}"))
        else:
            self._loaded.update("No song loaded.")
        if deck["requested"] in self._rows:
            slot, title, _, _ = self._rows[deck["requested"]]
            label = "Requested" if deck["switching"] else "Request failed"
            self._requested.update(_line(f"{label}: {slot} · {terminal_literal(title)}"))
        self._status.update(_line(terminal_literal(deck["error"] or "")))

    def _set_playlist_open(self, opened: bool) -> None:
        self._playlist.display = opened
        self._playlist_toggle.label = "Hide Playlist" if opened else "Show Playlist"

    def _show_playlist(self, deck: dict[str, Any] | None) -> None:
        scope = (deck["track"], deck["generation"]) if deck else None
        rows: dict[str, _SongRow] = {}
        if deck is not None:
            for song in deck["songs"]:
                song_id = song["id"]
                if song_id == deck["loaded"]:
                    marker = "Loaded"
                elif song_id == deck["requested"]:
                    marker = "Requested" if deck["switching"] else "Failed"
                elif song["excluded"]:
                    marker = "Excluded"
                else:
                    marker = ""
                rows[song_id] = (song["slot"], song["title"], song["bpm"], marker)
        self._playlist_toggle.display = bool(rows)
        if self._playlist.display and (scope != self._song_scope or not rows):
            self._set_playlist_open(False)
        if scope != self._song_scope or tuple(rows) != tuple(self._rows):
            index = self._playlist.highlighted
            option = (self._playlist.get_option_at_index(index)
                      if index is not None and scope == self._song_scope else None)
            wanted = option.id if option is not None else deck["loaded"] if deck else None
            self._playlist.clear_options().add_options(Option(self._song_prompt(*row), id=song_id)
                                                       for song_id, row in rows.items())
            if wanted in rows:
                self._playlist.highlighted = self._playlist.get_option_index(wanted)
        else:
            for i, (song_id, row) in enumerate(rows.items()):
                if row != self._rows[song_id]:
                    self._playlist.replace_option_prompt_at_index(i, self._song_prompt(*row))
        self._song_scope, self._rows = scope, rows

    @staticmethod
    def _song_prompt(slot: int, title: str, bpm: float | None, marker: str) -> Text:
        tempo = f"{bpm:.1f} BPM" if bpm else "pending" if bpm is None else "no grid"
        style = {"Loaded": "bold green", "Requested": "bold yellow", "Failed": "bold red"}.get(marker, "dim")
        return Text.assemble(f"{slot:>4}  {tempo:>10}  ", (f"{marker:9} ", style), terminal_literal(title),
                             no_wrap=True, overflow="ellipsis")
