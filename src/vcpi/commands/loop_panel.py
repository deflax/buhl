"""Preview capture and request a take for the selected loop track in Params."""

from typing import TYPE_CHECKING

from vcpi.loop_recording import valid_loop_tempo
from vcpi.presentation.health import stream_health
from vcpi.presentation.status import format_audio_route

if TYPE_CHECKING:
    from vcpi.host import VcpiCore

RECORD_FIELDS = {"action", "track", "generation", "capture"}


def _blocker(host: "VcpiCore", index: int, track, route, running: bool) -> str | None:
    if (progress := host.loop_recorder.progress) is not None:
        return f"Track {progress.track} is {'recording' if progress.phase == 'recording' else 'saving a take'}."
    if track is None or track.source_type != "loop":
        return f"Track {index + 1} is not a loop track. Choose a loop source in F4."
    if track.worker_failure:
        return f"Loop worker failed: {track.worker_failure}. Reload the track in F4."
    if route is None:
        return f"Assign a capture input to track {index + 1} in F2."
    if not running:
        return "Open an audio output in F2 to enable capture."
    outputs = host.outputs
    if outputs.input_routes.get(index) != route or not outputs.route_is_active(route, running=running):
        return "Capture input is not ready. Check the input in F2."
    if not valid_loop_tempo(host.timeline.cached_snapshot.bpm):
        return "Set the clock tempo to 20–400 BPM in F9."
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
        if blocker := _blocker(host, index, track, route, stream_health(host.engine).running):
            raise ValueError(blocker)
        host.loop_recorder.start(index=index)


def loop_controls_snapshot(host: "VcpiCore", index: int, track) -> dict[str, object] | None:
    if track is None or track.source_type != "loop":
        return None
    running = stream_health(host.engine).running
    route = host.outputs.input_preferences.get(index)
    recorder = host.loop_recorder
    progress = recorder.progress
    stopping = progress is not None and progress.track == index + 1 and progress.phase == "recording"
    blocker = None if stopping else _blocker(host, index, track, route, running)
    return {
        "track": index + 1, "generation": track.generation, "capture": format_audio_route(route),
        "capture_status": host.outputs.input_status(index, running=running) if route else "not configured",
        "action": "stop" if stopping else None if blocker else "record",
        "blocker": blocker, "result": recorder.status if recorder.progress is None else None,
    }


def active_take_status(host: "VcpiCore") -> str | None:
    recorder = host.loop_recorder
    return recorder.status if recorder.progress is not None else None
