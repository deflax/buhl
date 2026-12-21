"""Cached deck browsing and live transport for track parameters."""

from vcpi.deck_bank import current_song_label, playlist_by_bpm
from vcpi.models import is_deck_track

_TRANSPORT = {"track", "generation", "action", "song_id"}
_SELECT = _TRANSPORT | {"slot"}
DECK_ACTION_FIELDS = {
    "select": _SELECT, "play_toggle": _TRANSPORT, "cue": _TRANSPORT, "cue_set": _TRANSPORT,
}
_SONG_CHANGED = "The loaded song changed or is switching. Try again when it is loaded."


def _switching(deck: dict) -> bool:
    requested = deck.get("requested_track_id")
    return bool(deck.get("loading") and requested and requested != deck.get("track_id"))


def _timeline(deck: dict, switching: bool, cue: float | None) -> dict[str, object] | None:
    duration = deck.get("duration") or 0
    if not deck.get("track_id") or duration <= 0:
        return None
    loop = None
    start, bars, bpm = deck.get("loop_start"), deck.get("active_loop_bars"), deck.get("bpm")
    if (deck.get("loop_state") in ("looping", "resize queued", "exit queued")
            and start is not None and bars and bpm and bpm > 0):
        loop = [start, min(duration, start + bars * 240 / bpm)]
    # The overview interleaves RMS, bass and treble. Never use the paused cue window.
    waveform = deck.get("waveform")
    return {
        "levels": waveform[::3].hex() if waveform else None,
        "duration": duration, "position": deck.get("position", 0.0), "cue": cue,
        "phrases": deck.get("waveform_overview_markers", ()),
        "pending": deck.get("requested_seek") if deck.get("loading") and not switching else None,
        "loop": loop,
    }


def deck_snapshot(track_number: int, generation: int, failure: str | None, deck: dict) -> dict[str, object]:
    loaded = deck.get("track_id") or None
    requested = deck.get("requested_track_id") or None
    error = deck.get("error")
    switching = _switching(deck)
    labels = deck.get("song_labels", {})
    filter_grid = deck.get("sync_filter", True)
    songs = [
        {"slot": slot, "id": entry["id"], "title": labels.get(entry["id"]) or entry["title"],
         "bpm": bpm, "excluded": filter_grid and bpm == 0}
        for slot, entry, bpm in playlist_by_bpm(deck)
    ]
    cue = deck.get("cue") if deck.get("cue_set") else None
    return {
        "track": track_number, "generation": generation, "songs": songs,
        "loaded": loaded, "title": current_song_label(deck) if loaded else None,
        "requested": requested if switching or (error and requested != loaded) else None,
        "switching": switching, "playing": bool(deck.get("play")),
        "state": deck.get("state"), "position": int(deck.get("position", 0)),
        "duration": int(deck.get("duration") or 0), "cue": cue,
        "error": failure or error, "failed": bool(failure),
        "timeline": _timeline(deck, switching, cue),
    }


def _checked_deck(track, generation: int) -> dict:
    if not is_deck_track(track) or type(generation) is not int or track.generation != generation:
        raise ValueError("The deck changed. Select it again before applying a control.")
    if track.worker_failure:
        raise ValueError(f"Deck unavailable: {track.worker_failure}")
    return track.deck


def apply_deck_action(engine, index: int, request: dict) -> None:
    action, song_id = request["action"], request["song_id"]
    if not isinstance(action, str) or not isinstance(song_id, str) or not song_id:
        raise ValueError("expected a deck action and song ID")
    if request.keys() != DECK_ACTION_FIELDS.get(action):
        raise ValueError("invalid deck action")
    slot = request.get("slot")
    already_selected = False
    with engine.state_lock:
        deck = _checked_deck(engine.tracks[index], request["generation"])
        if action == "select":
            entries = deck.get("tracks", ())
            if type(slot) is not int or not 1 <= slot <= len(entries) or entries[slot - 1]["id"] != song_id:
                raise ValueError("The playlist changed. Select the song again.")
            already_selected = song_id == deck.get("track_id") == deck.get("requested_track_id")

    if action == "select":
        if not already_selected:
            engine.set_parameter(index, "index", slot)
    elif engine.deck_command(index, action, expected_song_id=song_id) is False:
        raise ValueError(_SONG_CHANGED)
