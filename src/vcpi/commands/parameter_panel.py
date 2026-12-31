"""Live mixer, source, and insert controls for the terminal track workspace."""

import json
from math import isfinite
from typing import TYPE_CHECKING

from vcpi.commands.deck_panel import DECK_ACTION_FIELDS, apply_deck_action, deck_snapshot
from vcpi.commands.loop_panel import BOOST_FIELDS, RECORD_FIELDS, active_take_status, loop_controls_snapshot, record_loop
from vcpi.commands.mixer import apply_mixer_panel_edit, mixer_panel_state
from vcpi.deck_bank import DECK_LOOP_BARS_BY_LABEL
from vcpi.models import NUM_TRACKS, is_deck_track

if TYPE_CHECKING:
    from vcpi.audio_state import PluginSnapshot
    from vcpi.host import VcpiCore


PARAMETER_PANEL_REQUEST = "\x02parameters"
_VIEW = {"track"}
_WRITE = _VIEW | {"fx", "generation", "token", "name", "value"}
_MIX_WRITE = _VIEW | {"generation", "name", "value"}
_GROUPS = {"controls", "settings"}
_DECK_WRITES = tuple(DECK_ACTION_FIELDS.values())


def _controls(plugin: "PluginSnapshot", deck: dict | None) -> list[dict[str, object]]:
    controls = []
    for name, parameter in plugin.parameters.items():
        if plugin.parameter_group(name) not in _GROUPS:
            continue
        value = plugin.values.get(name)
        kind = parameter.kind
        choices = parameter.valid_values if kind == "enum" else ()
        requested = None
        if deck is not None and deck.get("loading"):
            if name == "seek":
                requested = deck.get("requested_seek")
            elif name == "index" and deck.get("requested_index") != value:
                requested = deck.get("requested_index")
        if deck is not None and name == "loop_bars":
            value = next((label for label, bars in DECK_LOOP_BARS_BY_LABEL.items() if bars == value), value)
            choices = tuple(DECK_LOOP_BARS_BY_LABEL)
        if choices:
            kind = "choice"
        bounds = parameter.range[:2]
        if kind not in ("float", "int") or len(bounds) != 2 or not all(
                type(bound) in (int, float) and isfinite(bound) for bound in bounds) or bounds[0] >= bounds[1]:
            bounds = ()
        control = {"name": name, "label": parameter.label or name, "kind": kind,
                   "units": parameter.units, "value": value, "choices": choices, "bounds": bounds}
        if bounds and deck is not None and name in ("index", "seek"):
            control["commit_on_release"] = True
        if requested is not None:
            control["requested"] = requested
        controls.append(control)
    return controls


def _snapshot(host: "VcpiCore", target: int | str) -> dict[str, object]:
    index = target - 1 if isinstance(target, int) else None
    engine = host.engine
    cue = host.outputs.cue.snapshot()
    with engine.state_lock:
        tracks = engine.tracks
        track = tracks[index] if index is not None else None
        failed = host.failed_playlists.get(index) if index is not None and track is None else None
        strips, mix = mixer_panel_state(engine, tracks, target, track, cue)
        generation = track.generation if track is not None else None
        deck = track.deck if is_deck_track(track) else None
        deck_state = (track.generation, track.worker_failure, deck.copy()) if deck is not None else None
        groups = []
        if track is not None:
            for slot, plugin in enumerate((track.plugin, *track.effects)):
                if plugin is not None:
                    groups.append({
                        "fx": slot, "token": plugin.token,
                        "label": "Source" if slot == 0 else f"FX {slot} · {plugin.display_label or plugin.name}",
                        "parameters": _controls(plugin, deck if slot == 0 else None),
                    })
    loop_controls = loop_controls_snapshot(host, index, track) if index is not None else None
    return {"track": target, "strips": strips, "mix": mix, "generation": generation, "groups": groups,
            "failed_playlist": failed.name if failed is not None else None,
            "deck": deck_snapshot(index + 1, *deck_state) if deck_state is not None else None,
            "loop": loop_controls, "recording": active_take_status(host)}


def parameter_panel_request(host: "VcpiCore", payload: str) -> dict[str, object]:
    request = json.loads(payload)
    engine = host.engine
    if request == {}:
        return _snapshot(host, host.track_focus.snapshot()[0] + 1)
    if not isinstance(request, dict) or request.keys() not in (
        _VIEW, _WRITE, _MIX_WRITE, RECORD_FIELDS, BOOST_FIELDS, *_DECK_WRITES
    ):
        raise ValueError("expected a workspace target with optional mixer, parameter, deck, or recording details")
    track = request["track"]
    if type(track) is not int or not 1 <= track <= NUM_TRACKS:
        if track not in ("master", "cue") or request.keys() not in (_VIEW, _MIX_WRITE):
            raise ValueError("invalid workspace target")
    if request.keys() == _MIX_WRITE:
        apply_mixer_panel_edit(host, track, request)
        return {**_snapshot(host, track), "message": "Mixer updated."}
    if request.keys() == _VIEW:
        return _snapshot(host, track)
    index = track - 1
    if ((request.keys() == RECORD_FIELDS and request["action"] in ("record", "stop"))
            or (request.keys() == BOOST_FIELDS and request["action"] == "boost")):
        record_loop(host, index, request)
        return _snapshot(host, track)
    if "action" in request:
        apply_deck_action(engine, index, request)
        return _snapshot(host, track)
    slot = request["fx"]
    if type(slot) is not int or slot < 0:
        raise ValueError("invalid component")

    with engine.state_lock:
        current = engine.tracks[index]
        if current is None or current.generation != request["generation"] or slot > len(current.effects):
            raise ValueError("Track or insert changed; go back and reload before editing")
        plugin = current.effects[slot - 1] if slot else current.plugin
        if plugin is None or plugin.token != request["token"]:
            raise ValueError("Track or insert changed; go back and reload before editing")
        name, value = request["name"], request["value"]
        if not isinstance(name, str) or name not in plugin.parameters or plugin.parameter_group(name) not in _GROUPS:
            raise ValueError("That parameter is not editable in this panel")
        kind = plugin.parameters[name].kind
        before = plugin.values.get(name)
        deck = slot == 0 and is_deck_track(current)
        if deck and name == "loop_bars" and isinstance(value, str):
            if value not in DECK_LOOP_BARS_BY_LABEL:
                raise ValueError("choose a listed loop length")
            value = DECK_LOOP_BARS_BY_LABEL[value]
        elif kind == "bool" and type(value) is not bool:
            raise ValueError("choose On or Off")
        elif kind in ("float", "int") and (type(value) not in (int, float) or not isfinite(value)):
            raise ValueError("enter a finite number")
        elif kind == "enum" and not isinstance(value, str):
            raise ValueError("choose a listed value")

    actual = engine.set_parameter(index, name, value, fx_index=slot - 1 if slot else None)
    result = _snapshot(host, track)
    if deck and name in ("index", "seek"):
        result["message"] = "Deck selection requested." if name == "index" else "Deck seek requested."
    else:
        result["message"] = "Parameter unchanged." if before == actual else "Parameter updated."
    return result
