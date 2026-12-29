"""Browse live sequence banks and apply one revision-checked edit at a time."""

import json
from typing import TYPE_CHECKING

from vcpi.models import NUM_TRACKS
from vcpi.sequencer import NUM_SEQ_BANKS, SequenceBank

if TYPE_CHECKING:
    from vcpi.host import VcpiCore

SEQUENCER_PANEL_REQUEST = "\x02sequencer"
_VIEW = {"bank"}
_EDIT = _VIEW | {"revision", "action"}
_VALUE = _EDIT | {"value"}


def _edit_library(sequencer, request):
    kind, name, revision, value = (request[key] for key in ("editor", "name", "revision", "value"))
    if not isinstance(name, str) or type(revision) is not int or not isinstance(value, dict):
        raise ValueError("Expected an editor name, revision and definition.")
    if kind == "phrase" and value.keys() == {"length", "notes"}:
        sequencer.set_phrase(name, value["length"], value["notes"], revision=revision)
    elif kind == "pattern":
        numbers = {str(n): n for n in range(1, NUM_TRACKS + 1)}
        if not value.keys() <= numbers.keys():
            raise ValueError("Invalid pattern tracks.")
        sequencer.set_pattern(name, ((numbers[t], phrase) for t, phrase in value.items()), revision=revision)
    else:
        raise ValueError("Invalid phrase or pattern definition.")


def sequencer_panel_request(host: "VcpiCore", payload: str) -> dict[str, object]:
    request = json.loads(payload)
    sequencer = host.sequencer
    if isinstance(request, dict) and "editor" in request:
        if request.keys() == {"editor", "name", "revision", "value"}:
            _edit_library(sequencer, request)
        elif request != {"editor": "read"}:
            raise ValueError("Invalid pattern library request.")
        return sequencer.launcher_editor_view()
    if request == {}:
        return sequencer.playback_view(0)
    if not isinstance(request, dict) or request.keys() not in (_VIEW, _EDIT, _VALUE):
        raise ValueError("Expected a bank, with revision and action when editing.")
    number = request["bank"]
    if type(number) is not int or not 1 <= number <= NUM_SEQ_BANKS:
        raise ValueError(f"Bank must be 1-{NUM_SEQ_BANKS}.")
    index = number - 1
    if request.keys() == _VIEW:
        return sequencer.playback_view(index)

    action, value = request["action"], request.get("value")
    if action == "launch" and isinstance(value, str):
        sequencer.queue_pattern(value)
        return sequencer.playback_view(index)
    if action == "cancel" and request.keys() == _EDIT:
        sequencer.cancel_pattern()
        return sequencer.playback_view(index)

    bank = sequencer.bank_for_edit(index, request["revision"])
    if action == "notes" and isinstance(value, str):
        names = value.split()
        if not names:
            raise ValueError("Enter note names or use Clear to empty the bank.")
        sequencer.set_bank(index, names, velocity=bank.velocity if bank is not None else SequenceBank.velocity)
        message = f"Bank {number} updated."
    elif action == "link" and type(value) is int:
        if not 1 <= value <= len(host.engine.tracks):
            raise ValueError("Invalid track number.")
        sequencer.link(index, value - 1)
        message = f"Bank {number} linked to track {value}."
    elif action == "unlink" and request.keys() == _EDIT:
        sequencer.detach_bank(index)
        message = f"Bank {number} unlinked."
    elif action == "clear" and request.keys() == _EDIT:
        sequencer.clear_bank(index)
        message = f"Bank {number} cleared."
    else:
        raise ValueError("Invalid sequencer action or value.")
    result = sequencer.playback_view(index)
    result["message"] = message
    return result
