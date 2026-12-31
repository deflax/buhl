"""Panel requests for live launches, library edits and short MIDI takes."""

import json
from typing import TYPE_CHECKING

from vcpi.models import NUM_TRACKS

if TYPE_CHECKING:
    from vcpi.host import VcpiCore
    from vcpi.sequencer import Sequencer

SEQUENCER_PANEL_REQUEST = "\x02sequencer"
_TRACK_NUMBERS = {str(n): n for n in range(1, NUM_TRACKS + 1)}


def _track_slot(track: object) -> int:
    if type(track) is not int or not 1 <= track <= NUM_TRACKS:
        raise ValueError(f"Track must be 1–{NUM_TRACKS}.")
    return track


def _playback(host: "VcpiCore") -> dict[str, object]:
    result = host.sequencer.playback_view()
    result["beatstep_recording"] = host.midi.phrase_recorder.read_beatstep()
    return result


def _edit_library(sequencer: "Sequencer", request):
    kind, name, revision, value = (request[key] for key in ("editor", "name", "revision", "value"))
    if not isinstance(name, str) or type(revision) is not int or not isinstance(value, dict):
        raise ValueError("Expected an editor name, revision and definition.")
    if kind == "phrase" and value.keys() == {"length", "notes"}:
        track = _track_slot(request.get("track"))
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
        track, source = _track_slot(request["track"]), request["source"]
        if source not in ("generic", "beatstep"):
            raise ValueError("Choose a generic MIDI or BeatStep source.")
        return {"recording": host.midi.arm_phrase_recording(client_id, track - 1, request["length"], source=source)}
    if ((action == "options" and request.keys() == {"record", "track"})
            or (action == "length" and request.keys() == {"record", "track", "length"})):
        index = _track_slot(request["track"]) - 1
        if action == "length":
            recorder.set_capture_length(index, request["length"])
        return {"recording": {"state": "setup", "targets": host.midi.phrase_recording_targets(),
                              "length": recorder.capture_length(index), "length_saved": action == "length"}}
    if request.keys() == {"record"}:
        if action == "cancel":
            recorder.cancel(client_id)
            return {"recording": {"state": "idle"}}
        if action == "read":
            result = _playback(host)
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
        return _playback(host)
    if request.keys() == {"library_revision"}:
        revision = request["library_revision"]
        if revision is not None and (type(revision) is not int or revision < 0):
            raise ValueError("Invalid launcher library revision.")
        result = _playback(host)
        if (editor := sequencer.launcher_editor_update(revision)) is not None:
            result["editor"] = editor
        return result
    if request.keys() == {"action", "value"} and request["action"] == "launch" and isinstance(request["value"], str):
        sequencer.queue_pattern(request["value"])
        return _playback(host)
    if request == {"action": "cancel"}:
        sequencer.cancel_pattern()
        return _playback(host)
    raise ValueError("Invalid sequencer request.")
