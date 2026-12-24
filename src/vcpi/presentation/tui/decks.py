"""Browse deck playlists with a waveform and transport for the loaded song."""

from collections.abc import Callable
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import Button, Label, OptionList, Static
from textual.widgets.option_list import Option

from vcpi.presentation.terminal_text import terminal_literal
from vcpi.presentation.tui import BANGFACE_YELLOW, DVAISKA_GREEN, STATUS_ERROR
from vcpi.presentation.tui.deck_timeline import DeckTimeline
from vcpi.presentation.tui.loop_recorder import LoopRecorderControls


_SongRow = tuple[int, str, float | None, str]
_SONG_MARKER_STYLES = {
    "Loaded": f"bold {DVAISKA_GREEN}",
    "Requested": f"bold {BANGFACE_YELLOW}",
    "Failed": f"bold {STATUS_ERROR}",
}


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
    DeckControls #deck-back { width: 18; }
    DeckControls #deck-song, DeckControls #deck-footer { height: auto; }
    DeckControls .deck-heading { height: 1; }
    DeckControls.-playlist { height: 1fr; margin-bottom: 0; }
    DeckControls #deck-playlist { height: 1fr; }
    DeckControls .deck-actions { height: 1; }
    DeckControls .deck-actions Button { min-width: 8; width: auto; margin-right: 1; }
    DeckControls #deck-status { height: 1; color: $warning; }
    """

    def __init__(self, view_changed: Callable[[bool], None]):
        super().__init__()
        self.display = False
        self._view_changed = view_changed
        self._playlist_open = False
        self._deck: dict[str, Any] | None = None
        self._song_scope: tuple[int, int] | None = None
        self._rows: dict[str, _SongRow] = {}
        self._playlist = OptionList(id="deck-playlist")
        self._playlist.display = False
        self._playlist_toggle = Button("Show Playlist", id="deck-playlist-toggle", classes="panel-action")
        self._playlist_toggle.display = False
        self._back = Button("Back to Tracks", id="deck-back", classes="panel-action")
        self._back.display = False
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
        yield Horizontal(self._heading, self._playlist_toggle, self._back, id="deck-header")
        yield Vertical(self._loaded, self._transport, self._requested, self._song_id, self._timeline, id="deck-song")
        yield self._playlist
        yield Vertical(
            Horizontal(self._play, self._cue, self._cue_set, self._recorder.record_button, classes="deck-actions"),
            self._status, self._recorder, id="deck-footer",
        )

    def focus_first(self) -> bool:
        if self._playlist_open:
            self._playlist.focus()
        elif self._rows:
            self._playlist_toggle.focus()
        elif self._recorder.display and not self._recorder.record_button.disabled:
            self._recorder.record_button.focus()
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
        if event.button is self._recorder.record_button:
            if payload := self._recorder.record_request():
                self.post_message(LoopRecorderControls.Apply(payload))
            return
        if event.button is self._playlist_toggle:
            self._set_playlist_open(True)
            return
        if event.button is self._back:
            self.close_view()
            return
        if event.button not in (self._play, self._cue, self._cue_set):
            return
        deck = self._deck
        if deck and deck["loaded"] and not deck["switching"] and not deck["failed"]:
            self._apply(event.button.id, deck["loaded"])

    def show_deck(self, deck: dict[str, Any] | None, loop: dict[str, Any] | None) -> None:
        self._recorder.show_target(loop)
        show_cue = loop is None
        if deck == self._deck and self._cue.display == show_cue:
            return
        self._cue.display = self._cue_set.display = show_cue
        self._deck = deck
        self.display = deck is not None
        self._show_playlist(deck)
        self._timeline.show_deck(deck)
        self._update_heading()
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
            if show_cue:
                cue = "unset" if deck["cue"] is None else _time(deck["cue"])
                transport_cue = f"  ·  Cue {cue}"
            else:
                transport_cue = ""
            self._loaded.update(_line("Loaded: " + terminal_literal(deck["title"] or loaded)))
            self._transport.update(_line(f"{transport}  {position}/{duration}{transport_cue}"))
        else:
            self._loaded.update("No song loaded.")
        if deck["requested"] in self._rows:
            slot, title, _, _ = self._rows[deck["requested"]]
            label = "Requested" if deck["switching"] else "Request failed"
            self._requested.update(_line(f"{label}: {slot} · {terminal_literal(title)}"))
        self._status.update(_line(terminal_literal(deck["error"] or "")))

    def close_view(self) -> bool:
        if not self._playlist_open:
            return False
        self._set_playlist_open(False)
        if self._playlist_toggle.display:
            self._playlist_toggle.focus()
        return True

    def _update_heading(self) -> None:
        source = "Loop" if self._recorder.display else "Deck"
        self._heading.update(f"{source} Playlist" if self._playlist_open else source)

    def _set_playlist_open(self, opened: bool) -> None:
        self._playlist_open = opened
        self.set_class(opened, "-playlist")
        self._update_heading()
        self._playlist.display = self._back.display = opened
        self._playlist_toggle.display = not opened and bool(self._rows)
        self._view_changed(opened)
        if opened:
            self._playlist.focus()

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
        scope_changed = scope != self._song_scope
        if scope_changed or tuple(rows) != tuple(self._rows):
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
        if self._playlist_open and (scope_changed or not rows):
            self._set_playlist_open(False)
        else:
            self._playlist_toggle.display = not self._playlist_open and bool(rows)

    @staticmethod
    def _song_prompt(slot: int, title: str, bpm: float | None, marker: str) -> Text:
        tempo = f"{bpm:.1f} BPM" if bpm else "pending" if bpm is None else "no grid"
        style = _SONG_MARKER_STYLES.get(marker, "dim")
        return Text.assemble(f"{slot:>4}  {tempo:>10}  ", (f"{marker:9} ", style), terminal_literal(title),
                             no_wrap=True, overflow="ellipsis")
