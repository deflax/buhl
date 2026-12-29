"""Sequencing command handlers."""

from fractions import Fraction

from vcpi.patterns import TICKS_PER_BEAT
from vcpi.sequencer import NUM_SEQ_BANKS, midi_to_note_name, note_name_to_midi
from vcpi.link import validate_bpm
from .context import track_index


_LAUNCH_COMMANDS = ("phrase", "pattern", "launch", "cancel", "playing")


def _ticks(beats):
    try:
        ticks = Fraction(beats) * TICKS_PER_BEAT
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError(f"Invalid beat value: {beats}.") from error
    if ticks.denominator != 1:
        raise ValueError(f"Beat value {beats} isn't on the 1/{TICKS_PER_BEAT}-beat grid.")
    return int(ticks)


def _notes(tokens):
    events = []
    for token in tokens:
        fields = token.split(":")
        if len(fields) not in (3, 4):
            raise ValueError(f"Expected beat:note[+note...]:length[:velocity], got {token}.")
        start, chord, length = fields[:3]
        start, length = _ticks(start), _ticks(length)
        velocity = int(fields[3]) if len(fields) == 4 else 100
        events.extend((start, note_name_to_midi(pitch), length, velocity) for pitch in chord.split("+"))
    return events


def _launcher(ctx, action, args):
    sequencer = ctx.host.sequencer
    try:
        match action, args:
            case ("phrase", [name, length, *notes]):
                sequencer.set_phrase(name, _ticks(length), _notes(notes))
                ctx.emit(f"Phrase {name} saved.")
            case ("pattern", [name, assignment, *rest]):
                tracks = []
                for token in (assignment, *rest):
                    track, sep, phrase = token.partition("=")
                    if not sep or not phrase:
                        raise ValueError(f"Expected track=phrase or track=off, got {token}.")
                    tracks.append((int(track), None if phrase == "off" else phrase))
                sequencer.set_pattern(name, tracks)
                ctx.emit(f"Pattern {name} saved.")
            case (("phrase" | "pattern") as kind, names) if len(names) <= 1:
                entries = sequencer.launcher_snapshot()[kind + "s"]
                if names and names[0] not in entries:
                    raise ValueError(f"Unknown {kind}: {names[0]}.")
                if not entries:
                    ctx.emit(f"No {kind}s defined.")
                for name in names or sorted(entries):
                    entry = entries[name]
                    if kind == "phrase":
                        length = Fraction(entry["length"], TICKS_PER_BEAT)
                        events = " ".join(
                            f"{Fraction(start, TICKS_PER_BEAT)}:{midi_to_note_name(pitch)}:"
                            f"{Fraction(duration, TICKS_PER_BEAT)}:{velocity}"
                            for start, pitch, duration, velocity in entry["notes"])
                        ctx.emit(f"  {name} {length} {events}".rstrip())
                    else:
                        tracks = " ".join(f"{track}={phrase or 'off'}" for track, phrase in entry.items())
                        ctx.emit(f"  {name} {tracks}")
            case ("launch", [name]):
                sequencer.queue_pattern(name)
                ctx.emit(f"Requested {name} for the next bar.")
            case ("cancel", []):
                ctx.emit("Launch cancelled." if sequencer.cancel_pattern() else "No launch queued.")
            case ("playing", []):
                view = sequencer.launcher_view()
                active = ", ".join(f"track {track}: {name}" for track, name in view["active"].items())
                ctx.emit(f"Playing: {active or 'none'}")
                queued = view["queued"]
                ctx.emit(f"Queued: {queued['name']} at bar {queued['bar']}" if queued else "Queued: none")
                if view["notice"]:
                    ctx.emit(view["notice"])
            case _:
                raise ValueError(f"See help seq {action}.")
    except ValueError as error:
        ctx.emit(f"Error: {error}")


def seq(ctx, arg):
    """Sequencer: seq | seq <bank> <notes...> | seq link <bank> <track> | seq cut <track> | seq clear <bank>

    Examples:
      seq                  -- show all sequence banks
      seq 1 d c b a        -- set bank 1 to D C B A (4 notes per bar)
      seq 1 c              -- set bank 1 to just C (1 note per bar)
      seq 3 C#5 Bb4        -- sharps/flats and octave suffixes work
      seq clear 1          -- clear bank 1
      seq link 1 5         -- attach sequence bank 1 to track 5
      seq cut 5            -- remove sequences from track 5
    """
    parts = ctx.tokens(arg, "seq [bank [notes...]] | seq phrase | seq pattern | seq launch | seq cancel | seq playing")
    if parts is None:
        return

    if parts and (action := parts[0].lower()) in _LAUNCH_COMMANDS:
        _launcher(ctx, action, parts[1:])
        return

    # No args: display all banks
    if not parts:
        seq = ctx.host.sequencer
        any_bank = False
        for bi, bank in enumerate(seq.banks):
            if bank is None:
                continue
            any_bank = True
            notes_str = " ".join(midi_to_note_name(n) for n in bank.notes)
            if bank.linked_track is not None:
                link_str = f" -> track {bank.linked_track + 1}"
            else:
                link_str = ""
            ctx.emit(f"  seq {bi + 1}: {notes_str}{link_str}")
        if not any_bank:
            ctx.emit("  No sequences defined. Use: seq <bank> <note> [note ...]")
        return

    # --- seq link <bank> <track> -----------------------------------------
    if parts[0].lower() == "link":
        if len(parts) != 3:
            ctx.emit("Usage: seq link <bank 1-16> <track 1-16>")
            return
        try:
            bi = int(parts[1]) - 1
            if not 0 <= bi < NUM_SEQ_BANKS:
                raise ValueError(f"bank must be 1-{NUM_SEQ_BANKS}")
        except ValueError as e:
            ctx.emit(f"Error: {e}")
            return
        try:
            si = track_index(int(parts[2]))
        except ValueError as e:
            ctx.emit(f"Error: {e}")
            return
        try:
            ctx.host.sequencer.link(bi, si)
            ctx.emit(f"  seq {bi + 1} -> track {si + 1}")
        except ValueError as e:
            ctx.emit(f"Error: {e}")
        return

    # --- seq cut <track> -------------------------------------------------
    if parts[0].lower() == "cut":
        if len(parts) != 2:
            ctx.emit("Usage: seq cut <track 1-16>")
            return
        try:
            si = track_index(int(parts[1]))
        except ValueError as e:
            ctx.emit(f"Error: {e}")
            return
        ctx.host.sequencer.detach_track(si)
        ctx.emit(f"  track {si + 1}: sequences detached")
        return

    # --- seq clear <bank> -----------------------------------------------
    if parts[0].lower() == "clear":
        if len(parts) != 2:
            ctx.emit(f"Usage: seq clear <bank 1-{NUM_SEQ_BANKS}>")
            return
        try:
            bank_num = int(parts[1])
            bi = bank_num - 1
            if not 0 <= bi < NUM_SEQ_BANKS:
                raise ValueError
        except ValueError:
            ctx.emit(f"Error: bank must be 1-{NUM_SEQ_BANKS}")
            return
        ctx.host.sequencer.clear_bank(bi)
        ctx.emit(f"  seq {bank_num}: cleared")
        return

    # --- remaining forms need a bank number as first arg ----------------
    try:
        bank_num = int(parts[0])
        bi = bank_num - 1
        if not 0 <= bi < NUM_SEQ_BANKS:
            raise ValueError
    except ValueError:
        ctx.emit(f"Error: bank must be 1-{NUM_SEQ_BANKS}")
        return

    # seq <bank> -- show single bank
    if len(parts) == 1:
        bank = ctx.host.sequencer.banks[bi]
        if bank is None:
            ctx.emit(f"  seq {bank_num}: (empty)")
        else:
            notes_str = " ".join(midi_to_note_name(n) for n in bank.notes)
            if bank.linked_track is not None:
                link_str = f" -> track {bank.linked_track + 1}"
            else:
                link_str = ""
            ctx.emit(f"  seq {bank_num}: {notes_str}{link_str}")
        return

    # seq <bank> <note> [note ...]
    note_names = parts[1:]
    try:
        bank = ctx.host.sequencer.set_bank(bi, note_names)
    except ValueError as e:
        ctx.emit(f"Error: {e}")
        return

    notes_str = " ".join(midi_to_note_name(n) for n in bank.notes)
    n = len(bank.notes)
    if n == 1:
        timing = "1 note/bar"
    else:
        timing = f"{n} notes/bar (1/{n} spacing)"
    ctx.emit(f"  seq {bank_num}: {notes_str}  ({timing})")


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
