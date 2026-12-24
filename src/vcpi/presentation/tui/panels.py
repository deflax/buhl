"""Switch Textual pages while the CLI lends them its terminal and command stream."""

from __future__ import annotations

import asyncio
import json
import signal
from collections.abc import Callable
from typing import cast

from prompt_toolkit.buffer import Buffer
from prompt_toolkit.key_binding.key_processor import KeyPress
from prompt_toolkit.keys import Keys
from rich.cells import cell_len
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import HorizontalScroll, Vertical
from textual.message import Message
from textual.screen import Screen
from textual.theme import Theme
from textual.timer import Timer
from textual.widgets import Input, Static

from vcpi.presentation.command_completion import completion_row
from vcpi.presentation.logo import PIMPERNEL_ORANGE
from vcpi.presentation.terminal_text import terminal_literal
from vcpi.presentation.tui import (
    BANGFACE_YELLOW, DVAISKA_GREEN, PANEL_SHORTCUTS, STATUS_ERROR, STATUS_WARNING, VIOLACEA_VIOLET,
)


PanelFactory = Callable[[Callable[[dict[str, object]], None]], "PanelScreen"]
PanelPages = dict[str, tuple[str, PanelFactory]]

_PANEL_KEYS = {key for key, _, _, _ in PANEL_SHORTCUTS} | {"ctrl+d"}
_NUMBER_KEYS = {number: key for key, number, _, _ in PANEL_SHORTCUTS}
_PROMPT_KEYS = {"enter": "c-m", "backspace": "c-h", "tab": "c-i"}
_EDIT_KEYS = {
    "backspace", "delete", "left", "right", "home", "end", "up", "down", "tab", "shift+tab",
    "ctrl+a", "ctrl+b", "ctrl+e", "ctrl+f", "ctrl+h", "ctrl+k", "ctrl+n", "ctrl+p",
    "ctrl+u", "ctrl+w", "ctrl+y",
}
_PROMPT_HANDOFF_DELAY = 0.03

_SLATE = "#506176"
_SLATE_HOVER = "#5D7189"
_VCPI_THEME = Theme(
    name="vcpi",
    primary=PIMPERNEL_ORANGE,
    secondary=VIOLACEA_VIOLET,
    success=DVAISKA_GREEN,
    accent=BANGFACE_YELLOW,
    warning=STATUS_WARNING,
    error=STATUS_ERROR,
    # Keep palette colors exact and share the neutral states between lists and buttons.
    variables={
        "primary": PIMPERNEL_ORANGE,
        "secondary": VIOLACEA_VIOLET,
        "accent": BANGFACE_YELLOW,
        "warning": STATUS_WARNING,
        "success": DVAISKA_GREEN,
        "error": STATUS_ERROR,
        "transport-stopped": "#FD971F",
        "block-cursor-blurred-background": _SLATE,
        "block-hover-background": _SLATE_HOVER,
        "panel-inactive": _SLATE,
        "panel-hover": _SLATE_HOVER,
    },
)


class PanelReply(Message):
    def __init__(self, lines: list[str]):
        super().__init__()
        text = "\n".join(lines).strip()
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("expected a panel response object")
        except ValueError:
            self.data = None
            self.error = terminal_literal(text) or "No response from the daemon."
        else:
            self.data = data
            self.error = ""


class _CommandPrompt(Static, can_focus=True):
    """Render the actual Prompt Toolkit buffer inside the panel."""

    DEFAULT_CSS = """
    _CommandPrompt { width: 1fr; height: 1; padding: 0 1; background: $surface; }
    _CommandPrompt:focus { background: $boost; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.completions = Static(classes="command-completions", markup=False)
        self.completions.display = False

    @property
    def _panel_app(self) -> _PanelApp:
        return cast(_PanelApp, self.app)

    def on_mount(self) -> None:
        for event in self._panel_app.prompt_events:
            event += self._refresh_buffer

    def on_unmount(self) -> None:
        for event in self._panel_app.prompt_events:
            event -= self._refresh_buffer

    def _refresh_buffer(self, _buffer: Buffer) -> None:
        self.refresh()
        # Prompt Toolkit briefly clears the state while replacing a candidate.
        self.call_next(self.refresh_completions)

    def on_focus(self) -> None:
        self.refresh_completions()

    def on_blur(self) -> None:
        self.refresh_completions()

    def on_resize(self) -> None:
        self.refresh_completions()

    def refresh_completions(self) -> None:
        state = self._panel_app.buffer.complete_state if self.has_focus else None
        fragments = completion_row(state, self.content_size.width)
        if fragments:
            text = Text(no_wrap=True, overflow="crop")
            for style, part in fragments:
                text.append(part, style=style or None)
            self.completions.update(text)
        self.completions.display = bool(fragments)


    def render(self) -> Text:
        app = self._panel_app
        buffer = app.buffer
        text = app.prompt.copy()
        before = terminal_literal(buffer.document.text_before_cursor)
        after = terminal_literal(buffer.document.text_after_cursor)
        if self.has_focus:
            # Keep the caret on screen when the command is wider than the panel.
            width = max(0, self.content_size.width - text.cell_len - 1)
            if cell_len(before) > width:
                start = len(before)
                while start and (width := width - cell_len(before[start - 1])) >= 0:
                    start -= 1
                before = before[start:]
            text.append(before)
            text.append(after[:1] or " ", style="reverse")
            text.append(after[1:])
        else:
            text.append(before)
            text.append(after)
        text.no_wrap = True
        text.overflow = "crop"
        return text


class _ShortcutTab(Static):
    DEFAULT_CSS = """
    _ShortcutTab { width: auto; height: 1; padding-right: 1; }
    _ShortcutTab.-active { color: $primary; text-style: bold underline; }
    _ShortcutTab:hover { text-style: underline; }
    """

    def __init__(self, key: str, number: str, label: str, color: str, *, active: bool):
        super().__init__(Text.assemble((number, color), f" {label}"),
                         classes="-active" if active else None)
        self._key = key
        self.tooltip = key.upper()

    def on_click(self, event: events.Click) -> None:
        if event.button == 1:
            event.stop()
            self.app.simulate_key(self._key)


class _ShortcutBar(Vertical, can_focus=False, can_focus_children=False):
    DEFAULT_CSS = """
    _ShortcutBar { height: auto; }
    _ShortcutBar HorizontalScroll { height: 1; align-horizontal: right; scrollbar-size: 0 0; }
    """

    def __init__(self, active: tuple[str, ...]):
        tabs = [_ShortcutTab(key, number, label, color, active=key in active)
                for key, number, label, color in PANEL_SHORTCUTS]
        split = (len(tabs) + 1) // 2
        self._tail = tabs[split:]
        self._second_row = HorizontalScroll(*(_ShortcutTab(key, number, label, color, active=key in active)
                                              for key, number, label, color in PANEL_SHORTCUTS[split:]))
        self._second_row.display = False
        super().__init__(HorizontalScroll(*tabs), self._second_row)

    def on_resize(self, event: events.Resize) -> None:
        wraps = event.size.width < sum(cell_len(label) + 3 for _, _, label, _ in PANEL_SHORTCUTS)
        if self._second_row.display != wraps:
            for tab in self._tail:
                tab.display = not wraps
            self._second_row.display = wraps


class PanelScreen(Screen[None]):
    DEFAULT_CSS = """
    PanelScreen { layout: vertical; }
    PanelScreen .panel-page { height: 1fr; }
    PanelScreen .command-completions { height: 1; padding: 0 1; background: $surface; }
    PanelScreen .split-page { height: 1fr; padding: 1 2; }
    PanelScreen .split-browser { height: 1fr; }
    PanelScreen .split-sidebar { width: 32; height: 1fr; }
    PanelScreen .split-detail { width: 1fr; height: 1fr; padding: 0 1; }
    PanelScreen .panel-heading { color: $primary; text-style: bold; }
    PanelScreen Button.panel-action {
        height: 1;
        background: $secondary;
        color: $text;
        border-top: none !important;
        border-bottom: none !important;
    }
    PanelScreen Button.panel-action:focus { text-style: bold reverse; }
    PanelScreen Button.panel-action:hover { background: $secondary-darken-1; }
    PanelScreen Button.panel-action.-warning { background: $warning; color: $background; }
    PanelScreen Button.panel-action.-warning:hover { background: $warning-darken-1; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.command_prompt = _CommandPrompt()

    @property
    def _panel_app(self) -> _PanelApp:
        return cast(_PanelApp, self.app)

    def compose(self) -> ComposeResult:
        with Vertical(classes="panel-page"):
            yield from self.compose_page()
        yield self.command_prompt.completions
        yield _ShortcutBar(self._panel_app.active_shortcuts)
        yield self.command_prompt

    def compose_page(self) -> ComposeResult:
        raise NotImplementedError

    def focus_shortcut(self, key: str) -> None:
        """Focus a section when multiple shortcuts open this screen."""

    def _request_panel(self, protocol: str, data: dict[str, object]) -> None:
        """Send a secondary protocol request through this screen's reply stream."""
        self._panel_app._send(self, protocol, data)

    def return_to_prompt(self) -> None:
        self._panel_app.action_return_to_prompt()

    @property
    def departing(self) -> bool:
        app = self._panel_app
        return app._returning or app._next_page != app.active_page

    def prepare_departure(self) -> bool:
        """Return true if a final request must finish before leaving this panel."""
        return False

    async def on_panel_reply(self, reply: PanelReply) -> None:
        app = self._panel_app
        pending = app.pending
        await self.receive_reply(reply)
        app.finish_reply(pending)

    async def receive_reply(self, reply: PanelReply) -> None:
        raise NotImplementedError


class _PanelApp(App[list[KeyPress]], inherit_bindings=False):
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding(key, f"open_page({key!r})", label, show=False, priority=True)
        for key, _, label, _ in PANEL_SHORTCUTS
    ] + [Binding("ctrl+d", "return_to_prompt", show=False, priority=True)]

    def __init__(self, pages: PanelPages, initial: str, prompt: Text,
                 request: Callable[[str, dict[str, object]], list[str]], buffer: Buffer,
                 edit_prompt: Callable[[KeyPress], None]):
        super().__init__()
        self.register_theme(_VCPI_THEME)
        self.theme = _VCPI_THEME.name
        self.prompt = prompt
        self.buffer = buffer
        self.prompt_events = (buffer.on_text_changed, buffer.on_cursor_position_changed,
                              buffer.on_completions_changed)
        self._edit_prompt = edit_prompt
        self._pages = pages
        self._page = initial
        self._next_page = initial
        self._request = request
        self._returning = False
        self._keys: list[KeyPress] = []
        self._prompt_drain: Timer | None = None
        self.pending: asyncio.Task[None] | None = None
        self.connection_error: OSError | None = None

    @property
    def active_page(self) -> str:
        return self._page

    @property
    def active_shortcuts(self) -> tuple[str, ...]:
        page = self._pages[self._page]
        return tuple(key for key, candidate in self._pages.items() if candidate == page)

    def on_mount(self) -> None:
        # Switch only between pushed screens: Textual's default screen has no result callback.
        self.push_screen(self._make_page(self._page))

    def _make_page(self, key: str) -> PanelScreen:
        protocol, factory = self._pages[key]
        page = factory(lambda data: self._send(page, protocol, data))
        page.call_after_refresh(page.focus_shortcut, key)
        return page

    def action_open_page(self, key: str) -> None:
        if key == "f1":
            self.action_return_to_prompt()
        elif not self._returning and key in self._pages:
            if self._pages[key] == self._pages[self._page]:
                self._next_page = self._page
                if isinstance(screen := self.screen, PanelScreen):
                    screen.focus_shortcut(key)
            else:
                self._next_page = key
                self._advance()

    def action_return_to_prompt(self) -> None:
        self._returning = True
        # Textual posts keys individually from its terminal thread and flushes
        # stdin when it exits. Give the rest of the same input burst time to arrive.
        if self._prompt_drain is None:
            self._prompt_drain = self.set_timer(_PROMPT_HANDOFF_DELAY, self._finish_prompt_input)
        else:
            self._prompt_drain.reset()

    def _finish_prompt_input(self) -> None:
        self._prompt_drain = None
        self._advance()

    def _advance(self) -> None:
        if self.pending is not None or not isinstance(screen := self.screen, PanelScreen) or not screen.departing:
            return
        if self._returning and self._prompt_drain is not None:
            return
        if screen.prepare_departure():
            return
        if self._returning:
            self.exit(self._keys)
        else:
            self._page = self._next_page
            page = self._make_page(self._page)
            keep_prompt_focus = isinstance(self.focused, _CommandPrompt) and len(self.active_shortcuts) == 1
            self.switch_screen(page)
            if keep_prompt_focus:
                page.call_after_refresh(page.command_prompt.focus)

    async def on_event(self, event: events.Event) -> None:
        if not isinstance(event, (events.Key, events.Paste)) or event.is_forwarded:
            await super().on_event(event)
            return
        focused = self.focused
        if (isinstance(event, events.Key) and not self._returning and not isinstance(focused, Input)
                and not self.buffer.text and self.buffer.complete_state is None
                and (page := _NUMBER_KEYS.get(event.key)) is not None):
            self.action_open_page(page)
            return

        # Leave text fields and switch activation alone; other typing is a command.
        typing_command = not isinstance(focused, Input) and (
            isinstance(event, events.Paste) or event.is_printable and event.key != "space"
        )
        if isinstance(event, events.Paste):
            key = KeyPress(Keys.BracketedPaste, event.text)
        elif event.key not in _PANEL_KEYS:
            key = _prompt_key(event)
        else:
            key = None

        if self._returning and key is not None:
            self._keys.append(key)
            self.action_return_to_prompt()
            return

        if isinstance(focused, _CommandPrompt) or typing_command:
            prompt = cast(PanelScreen, self.screen).command_prompt
            if isinstance(event, events.Key):
                if event.key == "escape":
                    if self.buffer.complete_state is not None:
                        self.buffer.cancel_completion()
                        prompt.refresh_completions()
                    else:
                        self.action_return_to_prompt()
                    return
                if event.key == "enter":
                    self._keys.append(KeyPress(Keys.ControlM))
                    self.action_return_to_prompt()
                    return
                if event.key == "ctrl+c":
                    self._edit_prompt(KeyPress(Keys.ControlC))
                    prompt.refresh()
                    prompt.refresh_completions()
                    return
                if event.key == "shift+tab" and self.buffer.complete_state is None:
                    key = None
                if not event.is_printable and event.key not in _EDIT_KEYS:
                    key = None
            if key is not None:
                prompt.focus()
                self._edit_prompt(key)
                return
        await super().on_event(event)

    def _send(self, page: PanelScreen, protocol: str, data: dict[str, object]) -> None:
        if page is self.screen:
            self.pending = asyncio.create_task(self._exchange(page, protocol, data))

    async def _exchange(self, page: PanelScreen, protocol: str, data: dict[str, object]) -> None:
        try:
            lines = await asyncio.to_thread(self._request, protocol, data)
        except OSError as exc:
            self.connection_error = exc
            self.exit()
        else:
            if self.is_running:
                page.post_message(PanelReply(lines))

    def finish_reply(self, pending: asyncio.Task[None] | None) -> None:
        # The page can submit another queued edit while handling this reply.
        if self.pending is pending:
            self.pending = None
            if self._returning or self._next_page != self._page:
                self.call_later(self._advance)


def _prompt_key(event: events.Key) -> KeyPress | None:
    if event.is_printable and event.character is not None:
        return KeyPress(event.character)
    key = _PROMPT_KEYS.get(event.key, event.key).replace("ctrl+", "c-").replace("shift+", "s-")
    try:
        return KeyPress(Keys(key))
    except ValueError:
        return None


async def run_panels(pages: PanelPages, initial: str, prompt: Text,
                     request: Callable[[str, dict[str, object]], list[str]], buffer: Buffer,
                     edit_prompt: Callable[[KeyPress], None]) -> list[KeyPress]:
    app = _PanelApp(pages, initial, prompt, request, buffer, edit_prompt)
    loop = asyncio.get_running_loop()
    task_factory = loop.get_task_factory()
    handlers = {sig: signal.getsignal(sig) for sig in (
        signal.SIGWINCH, signal.SIGTSTP, signal.SIGCONT, signal.SIGTTIN, signal.SIGTTOU,
    )}
    try:
        keys = await app.run_async()
    finally:
        # Textual installs its own terminal handlers and task factory.
        loop.set_task_factory(task_factory)
        for sig, handler in handlers.items():
            if handler is not None:
                signal.signal(sig, handler)
        # The panel borrows the REPL stream. Finish reading before the shell resumes.
        if app.pending is not None:
            await app.pending
    if app.connection_error is not None:
        raise app.connection_error
    return keys or []
