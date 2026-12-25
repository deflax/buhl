"""Browse track sources and inserts, then review a daemon-prepared edit."""

from collections.abc import Callable
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Checkbox, Input, Label, OptionList, Static
from textual.widgets.option_list import Option

from vcpi.presentation.terminal_text import terminal_literal
from vcpi.presentation.tui.panels import PanelReply


_ACTIONS = {
    "pd": "Load Pd patch",
    "vcv": "Load VCV patch",
    "deck": "Load deck",
    "loop": "Create loop",
    "fx": "Add VST3 effect",
    "clear": "Clear source",
}


def _line(text: str) -> Text:
    return Text(terminal_literal(text), no_wrap=True, overflow="ellipsis")


class TrackSetup(Vertical):
    DEFAULT_CSS = """
    TrackSetup { height: 1fr; }
    TrackSetup #track-review, TrackSetup #track-editor { height: 1fr; }
    TrackSetup #track-source { height: auto; max-height: 3; }
    TrackSetup #track-actions { height: auto; max-height: 8; }
    TrackSetup #track-inserts, TrackSetup #track-assets { height: 1fr; }
    TrackSetup .track-buttons { height: 1; }
    TrackSetup .track-buttons Button { width: 1fr; min-width: 0; padding: 0; margin-right: 1; }
    TrackSetup #track-status { height: auto; max-height: 2; }
    """

    def __init__(self, request: Callable[[dict[str, object]], None],
                 set_reviewing: Callable[[bool], None]):
        super().__init__()
        self._request = request
        self._set_reviewing = set_reviewing
        self._busy: str | None = None
        self._target: int | str | None = None
        self._request_target: int | str | None = None
        self._view: dict[str, Any] | None = None
        self._focus_pending = False
        self._kind = ""
        self._items: list[dict[str, Any]] = []
        self._chosen = ""
        self._token: str | None = None
        self._cancel_requested = False

        self._heading = Label("Source & Inserts", id="track-setup-heading", classes="panel-heading")
        self._source = Static(markup=False)
        self._source_area = VerticalScroll(self._source, id="track-source")
        self._actions = OptionList(id="track-actions")
        self._inserts = OptionList(id="track-inserts")
        self._chain = Static(classes="panel-heading", markup=False)
        self._overview = Vertical(self._source_area, self._actions, self._chain, self._inserts, id="track-overview")

        self._asset_title = Label(classes="panel-heading")
        self._assets = OptionList(id="track-assets")
        self._entry = Input(id="track-value")
        self._sync = Checkbox("Sync filter", value=True, id="track-sync")
        self._load = Button("Load", id="track-load", classes="panel-action")
        self._browse = Button("Browse", classes="panel-action")
        self._back = Button("Back", classes="panel-action")
        self._browser = Vertical(self._asset_title, self._assets, self._entry, self._sync,
                                 Horizontal(self._load, self._browse, self._back, classes="track-buttons"),
                                 id="track-browser")
        self._editor = Vertical(self._overview, self._browser, id="track-editor")

        self._confirmation = Static(markup=False)
        self._review_text = VerticalScroll(self._confirmation)
        self._cancel = Button("Cancel", id="track-cancel", classes="panel-action")
        self._confirm = Button("Confirm", id="track-confirm", classes="panel-action", variant="warning")
        self._review = Vertical(Label("Review change", classes="panel-heading"), self._review_text,
                                Horizontal(self._cancel, self._confirm, classes="track-buttons"), id="track-review")
        self._status = Static(id="track-status", markup=False)

    def compose(self) -> ComposeResult:
        yield self._heading
        yield self._editor
        yield self._review
        yield self._status

    def on_mount(self) -> None:
        self._review.display = self._overview.display = self._browser.display = False

    def _send(self, action: str, payload: dict[str, object], status: str) -> None:
        self._busy = action
        self._request_target = self._target
        self._status.update(status)
        self._request(payload)

    def select_target(self, target: int | str | None, *, reload: bool = False) -> None:
        if target == self._target and (not reload or self._busy or self._review.display):
            return
        self._target = target
        self._heading.update("Inserts" if target == "master" else "Source & Inserts")
        self._focus_pending = False
        self._view = None
        self._overview.display = self._browser.display = False
        if not self._busy:
            self._read_target()

    def review_release(self, target: int) -> None:
        self._target = target
        self._view = None
        self._focus_pending = False
        self._overview.display = self._browser.display = False
        self._begin_review()
        self._send("release", {"target": target}, "Reading track setup…")

    def _read_target(self) -> None:
        if self._target is not None:
            self._send("read", {"target": self._target}, "Reading track setup…")

    def focus_actions(self) -> None:
        if self._review.display:
            self._cancel.focus()
        elif self._browser.display:
            (self._assets if self._items or self._busy else self._entry).focus()
        elif self._view is not None:
            self._actions.focus()
        elif self._busy:
            self._focus_pending = True

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if self._busy or self._review.display or self._view is None:
            return
        if event.option_list is self._actions and self._overview.display:
            kind = event.option.id
            if kind == "clear":
                self._preview("clear")
            elif kind == "loop":
                self._preview("load", kind="loop", value="")
            elif kind:
                self._kind = kind
                self._asset_title.update(_ACTIONS[kind])
                self._entry.placeholder = "Audio file or directory" if kind == "deck" else "Name or path"
                self._sync.display = self._browse.display = kind == "deck"
                self._sync.value = True
                self._overview.display = False
                self._browser.display = True
                self._list_assets("")
        elif event.option_list is self._inserts and self._overview.display:
            self._preview("remove", slot=event.option_index + 1)
        elif event.option_list is self._assets and self._browser.display:
            item = self._items[event.option_index]
            if item["directory"]:
                self._list_assets(item["value"])
            else:
                self._choose(item["value"])
                self._load.focus()

    def _show_overview(self) -> None:
        self._browser.display = False
        self._overview.display = True
        self._actions.focus()
        self._status.update("Choose an action or Tab to the insert chain. Edits require confirmation.")

    def _show_view(self, data: dict[str, Any]) -> None:
        self._view = data
        target = self._target = data["target"]
        master = target == "master"
        self._source_area.display = not master
        source = data["source"]
        actions = [] if master else ["pd", "vcv", "deck", "loop"]
        if master or source:
            actions.append("fx")
        if source and not master:
            actions.append("clear")
            label = terminal_literal(f"Source: {source['kind']} · {source['name']}")
            if source["detail"]:
                label += "\n" + terminal_literal(source["detail"])
        else:
            label = "Source: Empty"
        self._source.update(label)
        self._source_area.scroll_home(animate=False)
        self._actions.clear_options().add_options(Option(_ACTIONS[key], id=key) for key in actions)
        self._actions.highlighted = 0
        effects = data["effects"]
        self._inserts.clear_options().add_options(
            _line(f"{slot:02}  {effect['name']}") for slot, effect in enumerate(effects, 1)
        )
        self._inserts.display = bool(effects)
        if effects:
            self._inserts.highlighted = 0
            self._chain.update("Inserts · Enter to review removal")
        else:
            self._chain.update("No inserts. " + ("Choose Add VST3 effect." if master or source
                                               else "Load a source to add effects."))
        self._overview.display = True
        self._browser.display = False

    def _choose(self, value: str) -> None:
        # Keep the daemon's exact filename even when controls must be escaped for display.
        self._chosen = value
        self._entry.value = terminal_literal(value)

    def _value(self) -> str:
        return self._chosen if self._entry.value == terminal_literal(self._chosen) else self._entry.value

    def _list_assets(self, path: str) -> None:
        self._assets.clear_options()
        self._assets.focus()
        self._choose(path)
        self._entry.disabled = True
        payload = {"action": "browse", "kind": self._kind}
        if self._kind == "deck":
            payload["path"] = path
        self._send("browse", payload, "Browsing…")

    def _show_assets(self, data: dict[str, Any], *, focus: bool) -> None:
        self._items = data["items"]
        self._assets.add_options(_line(("▸ " if item["directory"] else "  ") + item["label"])
                                 for item in self._items)
        if self._items:
            self._assets.highlighted = 0
        self._choose(data["path"] or "")
        if self._kind == "deck":
            if any(not item["directory"] for item in self._items):
                self._status.update("Enter opens a folder or picks a file. Load uses the path below the list.")
            else:
                self._status.update("No audio files here. Open another folder or enter a file or directory.")
        elif self._items:
            self._status.update("Choose an item or type a name or path. Load opens a preview.")
        else:
            self._status.update("None found. Enter a name or full path, or choose Back.")
        if focus:
            (self._assets if self._items else self._entry).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input is self._entry and not self._busy:
            self._load.focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button = event.button
        if self._review.display:
            if button is self._cancel:
                self.cancel_review()
            elif button is self._confirm and not self._busy and self._token:
                self._send("apply", {"action": "apply", "token": self._token}, "Applying change…")
            return
        if self._busy or not self._browser.display:
            return
        if button is self._back:
            self._show_overview()
        elif button is self._browse:
            self._list_assets(self._value())
        elif button is self._load:
            value = self._value()
            if not value:
                self._status.update("Choose an item or enter a name or path first.")
                self._entry.focus()
                return
            fields = {"sync_filter": self._sync.value} if self._kind == "deck" else {}
            self._preview("load", kind=self._kind, value=value, **fields)

    def _begin_review(self) -> None:
        self._editor.display = False
        self._review.display = True
        self._set_reviewing(True)
        self._confirmation.update("")
        self._confirm.disabled = True
        self._cancel.focus()
        self._cancel_requested = False

    def _preview(self, edit: str, **fields: object) -> None:
        self._begin_review()
        self._send_preview(edit, **fields)

    def _send_preview(self, edit: str, **fields: object) -> None:
        assert self._view is not None
        self._send("preview", {"action": "preview", "target": self._target, "identity": self._view["identity"],
                               "edit": edit, **fields}, "Preparing preview…")

    def cancel_review(self) -> bool:
        if not self._review.display:
            return False
        if self._busy in ("release", "preview"):
            self._cancel_requested = True
        elif self._token and not self._busy:
            self._send("cancel", {"action": "cancel", "token": self._token}, "Cancelling…")
        return True

    def close_view(self) -> bool:
        if self.cancel_review():
            return True
        if self._browser.display:
            self._show_overview()
            return True
        return False

    def receive_reply(self, reply: PanelReply, *, focus: bool) -> bool:
        """Return whether the live controls should be reread after a setup edit."""
        action, self._busy = self._busy, None
        data = reply.data
        focus_actions, self._focus_pending = self._focus_pending, False
        if action == "browse":
            self._entry.disabled = False
        # Arrow keys can move faster than the daemon. Only populate the highlighted target.
        if (action == "read" and self._request_target != self._target
                or action == "browse" and self._view is None):
            self._focus_pending = focus_actions
            self._read_target()
            return False
        if action == "browse" and not self._browser.display:
            return False
        if action == "release" and data is not None:
            self._show_view(data)
            if self._cancel_requested:
                action = "cancel"
            elif data["source"] is not None:
                self._send_preview("clear")
                return False
        if action == "preview" and data is not None:
            self._token = data["token"]
            if self._cancel_requested:
                self.cancel_review()
                return False
            self._confirmation.update("\n".join(map(terminal_literal, data["confirmation"].split("\n"))))
            self._review_text.scroll_home(animate=False)
            self._confirm.disabled = False
            self._status.update("Esc cancels; Tab to Confirm.")
            return False
        if self._review.display:
            self._token = None
            self._review.display = False
            self._editor.display = True
            self._set_reviewing(False)
            if focus:
                (self._load if self._browser.display else self._actions).focus()
        if data is None:
            self._status.update(Text(reply.error, style=self.app.current_theme.error))
            if action == "browse" and focus:
                self._entry.focus()
        elif action == "browse":
            self._show_assets(data, focus=focus)
        elif action == "cancel":
            self._status.update("Cancelled. No changes made.")
        else:
            if action != "release":
                self._show_view(data)
            if focus and (action == "apply" or focus_actions):
                self._actions.focus()
            message = terminal_literal(data.get("message", "Choose an action or Tab to the insert chain."))
            self._status.update(Text(message, style=self.app.current_theme.success if action == "apply" else ""))
        return action == "apply"
