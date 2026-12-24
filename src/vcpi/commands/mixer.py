"""Built-in mixer controls exposed through get, set, and the terminal mixer."""

from vcpi.models import MAX_DELAY_MS, MIXER_EQ_MAX_DB, MIXER_EQ_MIN_DB

from .context import track_index


_EQ_RANGE = (MIXER_EQ_MIN_DB, MIXER_EQ_MAX_DB)
SWITCH_VALUES = ("on", "off")
MASTER_CONTROL = ".gain"
CONTROLS = {
    ".gain": ("gain", (0.0, 1.0), ""),
    ".low": ("eq_low", _EQ_RANGE, " dB"),
    ".mid": ("eq_mid", _EQ_RANGE, " dB"),
    ".high": ("eq_high", _EQ_RANGE, " dB"),
    ".delay": ("delay_ms", (-MAX_DELAY_MS, MAX_DELAY_MS), " ms"),
    ".mute": ("muted", None, ""),
    ".solo": ("solo", None, ""),
}
CUE_CONTROLS = {
    ".enabled": ("armed", None, ""),
    ".level": ("level", (0.0, 1.0), ""),
    ".mix": ("mix", (0.0, 1.0), ""),
}
_TRACK_LABELS = {
    ".gain": "Fader", ".mute": "Mute", ".solo": "Solo", ".low": "Low EQ",
    ".mid": "Mid EQ", ".high": "High EQ", ".delay": "Delay",
}
_CUE_LABELS = {".enabled": "Cue", ".level": "Level", ".mix": "Cue / master blend"}


def _emit_control(emit, name, value, bounds, units, *, describe):
    details = ""
    if bounds is None:
        value = "on" if value else "off"
        if describe:
            details = "  (choices on, off)"
    elif describe:
        low, high = bounds
        details = f"  (range {low:g} .. {high:g})"
    emit(f"  {name} = {value}{units}{details}")


def list_controls(ctx, track):
    ctx.emit("Mixer:")
    for name, (field, bounds, units) in CONTROLS.items():
        _emit_control(ctx.emit, name, getattr(track, field), bounds, units, describe=True)


def list_cue_controls(ctx):
    state = ctx.host.outputs.cue.snapshot()
    for name, (field, bounds, units) in CUE_CONTROLS.items():
        _emit_control(ctx.emit, name, getattr(state, field), bounds, units, describe=True)


def _parse_value(name, raw_value, bounds):
    if bounds is None:
        if raw_value not in SWITCH_VALUES:
            raise ValueError(f"{name} must be on or off")
        return raw_value == "on"
    low, high = bounds
    value = float(raw_value)
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}")
    return value


def _cue_value(host, name, field, value):
    cue = host.outputs.cue
    if value is not None:
        if name == ".enabled":
            cue.arm(value)
        elif name == ".level":
            cue.set_level(value)
        else:
            cue.set_mix(value)
    state = cue.snapshot()
    if value is not None:
        if state.error:
            raise RuntimeError(state.error)
        host.screen_pages.activity("overview")
    return getattr(state, field)


def _control_spec(target, name):
    controls = CUE_CONTROLS if target == "cue" else CONTROLS
    if name not in controls or (target == "master" and name != MASTER_CONTROL):
        raise ValueError(f"unknown mixer control '{name}' for {target}")
    return controls[name]


def _mixer_value(host, target, name, field, value):
    if target == "cue":
        return _cue_value(host, name, field, value)
    if target == "master":
        if value is not None:
            host.engine.set_master_gain(value)
        return host.engine.master_gain

    index = track_index(int(target))
    track = host.engine.tracks[index]
    if track is None:
        raise ValueError(f"Track {target} is empty")
    if value is not None:
        track = host.engine.set_track_state(index, **{field: value})
        if name in (".mute", ".solo"):
            host.midi.midimix.refresh_leds([index])
    return getattr(track, field)


def control(ctx, target, name, raw_value=None):
    """Read the applied cache, or write through the existing mixer setters."""
    field, bounds, units = _control_spec(target, name)
    value = None if raw_value is None else _parse_value(name, raw_value, bounds)
    actual = _mixer_value(ctx.host, target, name, field, value)
    _emit_control(ctx.emit, name, actual, bounds, units, describe=raw_value is None)


def mixer_panel_state(engine, tracks, target, track, cue):
    """Build the workspace's meter list and selected mixer controls under the engine lock."""
    running = engine.running
    strips = [
        {"target": index + 1, "name": item.name if item is not None else None,
         "peak": engine.track_peak(index) if running and item is not None else 0,
         "muted": item.muted if item is not None else False,
         "solo": item.solo if item is not None else False}
        for index, item in enumerate(tracks)
    ]
    strips.extend((
        {"target": "cue", "name": "Cue", "peak": 0, "armed": cue.armed, "ready": cue.route is not None},
        {"target": "master", "name": "Master", "peak": engine.master_peak if running else 0},
    ))
    if target == "master":
        parameters = [_panel_control(MASTER_CONTROL, "Master level", engine.master_gain, CONTROLS)]
    elif target == "cue":
        parameters = [] if cue.route is None else [
            _panel_control(name, label, getattr(cue, CUE_CONTROLS[name][0]), CUE_CONTROLS)
            for name, label in _CUE_LABELS.items()
        ]
    else:
        parameters = [] if track is None else [
            _panel_control(name, label, getattr(track, CONTROLS[name][0]), CONTROLS)
            for name, label in _TRACK_LABELS.items()
        ]
    return strips, parameters


def _panel_control(name, label, value, controls):
    _, bounds, units = controls[name]
    return {"name": name, "label": label, "kind": "bool" if bounds is None else "float",
            "units": units.strip(), "value": value, "choices": (), "bounds": bounds or ()}


def apply_mixer_panel_edit(host, target, request) -> None:
    index = track_index(target) if type(target) is int else None

    generation = request["generation"]
    if index is not None:
        with host.engine.state_lock:
            track = host.engine.tracks[index]
            if track is None or type(generation) is not int or track.generation != generation:
                raise ValueError(f"Track {target} changed; reload before editing")
    elif generation is not None:
        raise ValueError("master and cue have no track generation")
    name, value = request["name"], request["value"]
    if not isinstance(name, str):
        raise ValueError("expected a mixer control name")
    field, bounds, _ = _control_spec(target, name)
    if bounds is None:
        if type(value) is not bool:
            raise ValueError(f"{name} must be on or off")
    else:
        if type(value) not in (int, float):
            raise ValueError(f"{name} requires a number")
        value = _parse_value(name, value, bounds)
    _mixer_value(host, target, name, field, value)
