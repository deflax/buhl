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


def _record_phrase(host: "VcpiCore", request, client_id: str):
    recorder = host.midi.phrase_recorder
    action = request["record"]
    if request.keys() == {"record", "track", "length"} and action == "arm":
        track = request["track"]
        if type(track) is not int or not 1 <= track <= NUM_TRACKS:
            raise ValueError(f"Track must be 1–{NUM_TRACKS}.")
        if not host.midi.input_names:
            raise ValueError("Connect a generic MIDI input in F5 MIDI first.")
        return {"recording": recorder.arm(client_id, track - 1, request["length"])}
    if request.keys() == {"record"}:
        if action == "options":
            return {"recording": {"state": "setup", "targets": recorder.targets(),
                                  "connected": bool(host.midi.input_names)}}
        if action == "cancel":
            recorder.cancel(client_id)
            return {"recording": {"state": "idle"}}
        if action == "use":
            return {"recording": recorder.use(client_id)}
    if request.keys() == {"record", "bank"} and action == "read":
        bank = request["bank"]
        if type(bank) is not int or not 1 <= bank <= NUM_SEQ_BANKS:
            raise ValueError(f"Bank must be 1–{NUM_SEQ_BANKS}.")
        result = host.sequencer.playback_view(bank - 1)
        result["recording"] = recorder.read(client_id)
        return result
    raise ValueError("Invalid phrase recording request.")


def sequencer_panel_request(host: "VcpiCore", payload: str, client_id: str) -> dict[str, object]:
    request = json.loads(payload)
    sequencer = host.sequencer
    if isinstance(request, dict) and "record" in request:
        return _record_phrase(host, request, client_id)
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
