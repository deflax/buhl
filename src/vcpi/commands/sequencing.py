"""Sequencing command handlers."""

from vcpi.patterns import beat_text, beat_ticks
from vcpi.sequencer import midi_to_note_name, note_name_to_midi
from vcpi.link import validate_bpm
from .context import track_index


def _notes(tokens):
    events = []
    for token in tokens:
        fields = token.split(":")
        if len(fields) not in (3, 4):
            raise ValueError(f"Expected beat:note[+note...]:length[:velocity], got {token}.")
        start, chord, length = fields[:3]
        start, length = beat_ticks(start), beat_ticks(length)
        velocity = int(fields[3]) if len(fields) == 4 else 100
        events.extend((start, note_name_to_midi(pitch), length, velocity) for pitch in chord.split("+"))
    return events


def _phrase(ctx, args):
    sequencer = ctx.host.sequencer
    if not args:
        library = sequencer.listed_phrases()
        if not library:
            ctx.emit("No phrases defined.")
        for track in sorted(library):
            ctx.emit(f"Track {track}: {', '.join(sorted(library[track]))}")
        return

    try:
        track = int(args[0])
    except ValueError:
        raise ValueError("Expected a track number after seq phrase. See help seq phrase.") from None
    track_index(track)
    if len(args) >= 3:
        _, name, length, *notes = args
        sequencer.set_phrase(track, name, beat_ticks(length), _notes(notes))
        ctx.emit(f"Track {track}: Phrase {name} saved.")
        return

    entries = sequencer.phrase_definitions(track)
    if len(args) == 1:
        ctx.emit(f"Track {track}: {', '.join(sorted(entries)) or 'No phrases defined.'}")
        return
    name = args[1]
    if name not in entries:
        raise ValueError(f"Unknown phrase on track {track}: {name}.")
    entry = entries[name]
    events = " ".join(
        f"{beat_text(n.start)}:{midi_to_note_name(n.pitch)}:{beat_text(n.length)}:{n.velocity}"
        for n in entry.notes)
    ctx.emit(f"  {track} {name} {beat_text(entry.length)} {events}".rstrip())


def seq(ctx, arg):
    """Edit or launch phrases and patterns, or inspect live sequencing."""
    parts = ctx.tokens(arg, "seq [phrase | pattern | launch | cancel | cut | playing]")
    if parts is None:
        return
    action, args = (parts[0].lower(), parts[1:]) if parts else ("playing", [])
    try:
        match action, args:
            case ("phrase", _):
                _phrase(ctx, args)
            case ("pattern", [name, assignment, *rest]):
                tracks = []
                for token in (assignment, *rest):
                    track, sep, phrase = token.partition("=")
                    if not sep or not phrase:
                        raise ValueError(f"Expected track=phrase or track=off, got {token}.")
                    tracks.append((int(track), None if phrase == "off" else phrase))
                ctx.host.sequencer.set_pattern(name, tracks)
                ctx.emit(f"Pattern {name} saved.")
            case ("pattern", names):
                entries = ctx.host.sequencer.pattern_definitions()
                if names and names[0] not in entries:
                    raise ValueError(f"Unknown pattern: {names[0]}.")
                if not entries:
                    ctx.emit("No patterns defined.")
                for name in names or sorted(entries):
                    entry = entries[name]
                    tracks = " ".join(f"{track}={phrase or 'off'}" for track, phrase in entry)
                    ctx.emit(f"  {name} {tracks}")
            case ("launch", [name]):
                ctx.host.sequencer.queue_pattern(name)
                ctx.emit(f"Requested {name} for the next bar.")
            case ("cancel", []):
                ctx.emit("Launch cancelled." if ctx.host.sequencer.cancel_pattern() else "No launch queued.")
            case ("playing", []):
                view = ctx.host.sequencer.launcher_view()
                active = ", ".join(f"track {track}: {name}" for track, name in view["active"].items())
                ctx.emit(f"Playing: {active or 'none'}")
                queued = view["queued"]
                ctx.emit(f"Queued: {queued['name']} at bar {queued['bar']}" if queued else "Queued: none")
                if view["notice"]:
                    ctx.emit(view["notice"])
            case ("cut", [track]):
                index = track_index(int(track))
                ctx.host.sequencer.detach_track(index)
                ctx.emit(f"Track {index + 1}: sequencing stopped.")
            case _ if action not in ("phrase", "pattern", "launch", "cancel", "playing", "cut"):
                raise ValueError(f"Unknown sequencer action: {action}. See help seq.")
            case _:
                ctx.emit(f"Usage: see help seq {action}.")
    except ValueError as error:
        ctx.emit(f"Error: {error}")


def ableton(ctx, arg):
    """Ableton Link commands: ableton link [bpm] | ableton cut

    Subcommands:
      ableton link [bpm]  -- enable Ableton Link (optionally set BPM)
      ableton cut         -- disable Ableton Link
    """
    parts = ctx.tokens(arg, "ableton link [bpm] | ableton cut")
    if parts is None:
        return
    if not parts:
        ctx.emit("Usage: ableton link [bpm] | ableton cut")
        return

    sub = parts[0]
    if (sub == "link" and len(parts) > 2) or (sub != "link" and len(parts) != 1):
        ctx.emit("Usage: ableton link [bpm] | ableton cut")
        return

    if sub == "link":
        if len(parts) > 1:
            try:
                bpm = validate_bpm(parts[1])
            except ValueError as error:
                ctx.emit(f"Error: {error}")
                return
        else:
            bpm = None
        try:
            ctx.host.start_link(bpm)
            ctx.emit(f"  Link enabled at {ctx.host.link.bpm:.1f} BPM")
        except Exception as e:
            ctx.emit(f"Error: {e}")

    elif sub == "cut":
        ctx.host.stop_link()
        ctx.emit("  Link disabled")

    else:
        ctx.emit(f"Unknown ableton subcommand: {sub}")


def clock(ctx, arg):
    """Inspect or control the shared musical timeline."""
    usage = "clock [<bpm> | source <auto|internal|link|beatstep> | start | stop | continue | align]"
    parts = ctx.tokens(arg, usage)
    if parts is None:
        return

    timeline = ctx.host.timeline
    try:
        match parts:
            case []:
                pass
            case ["source", source]:
                timeline.select_source(source)
            case ["start"]:
                timeline.start()
            case ["stop"]:
                timeline.stop()
            case ["continue"]:
                timeline.resume()
            case ["align"]:
                timeline.align()
            case [bpm] if bpm != "source":
                timeline.bpm = bpm
            case _:
                ctx.emit(f"Usage: {usage}")
                return
        sample = timeline.snapshot()
    except (ValueError, RuntimeError) as error:
        ctx.emit(f"Error: {error}")
        return

    ctx.emit(f"  Clock: selected={sample.source} active={sample.active_source} "
             f"status={sample.status} tempo={sample.bpm:.2f} BPM")
    ctx.emit(f"  Transport: {'running' if sample.running else 'stopped'} beat={sample.beat:.3f} "
             f"bar phase={sample.beat % timeline.BAR:.3f}/{timeline.BAR:g} "
             f"position={'confirmed' if sample.position_confirmed else 'unconfirmed'}")
