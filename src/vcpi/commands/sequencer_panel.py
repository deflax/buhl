"""Panel requests for live launches, library edits and short MIDI takes."""

import json
from typing import TYPE_CHECKING

from vcpi.models import NUM_TRACKS

if TYPE_CHECKING:
    from vcpi.host import VcpiCore
    from vcpi.sequencer import Sequencer

SEQUENCER_PANEL_REQUEST = "\x02sequencer"
_TRACK_NUMBERS = {str(n): n for n in range(1, NUM_TRACKS + 1)}


def _edit_library(sequencer: "Sequencer", request):
    kind, name, revision, value = (request[key] for key in ("editor", "name", "revision", "value"))
    if not isinstance(name, str) or type(revision) is not int or not isinstance(value, dict):
        raise ValueError("Expected an editor name, revision and definition.")
    if kind == "phrase" and value.keys() == {"length", "notes"}:
        track = request.get("track")
        if type(track) is not int or not 1 <= track <= NUM_TRACKS:
            raise ValueError(f"Track must be 1–{NUM_TRACKS}.")
        sequencer.set_phrase(track, name, value["length"], value["notes"], revision=revision)
    elif kind == "pattern" and "track" not in request:
        if not value.keys() <= _TRACK_NUMBERS.keys():
            raise ValueError("Invalid pattern tracks.")
        sequencer.set_pattern(name, ((_TRACK_NUMBERS[t], phrase) for t, phrase in value.items()), revision=revision)
    else:
        raise ValueError("Invalid phrase or pattern definition.")


def _record_phrase(host: "VcpiCore", request, client_id: str) -> dict[str, object]:
    recorder = host.midi.phrase_recorder
    action = request["record"]
    host.sequencer.poll_recording()
    if request.keys() == {"record", "track", "length", "source"} and action == "arm":
        track, source = request["track"], request["source"]
        if type(track) is not int or not 1 <= track <= NUM_TRACKS:
            raise ValueError(f"Track must be 1–{NUM_TRACKS}.")
        if source not in ("generic", "beatstep"):
            raise ValueError("Choose a generic MIDI or BeatStep source.")
        return {"recording": host.midi.arm_phrase_recording(client_id, track - 1, request["length"], source=source)}
    if request.keys() == {"record"}:
        if action == "options":
            return {"recording": {"state": "setup", "targets": host.midi.phrase_recording_targets()}}
        if action == "cancel":
            recorder.cancel(client_id)
            return {"recording": {"state": "idle"}}
        if action == "read":
            result = host.sequencer.playback_view()
            recording = recorder.read(client_id)
            result["recording"] = recording
            if recording["state"] == "saved":
                result["editor"] = host.sequencer.launcher_editor_view()
            return result
    raise ValueError("Invalid phrase recording request.")


def sequencer_panel_request(host: "VcpiCore", payload: str, client_id: str) -> dict[str, object]:
    request = json.loads(payload)
    if not isinstance(request, dict):
        raise ValueError("Invalid sequencer request.")
    sequencer = host.sequencer
    if "record" in request:
        return _record_phrase(host, request, client_id)
    if "editor" in request:
        fields = {"editor", "name", "revision", "value"}
        if request.keys() == fields or request.keys() == fields | {"track"}:
            _edit_library(sequencer, request)
        elif request != {"editor": "read"}:
            raise ValueError("Invalid pattern library request.")
        return sequencer.launcher_editor_view()
    if request == {}:
        return sequencer.playback_view()
    if request.keys() == {"action", "value"} and request["action"] == "launch" and isinstance(request["value"], str):
        sequencer.queue_pattern(request["value"])
        return sequencer.playback_view()
    if request == {"action": "cancel"}:
        sequencer.cancel_pattern()
        return sequencer.playback_view()
    raise ValueError("Invalid sequencer request.")
