"""The live track workspace and its control widgets."""

from __future__ import annotations

from collections.abc import Callable
from math import isfinite
from typing import Any, NamedTuple

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, HorizontalScroll, Vertical, VerticalScroll
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Button, Input, Label, OptionList, Static, Switch
from textual.widgets.input import Selection

from vcpi.commands.track_setup import TRACK_SETUP_REQUEST
from vcpi.presentation.levels import amplitude_db, db_position, fader_gain
from vcpi.presentation.terminal_text import terminal_literal
from vcpi.presentation.tui.decks import DeckControls
from vcpi.presentation.tui.loop_recorder import LoopRecorderControls
from vcpi.presentation.tui.panels import PanelReply, PanelScreen
from vcpi.presentation.tui.peak_meter import PeakMeter
from vcpi.presentation.tui.track_setup import TrackSetup


class _Slider(Widget, can_focus=True):
    BINDINGS = [Binding("left", "adjust(-1)", show=False),
                Binding("right", "adjust(1)", show=False)]

    def __init__(self, adjust: Callable[[int], None], seek: Callable[[float], None],
                 *, commit_on_release: bool):
        super().__init__(classes="parameter-slider")
        self._adjust = adjust
        self._seek = seek
        self._commit_on_release = commit_on_release
        self._position = 0.0
        self._pointer_offset: int | None = None

    @property
    def span(self) -> int:
        return max(1, self.content_size.width - 1)

    def set_position(self, position: float) -> None:
        if self._position != position:
            self._position = position
            self.refresh()

    def render(self) -> Text:
        span = self.span
        offset = (min(span, self._pointer_offset)
                  if self._commit_on_release and self._pointer_offset is not None
                  else round(span * self._position))
        return Text.assemble(("━" * offset + "●", "bold"), ("─" * (span - offset), "dim"))

    def action_adjust(self, direction: int) -> None:
        self._adjust(direction)

    def _seek_pointer(self, event: events.MouseEvent, *, released: bool = False) -> None:
        span = self.span
        offset = max(0, min(span, event.screen_x - self.content_region.x))
        changed = offset != self._pointer_offset
        self._pointer_offset = offset
        if self._commit_on_release:
            if released:
                self._seek(offset / span)
            elif changed:
                self.refresh()
        elif changed:
            self._seek(offset / span)
        event.stop()

    def _end_drag(self) -> None:
        self.release_mouse()
        self._pointer_offset = None
        if self._commit_on_release:
            self.refresh()

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button == 1:
            self._pointer_offset = None
            self.focus()
            self.capture_mouse()
            self._seek_pointer(event)

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self.app.mouse_captured is self:
            if event.button == 0:
                # Some terminals lose the release when the pointer leaves their surface.
                self._end_drag()
            else:
                self._seek_pointer(event)

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if event.button == 1 and self.app.mouse_captured is self:
            self._seek_pointer(event, released=True)
            self._end_drag()

    def on_blur(self) -> None:
        if self.app.mouse_captured is self:
            self._end_drag()

    def on_unmount(self) -> None:
        # A reply can replace this row while the button is still down.
        self.release_mouse()


def _display(value: object, units: str = "") -> str:
    if value is None:
        return "—"
    if type(value) is bool:
        return "On" if value else "Off"
    text = f"{value:.8g}" if isinstance(value, float) else str(value)
    return terminal_literal(f"{text} {units}" if units else text)


class _ChoiceStrip(HorizontalScroll):
    BINDINGS = [
        Binding("left", "choose(-1)", show=False),
        Binding("right", "choose(1)", show=False),
    ]

    def __init__(self, choices: list[Any], apply: Callable[[], None]):
        self._apply = apply
        self._buttons = [Button(Text(_display(choice)), classes="panel-action parameter-choice") for choice in choices]
        self.index: int | None = None
        super().__init__(*self._buttons, classes="parameter-choices")

    @property
    def first_control(self) -> Button:
        return self._buttons[0 if self.index is None else self.index]

    def select(self, index: int | None) -> None:
        if self.index is not None:
            self._buttons[self.index].remove_class("-selected")
        self.index = index
        if index is not None:
            self._buttons[index].add_class("-selected")

    def action_choose(self, direction: int) -> None:
        focused = self.app.focused
        current = self._buttons.index(focused) if focused in self._buttons else self.index
        index = 0 if current is None else max(0, min(len(self._buttons) - 1, current + direction))
        changed = index != self.index
        self.select(index)
        self._buttons[index].focus()
        if changed:
            self._apply()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        index = self._buttons.index(event.button)
        if index != self.index:
            self.select(index)
            self._apply()


class _ExactValueInput(Input):
    BINDINGS = [Binding("ctrl+a", "select_all", show=False)]
    _shown_value = ""

    @property
    def has_draft(self) -> bool:
        return self.value != self._shown_value

    def mark_synced(self) -> None:
        self._shown_value = self.value

    def action_select_all(self) -> None:
        self.selection = Selection(0, len(self.value))

    def on_click(self, event: events.Click) -> None:
        if event.button == 1 and self.selection.is_empty:
            self.action_select_all()

    def show_value(self, value: str) -> None:
        if self.value != value:
            self.value = value
            if self.has_focus:
                self.action_select_all()
        self.mark_synced()


class _ParameterRow(Vertical):
    class Apply(Message):
        def __init__(self, row: _ParameterRow, value: object):
            super().__init__()
            self.row = row
            self.value = value

    def __init__(self, slot: int | None, token: int | None, parameter: dict[str, Any], *,
                 compact: bool, logarithmic: bool):
        super().__init__(classes="parameter-row")
        self._compact = compact
        self._logarithmic = logarithmic
        self.key = slot, parameter["name"]
        self.token = token
        self.parameter = parameter
        self._value = parameter["value"]
        self._requested = parameter.get("requested")
        self._label = Label(markup=False)
        self._entry = self._slider = self._choices = self._switch = self._set = None
        self._switch_label: Label | None = None
        kind, choices = parameter["kind"], parameter["choices"]
        if kind == "bool":
            self._switch = Switch(bool(self._value), animate=False, classes="parameter-switch")
            self._switch_label = Label(_display(self._switch.value), classes="parameter-switch-label", markup=False)
        elif choices:
            self._choices = _ChoiceStrip(choices, self._submit)
        else:
            self._entry = _ExactValueInput(placeholder="Exact value", classes="parameter-entry")
            if not compact:
                self._set = Button("Set", classes="panel-action parameter-set", tooltip="Write the exact value")
            if parameter["bounds"]:
                self._slider = _Slider(self._adjust, self._seek,
                                       commit_on_release=parameter.get("commit_on_release", False))
        self.revert()
        self._update_label()

    @property
    def control_value(self) -> object:
        return self._value if self._requested is None else self._requested

    def revert(self) -> None:
        self._set_widgets(self.control_value)

    @property
    def first_control(self):
        if self._choices is not None:
            return self._choices.first_control
        return next(widget for widget in (self._slider, self._entry, self._switch)
                    if widget is not None)

    def compose(self) -> ComposeResult:
        yield self._label
        if self._compact and self._slider is not None:
            yield Horizontal(self._slider, self._entry, classes="parameter-controls")
        else:
            if self._slider is not None:
                yield self._slider
            controls = (self._switch, self._switch_label, self._choices, self._entry, self._set)
            yield Horizontal(*(widget for widget in controls if widget is not None), classes="parameter-controls")

    def _update_label(self) -> None:
        name, label = self.parameter["name"], self.parameter["label"]
        if self._compact:
            value = f" · {_display(self._value)}" if self._slider is not None else ""
            self._label.update(label + value)
            return
        caption = label if label == name else f"{label} · {name}"
        current = _display(self._value, self.parameter["units"])
        if self._slider is not None:
            low, high = self.parameter["bounds"]
            current += f"  [{low:g}…{high:g}]"
        if self._requested is not None:
            current += f"  ·  Pending: {_display(self._requested, self.parameter['units'])}"
        self._label.update(f"{terminal_literal(caption)}  ·  Current: {current}")

    def _set_widgets(self, value: Any) -> None:
        if self._switch is not None:
            with self._switch.prevent(Switch.Changed):
                self._switch.value = bool(value)
            assert self._switch_label is not None
            self._switch_label.update(_display(self._switch.value))
        elif self._choices is not None:
            choices = self.parameter["choices"]
            self._choices.select(choices.index(value) if value in choices else None)
        else:
            assert self._entry is not None
            self._entry.show_value(self._entry_text(value))
            self._update_slider()

    @staticmethod
    def _entry_text(value: object) -> str:
        return "" if value is None else str(value)

    def _number(self) -> float | None:
        assert self._entry is not None
        try:
            value = float(self._entry.value)
        except ValueError:
            return None
        return value if isfinite(value) else None

    def _draft(self) -> object:
        if self._switch is not None:
            return self._switch.value
        if self._choices is not None:
            index = self._choices.index
            if index is None:
                raise ValueError("Select a listed value first.")
            return self.parameter["choices"][index]
        if self.parameter["kind"] in ("float", "int"):
            value = self._number()
            integer = self.parameter["kind"] == "int"
            if value is None or (integer and not value.is_integer()):
                raise ValueError("Enter a whole number." if integer else "Enter a finite number.")
            return int(value) if integer else value
        assert self._entry is not None
        return self._entry.value

    def matches_draft(self, value: object) -> bool:
        try:
            return self._draft() == value
        except ValueError:
            return value is None and (self._entry is None or not self._entry.value)

    def sync_value(self, value: object, *, requested: object, reset: bool, preserve: bool) -> None:
        changed = value != self._value or requested != self._requested
        if not reset and not changed:
            return
        if self._entry is not None:
            replace_draft = not preserve and (reset or self._can_follow_live())
        else:
            replace_draft = not preserve and (reset or self.matches_draft(self.control_value))
        self._value = value
        self._requested = requested
        if replace_draft:
            if self._entry is not None and self._slider is not None and self.app.mouse_captured is self._slider:
                # The write was acknowledged, but don't move the thumb under the pointer.
                self._entry.mark_synced()
            else:
                self.revert()
        if changed:
            self._update_label()

    def _can_follow_live(self) -> bool:
        return self._entry is not None and not self._entry.has_draft and not self.has_focus_within

    def on_descendant_blur(self, event: events.DescendantBlur) -> None:
        if self._entry is not None:
            self.call_later(self._follow_live)

    def _follow_live(self) -> None:
        if self._can_follow_live():
            self.revert()

    def _update_slider(self) -> None:
        if self._slider is None:
            return
        low, high = self.parameter["bounds"]
        value = self._number()
        if self._logarithmic:
            position = db_position(amplitude_db(value)) if value is not None else 0
        else:
            position = 0 if value is None else min(1, max(0, (value - low) / (high - low)))
        self._slider.set_position(position)

    def _adjust(self, direction: int) -> None:
        assert self._slider is not None
        low, high = self.parameter["bounds"]
        value = self._number()
        if self._logarithmic:
            position = db_position(amplitude_db(value)) if value is not None else 0
            self._seek(position + direction / self._slider.span)
            return
        step = 1 if self.parameter["kind"] == "int" else (high - low) / self._slider.span
        self._submit_number((low if value is None else value) + step * direction)

    def _seek(self, position: float) -> None:
        if self._logarithmic:
            self._submit_number(fader_gain(position))
            return
        low, high = self.parameter["bounds"]
        self._submit_number(low + position * (high - low))

    def _submit_number(self, value: float) -> None:
        assert self._entry is not None
        low, high = self.parameter["bounds"]
        if self.parameter["kind"] == "int":
            value = round(value)
        self._entry.value = f"{max(low, min(high, value)):.12g}"
        self._submit()

    def on_input_changed(self, event: Input.Changed) -> None:
        self._update_slider()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submit()

    def on_switch_changed(self, event: Switch.Changed) -> None:
        assert self._switch_label is not None
        self._switch_label.update(_display(event.value))
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button is self._set:
            self._submit()

    def _submit(self) -> None:
        try:
            value = self._draft()
        except ValueError as exc:
            self.app.notify(str(exc), severity="warning")
        else:
            self.post_message(self.Apply(self, value))


def _same_layout(old, new) -> bool:
    """Keep the live widgets if only parameter values changed."""
    if len(old) != len(new):
        return False
    for before, after in zip(old, new):
        if any(before.get(key) != after.get(key) for key in ("fx", "label", "token")):
            return False
        left, right = before["parameters"], after["parameters"]
        if len(left) != len(right):
            return False
        if any(p[key] != q[key] for p, q in zip(left, right) for key in p if key not in ("value", "requested")):
            return False
    return True


_SIDEBAR_METER_WIDTH = 6
_SIDEBAR_SOURCE_NAMES = {"Cardinal": "vcv", "plugdata": "pd"}
_LEVEL_CONTROLS = {".gain", ".level"}
_QUICK_CONTROLS = {".gain", ".mute", ".solo"}


class _Strip(NamedTuple):
    name: str | None
    bars: int
    clipping: bool
    flags: str
    cue_closed: bool


class TrackWorkspace(PanelScreen):
    heading = "Track Workspace"
    refresh_interval = 0.25

    BINDINGS = [Binding("escape", "close", "Close", show=False),
                Binding("ctrl+r", "reload", "Reload", show=False)]
    DEFAULT_CSS = """
    TrackWorkspace .parameter-groups { height: auto; }
    TrackWorkspace .parameter-row, TrackWorkspace .parameter-controls { height: auto; }
    TrackWorkspace .parameter-row { margin-bottom: 1; }
    TrackWorkspace .parameter-slider { width: 1fr; height: 1; margin-right: 1; color: $success; }
    TrackWorkspace .parameter-slider:focus { background: $boost; }
    TrackWorkspace .parameter-entry { width: 13; padding: 0 1; }
    TrackWorkspace .parameter-entry, TrackWorkspace .parameter-entry:focus,
    TrackWorkspace .parameter-switch, TrackWorkspace .parameter-switch:focus {
        height: 1;
        border: none;
    }
    TrackWorkspace .parameter-switch { padding: 0 1; }
    TrackWorkspace .parameter-switch:focus { background: $boost; }
    TrackWorkspace .parameter-switch .switch--slider {
        color: $panel-inactive;
        background: $background;
    }
    TrackWorkspace .parameter-switch.-on .switch--slider {
        color: $success;
        background: $panel-inactive;
    }
    TrackWorkspace .parameter-switch-label { margin-left: 1; }
    TrackWorkspace .parameter-choices { width: 1fr; height: auto; scrollbar-size-horizontal: 1; }
    TrackWorkspace Button.panel-action.parameter-choice {
        min-width: 0;
        padding: 0 1;
        margin-right: 1;
        background: $panel-inactive;
        color: $text;
    }
    TrackWorkspace Button.panel-action.parameter-choice:hover {
        background: $panel-inactive;
        text-style: bold underline;
    }
    TrackWorkspace Button.panel-action.parameter-choice.-selected { background: $secondary; text-style: bold; }
    TrackWorkspace .parameter-set { min-width: 7; margin-left: 1; }
    TrackWorkspace .workspace-header { height: 1; }
    TrackWorkspace #workspace-title { height: 1; width: 1fr; }
    TrackWorkspace #parameter-tracks { text-wrap: nowrap; text-overflow: ellipsis; }
    TrackWorkspace #selected-channel { width: 1fr; height: auto; }
    TrackWorkspace #deck-playlist-toggle { width: 17; margin-left: 1; }
    TrackWorkspace #parameter-status, TrackWorkspace #recording-status { height: auto; }
    TrackWorkspace #recording-status { color: $warning; }
    TrackWorkspace #parameter-controls { width: 1fr; height: 1fr; }
    TrackWorkspace #live-parameters { height: auto; }
    TrackWorkspace.-setup-only #live-parameters { display: none; }
    TrackWorkspace.-with-params TrackSetup,
    TrackWorkspace.-with-params #track-editor,
    TrackWorkspace.-with-params #track-overview { height: auto; }
    TrackWorkspace.-with-params #track-browser { height: 13; }
    TrackWorkspace.-with-params #track-inserts { height: auto; max-height: 8; }
    TrackWorkspace #mix-strip { height: auto; margin-bottom: 1; display: none; }
    TrackWorkspace.-mix-strip #mix-strip { display: block; }
    TrackWorkspace #mix-strip > Horizontal { height: 2; }
    TrackWorkspace #mix-strip .parameter-row { width: 1fr; margin: 0 1 0 0; }
    TrackWorkspace #mix-strip .parameter-row.-switch { width: 8; }
    TrackWorkspace #mix-strip .parameter-entry { width: 8; }
    TrackWorkspace #mix-strip .parameter-switch { padding: 0; }
    TrackWorkspace #mix-strip .parameter-switch-label { display: none; }
    TrackWorkspace.-narrow .split-sidebar { width: 19; }
    TrackWorkspace.-deck-view #mix-strip,
    TrackWorkspace.-deck-view .parameter-groups,
    TrackWorkspace.-deck-view .parameter-navigation { display: none; }
    """

    def __init__(self, request: Callable[[dict[str, object]], None]):
        super().__init__()
        self._request = request
        self._state: dict[str, Any] | None = None
        self._busy: str | None = None
        self._applying: tuple[_ParameterRow | None, dict[str, object]] | None = None
        self._queued_edits: dict[_ParameterRow | None, dict[str, object]] = {}
        self._queued_setup: dict[str, object] | None = None
        self._reload_pending = False
        self._rows: dict[tuple[int | None, str], _ParameterRow] = {}
        self._rendered_track: tuple[int | str, int | None] | None = None
        self._layouts: dict[Widget, list] = {}
        self._options: dict[int | str, Any] = {}
        self._option_keys: tuple[int | str, ...] = ()
        self._channel: str | None = None
        self._title = Label(self.heading, id="workspace-title", classes="panel-heading", markup=False)
        self._release = Button("Clear Track", id="workspace-release", classes="panel-action")
        self._release.display = False
        self._playlist_button = Button("Show Playlist", id="deck-playlist-toggle", classes="panel-action")
        self._playlist_button.display = False
        self._tracks = OptionList(id="parameter-tracks", classes="split-sidebar")
        self._meter = PeakMeter("Audio Out", classes="mixer-output")
        self._meter.tooltip = "Post-fader peak (−60 to 0 dBFS); ! means clipping"
        self._quick = Horizontal()
        mix_strip = Vertical(self._meter, self._quick, id="mix-strip")
        self._mix_details = Vertical(id="mix-details", classes="parameter-groups")
        self._deck_controls = DeckControls(self._deck_view_changed)
        self._source = Vertical(id="track-parameters", classes="parameter-groups")
        self._inserts = Vertical(id="insert-parameters", classes="parameter-groups")
        self._setup = TrackSetup(self._request_setup, self._set_setup_reviewing)
        self._setup.display = False
        live = Vertical(self._deck_controls, self._source, mix_strip, self._mix_details,
                        self._inserts, id="live-parameters")
        self._scroll = VerticalScroll(live, self._setup, id="parameter-controls")
        self._scroll.can_focus = False
        self._detail_title = Label(id="selected-channel", classes="panel-heading", markup=False)
        self._detail_title.display = False
        self._controls = Vertical(self._detail_title, self._scroll, id="parameter-pane")
        self._recording_status = Static(id="recording-status", markup=False)
        self._recording_status.display = False
        self._status = Static(id="parameter-status", markup=False)

    def compose_page(self) -> ComposeResult:
        with Vertical(classes="split-page"):
            yield Horizontal(self._title, self._release, self._playlist_button, classes="workspace-header")
            yield Label("↑/↓ Select · Enter/Tab Controls · Ctrl+R Reload", classes="parameter-navigation")
            yield Horizontal(self._tracks, Vertical(self._controls, classes="split-detail"),
                             classes="split-browser")
            yield self._recording_status
            yield self._status

    def on_mount(self) -> None:
        self._tracks.focus()
        self._read(None)
        self.set_interval(self.refresh_interval, self._refresh)

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < 100, "-narrow")

    def _selected(self) -> int | str | None:
        row = self._tracks.highlighted
        return None if row is None else self._option_keys[row]

    def _update_header_actions(self) -> None:
        target = self._selected()
        self._release.display = (
            not self._tracks.disabled and isinstance(target, int) and self._state is not None
            and self._state["track"] == target and self._options[target].name is not None
        )
        self._playlist_button.display = self._release.display and self._deck_controls.can_open_playlist
        self._playlist_button.disabled = self._controls.disabled

    def _show_setup_for(self, target: int | str, *, loaded: bool) -> None:
        if self._tracks.disabled:
            return
        empty_track = isinstance(target, int) and not loaded
        show = target != "cue"
        if not show and self._setup.has_focus_within:
            self._tracks.focus()
        self.set_class(show and not empty_track, "-with-params")
        self.set_class(empty_track, "-setup-only")
        self._setup.display = show and not self.has_class("-deck-view")
        self._setup.select_target(target if show else None)

    def _option_prompt(self, target: int | str, option: _Strip) -> Text:
        name, bars, clipping, flags, _ = option
        number = f"{target:02}" if isinstance(target, int) else "  "
        if name is None:
            label = "Empty"
        else:
            source, separator, patch = name.partition(":")
            short = _SIDEBAR_SOURCE_NAMES.get(source)
            label = name if short is None else short + separator + patch
        return Text.assemble(
            f"{number} ", ("█" * bars, self.app.current_theme.error if clipping else self.app.current_theme.success),
            ("·" * (_SIDEBAR_METER_WIDTH - bars) + " ", "dim"), (flags + " ", "bold"),
            terminal_literal(label),
            no_wrap=True, overflow="ellipsis",
        )

    def _update_options(self, source: list[Any], wanted: int | str) -> None:
        options = {}
        for strip in source:
            target, peak = strip["target"], strip["peak"]
            if target == "cue":
                flags = "On" if strip["armed"] else "Off" if strip["ready"] else "--"
            else:
                flags = f"{'M' if strip.get('muted') else '·'}{'S' if strip.get('solo') else '·'}"
            bars = int(_SIDEBAR_METER_WIDTH * db_position(amplitude_db(peak)))
            options[target] = _Strip(strip["name"], bars, peak >= 1, flags,
                                     target == "cue" and not strip["ready"])
        keys = tuple(options)
        if keys != self._option_keys:
            self._option_keys = keys
            self._tracks.clear_options().add_options(self._option_prompt(key, options[key]) for key in keys)
            self._tracks.highlighted = keys.index(wanted)
        else:
            for index, (key, option) in enumerate(options.items()):
                if option != self._options[key]:
                    self._tracks.replace_option_prompt_at_index(index, self._option_prompt(key, option))
        self._options = options

    def _read(self, target: int | str | None) -> None:
        self._busy = "read"
        self._controls.disabled = True
        self._update_header_actions()
        self._status.update(f"Reading {self.heading.lower()}…")
        self._request({} if target is None else {"track": target})

    def _refresh(self) -> None:
        if self._busy is None and self._state is not None and (track := self._selected()) is not None:
            self._busy = "refresh"
            self._request({"track": track})

    def action_reload(self) -> None:
        target = self._selected()
        if self._tracks.has_focus:
            if self._busy is None:
                self._read(target)
            elif self._busy != "read":
                self._reload_pending = True
        if self._setup.display and target is not None and (self._tracks.has_focus or self._setup.has_focus_within):
            self._setup.select_target(target, reload=True)

    def action_close(self) -> None:
        if not (self._close_playlist() or self._setup.close_view()):
            self.return_to_prompt()

    def prepare_departure(self) -> bool:
        return self._setup.cancel_review()

    def _set_setup_reviewing(self, reviewing: bool) -> None:
        self._tracks.disabled = reviewing
        if reviewing:
            self.remove_class("-with-params")
            self.add_class("-setup-only")
            self._setup.display = True
            self._scroll.scroll_home(animate=False)
        self._update_header_actions()

    def _deck_view_changed(self, playlist: bool) -> None:
        self.set_class(playlist, "-deck-view")
        self._setup.display = not playlist and self._selected() != "cue"
        self._update_header_actions()
        if playlist:
            self._scroll.scroll_home(animate=False)
        else:
            self._tracks.focus()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list is not self._tracks or self._state is None:
            return
        target = self._selected()
        if target is None:
            return
        self._update_header_actions()
        if target != self._state["track"]:
            self._setup.display = False
            if self._busy is None:
                self._read(target)
            else:
                self._controls.disabled = True
                self._update_header_actions()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list is not self._tracks:
            return
        if not self._controls.disabled:
            self._focus_controls()

    @on(Button.Pressed, "#deck-playlist-toggle")
    def _open_playlist(self) -> None:
        if self._playlist_button.display and not self._playlist_button.disabled:
            self._deck_controls.open_view()

    @on(Button.Pressed, "#deck-back")
    def _close_playlist(self) -> bool:
        if not self._deck_controls.close_view():
            return False
        if self._playlist_button.display:
            self._playlist_button.focus()
        return True

    @on(Button.Pressed, "#workspace-release")
    def _release_track(self) -> None:
        target = self._selected()
        if self._release.display and isinstance(target, int) and self._busy != "setup":
            self._deck_controls.close_view()
            self._setup.review_release(target)

    @staticmethod
    def _focus_first_row(container: Widget) -> bool:
        if not container.display:
            return False
        row = next(iter(container.query(_ParameterRow)), None)
        if row is None:
            return False
        row.first_control.focus()
        return True

    def _focus_controls(self) -> None:
        if self._playlist_button.display:
            self._playlist_button.focus()
            return
        if not self.has_class("-setup-only") and (
            self._deck_controls.focus_first() or self._focus_first_row(self._source)
            or self._focus_first_row(self._inserts) or self._focus_first_row(self._mix_details)
            or self._focus_first_row(self._quick)
        ):
            return
        if self._setup.display:
            self._setup.focus_actions()

    @on(DeckControls.Apply)
    @on(LoopRecorderControls.Apply)
    def _apply_track_control(self, event: DeckControls.Apply | LoopRecorderControls.Apply) -> None:
        if (isinstance(event, LoopRecorderControls.Apply) and self._applying is not None
                and self._applying[1].get("action") == event.payload["action"]):
            return
        if (not self._controls.disabled and self._selected() == event.payload["track"]
                and None not in self._queued_edits):
            self._enqueue_edit(None, event.payload)

    def _request_setup(self, data: dict[str, object]) -> None:
        if self._busy is None:
            self._send_setup(data)
        else:
            self._queued_setup = data

    def _send_setup(self, data: dict[str, object]) -> None:
        self._busy = "setup"
        self._request_panel(TRACK_SETUP_REQUEST, data)

    async def receive_reply(self, reply: PanelReply) -> None:
        action = self._busy
        if action == "setup":
            self._busy = None
            reviewing = self._tracks.disabled
            applied = self._setup.receive_reply(reply, focus=not self.departing and self._setup.display and (
                self._setup.has_focus_within or self._tracks.has_focus
            ))
            if applied:
                self._reload_pending = True
            if reviewing and not self._tracks.disabled and (target := self._selected()) is not None:
                loaded = (reply.data["source"] is not None if applied and reply.data is not None
                          else self._options[target].name is not None)
                self._show_setup_for(target, loaded=loaded)
            if self._busy is not None:
                return
        else:
            if action != "refresh" or not self._queued_edits:
                await self._show_reply(reply, action)
            self._applying = None
            self._busy = None
        if self._queued_edits:
            row = next(iter(self._queued_edits))
            self._send_edit(row, self._queued_edits.pop(row))
        elif self._queued_setup is not None:
            data, self._queued_setup = self._queued_setup, None
            self._send_setup(data)
        elif not self.departing:
            if self._reload_pending or (
                self._state is not None and self._selected() != self._state["track"]
                and (action != "read" or reply.data is not None)
            ):
                self._reload_pending = False
                self._read(self._selected())

    def _show_applied_value(self, row: _ParameterRow) -> bool:
        return (self._applying is not None and row is self._applying[0] and row not in self._queued_edits
                and row.matches_draft(self._applying[1]["value"]))

    async def _show_reply(self, reply: PanelReply, action: str | None) -> None:
        state = reply.data
        if state is None:
            if self._applying is not None and self._applying[0] is not None:
                row, _ = self._applying
                if self._show_applied_value(row):
                    row.revert()
            self._status.update(Text(reply.error, style=self.app.current_theme.error))
            return
        previous = self._state
        target = state["track"]
        wanted = self._selected() or target
        if (action == "refresh" and previous == state and wanted == target
                and not self._controls.disabled):
            return
        options = state["strips"]
        if previous is None or options != previous["strips"]:
            self._update_options(options, wanted)
        self._state = state
        if wanted != target:
            self._controls.disabled = True
            return
        option = self._options[target]
        self._show_setup_for(target, loaded=option.name is not None)
        name = terminal_literal(option.name if option.name is not None else "Empty track")
        channel = f"Track {target:02} · {name}" if isinstance(target, int) else name
        if channel != self._channel:
            self._channel = channel
            self._detail_title.update(channel)
            self._detail_title.display = True
        self._deck_controls.show_deck(state["deck"], state["loop"])
        status = state["recording"]
        self._recording_status.display = status is not None
        self._recording_status.update(terminal_literal(status or ""))

        identity = target, state["generation"]
        if self._rendered_track != identity:
            self._layouts.clear()
            self._rendered_track = identity
        mix = state["mix"]
        numbered = isinstance(target, int)
        has_track_mix = numbered and bool(mix)
        self.set_class(has_track_mix, "-mix-strip")
        quick = [p for p in mix if p["name"] in _QUICK_CONTROLS] if has_track_mix else []
        details = [p for p in mix if p["name"] not in _QUICK_CONTROLS] if has_track_mix else mix
        await self._render_section(self._quick, [{"parameters": quick}], compact=True)
        if has_track_mix:
            peak = next(strip["peak"] for strip in options if strip["target"] == target)
            self._meter.show_level(amplitude_db(peak), warning="!" if option.clipping else "")
        await self._render_section(
            self._mix_details, [{"parameters": details}],
            empty="Open a cue output in Audio Setup (F4) before adjusting Cue." if option.cue_closed else None)
        source, inserts = [], []
        for group in state["groups"]:
            (source if group["fx"] == 0 else inserts).append(group)
        empty = "No editable source parameters." if numbered and option.name is not None else None
        await self._render_section(self._source, source, empty=empty)
        await self._render_section(self._inserts, inserts)
        if action == "read" and (previous is None or previous["track"] != target or self._tracks.has_focus):
            self._scroll.scroll_home(animate=False)
        if self._selected() != target:
            self._controls.disabled = True
            return
        self._controls.disabled = False
        self._update_header_actions()
        if action != "refresh":
            style = self.app.current_theme.success if action == "apply" else None
            self._status.update(Text(state.get("message", ""), style=style))

    async def _render_section(self, container: Widget, groups: list, *,
                              compact: bool = False, empty: str | None = None) -> None:
        previous = self._layouts.get(container)
        if previous is not None and _same_layout(previous, groups):
            for group in groups:
                for parameter in group["parameters"]:
                    row = self._rows[group.get("fx"), parameter["name"]]
                    row.sync_value(parameter["value"], requested=parameter.get("requested"),
                                   reset=self._show_applied_value(row),
                                   preserve=row in self._queued_edits)
            return
        self._layouts[container] = groups
        for row in container.query(_ParameterRow):
            # Master gain and track gain share a key. A newly mounted row in
            # another section may already own it when removing the old one.
            if self._rows.get(row.key) is row:
                del self._rows[row.key]
        await container.remove_children()
        mixer = container is self._quick or container is self._mix_details
        widgets = []
        for group in groups:
            if not group["parameters"]:
                continue
            if group.get("label"):
                widgets.append(Label(terminal_literal(group["label"]), classes="panel-heading", markup=False))
            for parameter in group["parameters"]:
                row = _ParameterRow(group.get("fx"), group.get("token"), parameter, compact=compact,
                                    logarithmic=mixer and parameter["name"] in _LEVEL_CONTROLS)
                if compact and parameter["kind"] == "bool":
                    row.add_class("-switch")
                self._rows[row.key] = row
                widgets.append(row)
        if not widgets and empty is not None:
            widgets.append(Static(empty))
        if widgets:
            await container.mount(*widgets)

    @on(_ParameterRow.Apply)
    def _apply_parameter(self, event: _ParameterRow.Apply) -> None:
        state = self._state
        if (state is None or state["track"] != self._selected() or self._controls.disabled
                or self._rows.get(event.row.key) is not event.row or self._busy == "read"):
            return
        pending = self._queued_edits.get(event.row)
        if pending is None and self._applying is not None and self._applying[0] is event.row:
            pending = self._applying[1]
        if event.value == (event.row.control_value if pending is None else pending["value"]):
            return
        slot, name = event.row.key
        request = {"track": state["track"], "generation": state["generation"],
                   "name": name, "value": event.value}
        if slot is not None:
            request.update(fx=slot, token=event.row.token)
        self._enqueue_edit(event.row, request)

    def _enqueue_edit(self, row: _ParameterRow | None, request: dict[str, object]) -> None:
        if self._busy is not None:
            self._queued_edits[row] = request
            if self._busy == "refresh":
                self._status.update("Applying track control…" if row is None else "Applying parameter…")
        else:
            self._send_edit(row, request)

    def _send_edit(self, row: _ParameterRow | None, request: dict[str, object]) -> None:
        self._busy = "apply"
        self._applying = row, request
        self._status.update("Applying track control…" if row is None else "Applying parameter…")
        self._request(request)
