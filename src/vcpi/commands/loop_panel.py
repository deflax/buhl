"""Preview capture and request a take for the selected loop track."""

from math import log10
from typing import TYPE_CHECKING

from vcpi.presentation.health import stream_health
from vcpi.loop_recording import MAX_INPUT_BOOST_DB
from vcpi.presentation.status import format_audio_route

if TYPE_CHECKING:
    from vcpi.host import VcpiCore

RECORD_FIELDS = {"action", "track", "generation", "capture"}
BOOST_FIELDS = RECORD_FIELDS | {"boost_db"}


def _input_blocker(host: "VcpiCore", index: int, track, route, running: bool) -> str | None:
    if track is None or track.source_type != "loop":
        return f"Track {index + 1} is not a loop track. Choose Create loop under Source & Inserts in Tracks."
    if track.worker_failure:
        return f"Loop worker failed: {track.worker_failure}. Reload the source under Source & Inserts in Tracks."
    if route is None:
        return f"Assign a capture input to track {index + 1} in F2."
    if not running:
        return "Open an audio output in F2 to enable capture."
    outputs = host.outputs
    if outputs.input_routes.get(index) != route or not outputs.route_is_active(route, running=running):
        return "Capture input is not ready. Check the input in F2."
    return None


def record_loop(host: "VcpiCore", index: int, request: dict) -> None:
    if type(request["generation"]) is not int or not isinstance(request["capture"], str):
        raise ValueError("Expected the displayed loop track and capture input.")
    if request["action"] == "stop":
        # The recorder owns the original capture handle. Stopping must still
        # work if the input route or destination changed after recording began.
        host.loop_recorder.finish(index=index)
        return
    # Keep route recovery and track publication out of the gap between checking
    # the displayed destination and resolving the actual capture ring in start().
    with host.outputs.transaction, host.engine.state_lock:
        track = host.engine.tracks[index]
        if track is None or track.generation != request["generation"]:
            raise ValueError("The loop track changed. Check the target before recording.")
        route = host.outputs.input_preferences.get(index)
        if format_audio_route(route) != request["capture"]:
            raise ValueError("The capture input changed. Check the input before recording.")
        if request["action"] == "boost":
            if track.source_type != "loop":
                raise ValueError("Rec In Boost is only available on loop tracks.")
            host.loop_recorder.set_input_boost(index, request["boost_db"])
            return
        if host.loop_recorder.progress is not None:
            raise ValueError(host.loop_recorder.status)
        if blocker := _input_blocker(host, index, track, route, stream_health(host.engine).running):
            raise ValueError(blocker)
        host.loop_recorder.start(index=index)


def loop_controls_snapshot(host: "VcpiCore", index: int, track) -> dict[str, object] | None:
    if track is None or track.source_type != "loop":
        return None
    with host.outputs.transaction:
        running = stream_health(host.engine).running
        route = host.outputs.input_preferences.get(index)
        capture = format_audio_route(route)
        capture_status = host.outputs.input_status(index, running=running) if route else "not configured"
        input_blocker = _input_blocker(host, index, track, route, running)
        peak = host.outputs.capture_peak(index) if input_blocker is None else None
    recorder = host.loop_recorder
    progress = recorder.progress
    own_take = progress is not None and progress.track == index + 1
    active = own_take and progress.phase == "recording"
    blocker = None if active else recorder.status if progress is not None else input_blocker
    boost_db = recorder.input_boost_db(index)
    return {
        "track": index + 1, "generation": track.generation, "capture": capture,
        "capture_status": capture_status, "peak_dbfs": (20 * log10(peak) + boost_db) if peak else None,
        "input_live": peak is not None, "boost_db": boost_db, "boost_max_db": MAX_INPUT_BOOST_DB,
        "boost_editable": not own_take,
        "action": "stop" if active else None if blocker else "record",
        "blocker": blocker, "result": recorder.status if progress is None else None,
    }


def active_take_status(host: "VcpiCore") -> str | None:
    recorder = host.loop_recorder
    return recorder.status if recorder.progress is not None else None
