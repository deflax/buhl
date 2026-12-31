# Startup and Configuration

[Documentation index](README.md)

## Startup Modes

The product and interactive client are named buhl. The daemon launcher and Python module use `vcpi`.

| Command | What it does |
|---|---|
| `./vcpi` | Starts headless server mode; creates `.venv` and synchronizes dependencies |
| `./buhl` | Connects interactive client mode; creates `.venv` and synchronizes dependencies |
| `python -m vcpi serve` | Starts headless server with Unix socket control |
| `python -m vcpi cli` | Connects to a running headless server |
| `./buhl --cli` | Opens the same prompt without full-screen setup panels |

Server startup displays the classic `vcpi` wordmark, source revision (if known),
license, and project URL before initializing the host, regardless of `LOG_LEVEL`.
The CLI shows the `buhl` wordmark and the daemon’s project information when it
connects.

Both launchers install the application in editable mode when the environment is
new, `requirements.txt` or `pyproject.toml` changes, or imports point to another
checkout. They ignore the working directory and `PYTHONPATH` when resolving
Python imports. After installation, the launcher checks that `vcpi` resolves to
this checkout before recording success in `$VENV_DIR/.vcpi-requirements.txt`
and `$VENV_DIR/.vcpi-pyproject.toml` (`VENV_DIR` defaults to the repo `.venv`).
Unchanged metadata and a matching import location skip installation. Failed
installs or mismatched imports stop startup and are retried on the next launch.
If two checkouts share `VENV_DIR`, each launcher runs its own source even if the
other checkout reinstalls the package during startup. The daemon’s audio workers
also load the native extension from that checkout. Use separate environments for
checkouts that require different versions of dependencies.
Direct Python startup requires the [manual setup](#manual-setup) below.
`./vcpi` builds the native extension incrementally before starting the daemon.

Default socket path (server and client):

```text
$XDG_RUNTIME_DIR/vcpi/vcpi.sock
# fallback: /tmp/vcpi-<uid>/vcpi.sock
# root fallback: /run/vcpi/vcpi.sock
```

To connect from another machine, SSH into the host and run `./buhl` there.

## Terminal setup panels

`./buhl` opens the normal `buhl>` prompt. Use the number keys shown in the
shortcut bar when the command line is empty and no value field or completion
menu is active. Function keys still switch their panels while editing:

| Number key | Panel | Function key |
|---|---|---|
| **1** | Command | **F1** |
| **2** | Clock | **F2** |
| **3** | Tracks | **F3** |
| **4** | Audio | **F4** |
| **5** | MIDI | **F5** |
| **6** | Sequencer | **F6** |
| **7** | Signal | **F7** |
| **8** | Sessions | **F8** |

Pimpernel Orange (`#FF6333`) marks the prompt, panel headings, and focused list
selections. Sliders, enabled switches, and live meters share the success green
(`#00C600`). Actions and selected parameter choices are purple. Warnings and
the Clock's stopped indicator use Bangface Yellow (`#FFE037`). Errors and
clipping use red (`#FF0000`). Slate (`#506176`) marks off switches, inactive
choices (including on hover), and hovered or unfocused list rows.

The shortcut bar is right-aligned in Command and in panels. The `buhl>` prompt
and any unfinished command stay below it.
Shortcut numbers are green for performance (Clock, Tracks, Sequencer), yellow
for routing and signal checks (Audio, MIDI, Signal), and purple for command and
session management (Command, Sessions).
At the Command prompt, use your terminal's usual text selection, copy, paste,
and scrollback controls. Open panels from there with number or function keys.
Inside a panel, the prompt is aligned to the right and you can click a shortcut
label to switch panels. **Tracks** combines setup, track parameters, and mixer
controls in one workspace.
In panels, the current panel label is orange and underlined. **1** (with an
empty command line), **F1**, or **Ctrl+D** returns to Command. At an empty
Command prompt, **Ctrl+D** disconnects.
Dragging across panel text does not select it. Mouse controls still work, and
editable fields retain their own selection behavior. Some terminals can still
select screen text with a modifier such as **Shift**.
Start typing on any panel to edit `buhl>` in place, unless a value field has focus.
Press **Enter** to submit and see the result on Command. The prompt uses the same
history and completion as Command.
**Tab** and **Shift+Tab** cycle completions in a single row above the shortcuts,
both in Command and in panels. **Esc** dismisses the suggestions. With `--cli`,
the same row appears directly above the prompt.
Pressing **Enter** on an empty Command prompt leaves the shortcut bar in place.
Use `./buhl --cli` to disable panels. Redirected input or output also uses the
plain client with no panels.

### Audio Setup

Press **F4** to open Audio Setup. On the left, use **↑/↓** or click to choose
**Master**, **Cue**, or a loaded track's **Direct output**. An **Audio input**
entry appears for loop tracks and VCV or Pd sources that accept audio.

The right pane follows your selection and shows the device and both channel
lists without dropdowns. Press **Enter** or **→** from the route list to focus
the device list. Use **↑/↓** within a list and **←/→** or **Tab** to move between
controls. **Enter** advances from a list or activates a button. Channel numbers are
1-based on each device and must differ. Devices with ambiguous names or fewer
than two channels in the selected direction are listed but can't be selected.

Nothing changes until you activate **Apply**. Choose **Off** to disconnect
the route, or **Reload** to rescan devices and reload the configured route.
**Esc** goes back without applying pending edits; from the route list it
returns to the prompt.

#### Audio Diagnostics

In **F4 Audio Setup**, click **Diagnostics** or press **Ctrl+T**. The first
snapshot loads when you open the view. Choose the audio engine or a loaded
track on the left, and use **Tab** to scroll its details. Click **Refresh**
or press **Ctrl+R** for a new snapshot; the view does not poll the audio owner.

The engine page shows stream format, callback errors, underruns, and deadline
misses. Track pages show worker failures, missed blocks, and MIDI queue
counts. Peaks are lifetime high-water marks, not live meters; use **F7
Signal Check** for current mixer peaks. Press **Esc** or **Ctrl+T** to return
to routing without discarding pending edits.

### Track Workspace

Press **3** or **F3**, click **Tracks**, or enter `tracks` at the `buhl>` prompt
to open the workspace on the daemon's focused track. Use **↑/↓** in the channel list (or click) to
browse all 16 tracks, Cue, and Master without changing daemon focus. The bars
show live peaks (post-fader on tracks), and **M** and **S** mark muted and soloed tracks.
Each channel takes one row. Long names end in an ellipsis in the list; the
right-hand pane shows the selected channel's full name.

On a loaded track, source and playback controls come first, followed by the
mixer and then insert parameters. The full-width **Audio Out** meter above the
track fader shows the post-fader peak and marks clipping with **!**. EQ and delay
are always visible in the mixer section. Press **Enter** from the channel list
to focus the selected track's controls. Use **Tab** to move between controls and
**Ctrl+R** from the list to reload.

Select Master to adjust its level, or Cue for on/off, level, and cue/master
blend. Open a cue output in **F4 Audio** before adjusting Cue.
Track, Master, and Cue faders use linear gain (0 to 1). The **Audio Out**,
channel-list, and **Rec In** meters use a logarithmic −60 to 0 dBFS scale.

Flip switches **On** or **Off** by clicking or pressing **Space** or **Enter**.
Choose an option from the horizontal strip by clicking it or pressing **←/→**.
Switches and choices apply immediately. Most sliders update the exact-value
field and apply as you drag. The deck **index** and **seek** sliders preview
the position while you drag and apply only when you release. **←/→** applies
each step. To enter a value manually, click or tab into the field and type over
the selected value, then press **Enter** or click **Set** where shown.
Use **Ctrl+A** to select the whole value again. **Current** keeps updating while you edit, but
live updates don't move a focused slider or replace the exact value you're
working on. A submitted edit still shows the value the engine accepts.
Deck seeks and song selections show a **Pending** value until playback
commits the change.

#### Source and insert setup

On an empty track, **Source & Inserts** takes the place of the live controls
in the main pane. Browse Pd or VCV patches, create a loop, or load a deck file or
playlist directory.
You can also enter an asset name or path on the daemon. Turn off the deck's sync
filter to browse audio without a beat grid.

Loaded tracks and **Master** show **Inserts** below their live controls. Choose
**Add VST3 effect** or select an existing insert to review removal. **Cue** has
neither a source nor inserts.

To change a loaded track's source, click **Clear Track** and confirm unloading
the source and removing its inserts. Then choose a source on the empty track.
**Cancel** or **Esc** leaves the track unchanged.

### Decks in the Track Workspace

In **Tracks**, select a deck or loop track to see its waveform and
transport above the exposed parameters without changing the daemon's track
focus. Use **Show Playlist** next to **Clear Track** to give the
playlist the full height of the right pane while keeping the track list on the
left. From the track list, press **Enter** to focus the button, then
**Enter** to open the playlist and start browsing. Click
**Back to Tracks** or press **Esc** to return to the track parameters.
On loop tracks, the capture controls are hidden while browsing the playlist.
Songs are sorted by detected BPM; slot numbers stay the same.
Press **Enter** on a song or click it to request it. **Requested** means the
switch is in progress; **Loaded** marks the song the engine has actually switched
to. If a request fails, the panel shows the error and leaves the loaded marker
on the current song.

Use **Tab** or the mouse for **Play/Pause**. Deck tracks also offer **Cue**
(recall and pause) and **Set Cue** (store the current position). Playback
controls target the loaded song and are unavailable during a song switch.
Loop tracks have **Rec** beside **Play/Pause** instead.

#### Deck Timeline

Above the playlist, the loaded song’s ID and read-only waveform stay visible
while you browse. Taller bars show louder audio; violet, green, and yellow
highlight bass-, mid-, and treble-heavy sections, respectively. The timeline
shows the playhead, saved cue (orange), phrase starts, and active loop range.
A pending seek has its own marker until it takes effect.
An armed loop has no range until it starts; a queued resize or exit still shows
the current loop bounds. While another song is buffering, the ID and waveform
stay on the loaded song.

Use the [deck commands](decks.md) for sync, loop, and phrase controls.
From the track parameters, press **Esc** to return to Command.

### MIDI Setup

**F5** opens **Hardware Controllers**. Use **General MIDI** or **Ctrl+T** to
open generic input routing, or **MIDI Monitor** or **Ctrl+G** to watch input.

#### Hardware Controllers

Choose **MIDI Mix**, **BeatStep Pro**, or **Xone:K2** on the left. Press **Enter**
to move to the port selectors on the right, or use the mouse. Select an
**Input** or, for MIDI Mix and Xone:K2, an **LED output** port, then use the
Apply button below its list. Choose **Off** to disconnect that direction and
forget its saved port. For BeatStep Pro, **Off** also disables automatic
reconnection. Ambiguous ports and ports in use or reserved for another role
cannot be selected. Use **Ctrl+R** after plugging in hardware to reload the
port choices.

The view shows active and saved connections above the selectors. Tab to the
binding list to inspect a control's MIDI message, current target, cached value,
and why it may be inactive. The map reflects what buhl expects; editing a port
doesn't change the controller's mapping. Press **Esc** to return to Command.

#### General MIDI

Select a port on the left, then choose **Connect**, **Disconnect**, or
**Forget** for a saved input that isn't connected. Ambiguous names and ports
reserved by controller integrations cannot be opened here. Use **Reload** or
**Ctrl+R** after plugging in hardware or changing MIDI configuration from
another client.

On the right, the grid shows all 16 MIDI channels and their assigned tracks
(`—` means unassigned). All generic inputs share this grid. Use the arrow keys
and **Enter**, or click a cell, to select a channel. Choose a destination track
or **Unassigned**, then activate **Assign**, **Move**, or **Clear**. Moving an
assigned channel shows both its old and new tracks before you apply. If another
client changes the channel first, MIDI Setup shows the new assignment instead
of overwriting it. You can route to an empty track before loading a source.
Press **Esc** or **Ctrl+T** to return to Hardware Controllers.

#### MIDI Monitor

In **F5 MIDI Setup**, click **MIDI Monitor** or press **Ctrl+G**. The monitor
shows recent notes, CCs, pitch bend, and channel pressure from generic MIDI
inputs. Each row shows the input port, channel, value, and the track assigned
when the message arrived. **Unmapped** means the channel had no assignment.
This confirms receipt, not that a plugin produced sound.

Use the filter to narrow the history by port, message, channel, or track.
**Pause** freezes the view without recording events from the pause; **Clear**
clears only your history. The daemon keeps a short, in-memory history while
monitoring is active. Leaving the view, switching panels, or disconnecting
stops capture for that client. Press **Esc** or **Ctrl+G** to return to the
previous MIDI page.

### Sessions

Press **F8** to browse named [sessions](sessions.md). The preview shows what the
file would restore without changing the live set. Use **Save As** for a new
name, **Overwrite** to replace the selected file, or **Load** to replace the
live set. Review the change before confirming. **Ctrl+R** reloads the file list
and preview; **Esc** cancels a preview or returns to Command.

### Clock & Transport

Press **F2** to see live BPM, bar and beat position, shared transport state,
and both the selected and active clock sources. The clock status shows when
the daemon is acquiring an external clock, holding over after loss, or
following a clock without a confirmed downbeat.

Choose a clock source with **↑/↓** and **Enter**, or click it. Use **Tab**
to enter a BPM and enable or disable Ableton Link. An external clock can
override a manually set tempo. **Start** resets to beat one, **Stop** pauses
the shared transport, **Continue** resumes from the stopped position, and
**Align** resets to beat one without changing whether transport is running.
Deck play/pause remains independent in **Tracks**.

### Sequencer

Press **F6** to open **Patterns**. Choose a pattern in the launcher and
**Queue** it for the next shared bar. The panel shows active phrases and the
queued launch. Saving an edit doesn't launch it.

Open **Phrases** and choose a track slot to edit its notes. Each track has
its own phrase names; patterns are shared across the set. **Save** publishes
a manual edit. **Ctrl+R** reloads saved definitions and discards an editor draft.

In **Record MIDI**, choose a generic input or a dedicated BeatStep lane routed
to VCV or Pd. Set the recording length independently of the editor's loop
length and arm for one pass. Each completed, nonempty pass saves a new phrase
on the destination track (`take-01`, `take-02`, …) without overwriting or
overdubbing a phrase, changing a pattern, or launching anything. Use **F2 Clock
& Transport** to start or stop the shared transport.

For BeatStep Pro hardware capture, focus a VCV or Pd track in slot **5–7**
with its **CONTROL step button**, then press **Rec** (MMC Record Strobe).
Press again to cancel. **Set length** in Record MIDI configures that slot
without arming; hardware Rec otherwise captures one bar.

### Signal Check

Press **F7** to trace a track from its configured MIDI and audio inputs
through its source, inserts, mixer, and output routes. Use **↑/↓** or click a
track to inspect it without changing the daemon's track focus. The panel shows
the first known blocker and points to the relevant setup or performance panel.

Routing status describes what could pass signal, not whether anything is
playing. The separate peak readout measures the selected track's post-fader
send to the master mix and the whole master mix. It does not measure inputs,
direct outputs, or headphones. A muted master send can coexist with a working
direct output.

### Loop Recorder

Choose **Create loop** under **Source & Inserts** in **Tracks**, then assign a capture input and
open an audio output in **F4 Audio**. Select the loop track in **Tracks** to
see **Rec**, its capture input, and anything that still needs setup. The full-width
**Rec In** meter shows the louder channel's peak after boost, even before you start a take.
Use **Rec In Boost** to add up to **+12 dB** to that track's next recording. Back
off if the meter shows **OVER** (0 dBFS or higher). The boost affects only new
takes, not playback or hardware input gain, and lasts until the daemon restarts.
**Rec** targets the selected track without changing the daemon's focus.
CLI `rec` and MIDI Record still use daemon focus.

**Rec** starts capture immediately. Press **Stop Recording** near the end
of the external phrase. buhl finds the source beat and prepares the loop before
syncing playback to the shared clock. Changing selection or focus does not
retarget a take. The status line names the active track even if you browse away
or leave the workspace. The previous loop plays until the new take is ready
and the clock reaches a downbeat.

## Web display

On a Pi image, open `http://buhl.local/` or, if
[HTTPS is enabled](../rpi-build/README.md#browser-terminal-without-ssh),
`https://buhl.local/`. On other installs, open `http://<host-ip>:8420` from a
device on the same network. The daemon starts this read-only display even
without a USB screen. It shows the same dashboard page and follows the same
`screen` commands and controller activity. The vector display switches automatically to
a 16:9 layout in wide windows and keeps the compact layout in narrow or portrait
windows. Tap **Fullscreen** to hide the browser controls. If your browser can't
enter fullscreen from a tab, the button shows a workaround. On iPhone or iPad,
open the dashboard in Safari, choose **Share → Add to Home Screen**, leave
**Open as Web App** on if shown, and launch the new icon. If the daemon
disconnects, the display reconnects automatically.

See [Dashboard Examples](dashboard.md) for all seven pages, including the wide
and compact layouts.

On the Pi image, the dashboard backend listens only on loopback. On other
installs it listens on all IPv4 interfaces by default; set
`VCPI_WEB_BIND=127.0.0.1` for a manually configured local reverse proxy.
The plain HTTP dashboard has no login or encryption. Use it on a trusted
network and don't forward its port to the Internet.
The dashboard itself does not expose the Unix command socket or accept playback
commands. If port 8420 is already in use, the daemon logs a warning and
continues without the web display.
When running a modified build, see the [source-offer requirements](../README.md#license).

### Optional browser terminal

Use [ttyd](https://github.com/tsl0922/ttyd) to open the existing `buhl` client
from the dashboard. The [Raspberry Pi image](../rpi-build/README.md#on-first-boot)
already starts ttyd on loopback and sets up the dashboard link. The image
guide covers [direct HTTPS access without SSH](../rpi-build/README.md#browser-terminal-without-ssh)
and [SSH forwarding](../rpi-build/README.md#on-first-boot). For other installs,
no terminal is exposed by default. Run ttyd as the same unprivileged user as the daemon,
from the checkout:

```bash
ttyd --interface 127.0.0.1 --port 7681 --check-origin --writable --max-clients 2 \
  -- ./buhl
```

If the daemon uses a custom socket, pass the same `--socket PATH` to `./buhl`.
For the Raspberry Pi image service, use `./buhl --socket /run/vcpi/vcpi.sock`.
Run the client directly, not a shell, and do not enable ttyd's URL arguments.
The terminal still has the full `buhl` command set, including `shutdown`.

For SSH access, start the daemon with `VCPI_WEB_TERMINAL_URL=http://127.0.0.1:7681/`
in its environment (for a managed daemon, set it in the service environment
and restart). On your browser's computer, forward both ports:

```bash
ssh -N -L 127.0.0.1:8420:127.0.0.1:8420 -L 127.0.0.1:7681:127.0.0.1:7681 user@buhl-host
```

Open `http://127.0.0.1:8420/` and select **Open terminal** to launch `buhl` in
a new tab. For use without SSH, keep ttyd on loopback behind an authenticated
HTTPS reverse proxy that supports WebSocket upgrades, and set
`VCPI_WEB_TERMINAL_URL` to that public-facing HTTPS URL. The URL is visible to
dashboard visitors; do not put credentials in it. Never expose the writable
ttyd port directly to the network.

## Manual setup

Direct Python startup does not install dependencies or build the extension.
Install the [platform prerequisites](../README.md#setup), then run these
commands from the repo root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python build_native.py

# Terminal 1
.venv/bin/python -m vcpi serve

# Terminal 2
.venv/bin/python -m vcpi cli
```

Build on each target machine using its own virtual environment. Linux uses
PortAudio's ALSA backend; macOS uses CoreAudio. VST3 bundles must match the target
OS and CPU architecture. Do not copy `.venv`, `build/`, or compiled extensions
between platforms. Set `CMAKE_BUILD_PARALLEL_LEVEL=1` on memory-constrained systems.

### macOS SDK troubleshooting

The native build resolves the macOS SDK before initializing the compilers. A
CMake `CMAKE_OSX_SYSROOT` with the required headers takes precedence, followed by
`SDKROOT`, then SDK discovery through `xcrun`. SDK names supplied via
`CMAKE_OSX_SYSROOT` are also resolved through `xcrun`.

If headers such as `TargetConditionals.h` or `assert.h` are missing, run
`xcrun --sdk macosx --show-sdk-path` and check that the reported SDK exists.
After an Xcode or command-line tools update, repair the active developer
directory with `xcode-select` if needed and unset any obsolete `SDKROOT`.
Rerun `./vcpi`; stale cached SDK paths refresh automatically, and you do not
need to delete downloaded dependencies.

## Command history

The interactive client saves commands to `~/.config/vcpi/history` as you enter
them. History survives client disconnects and daemon restarts and is shared by
clients running as the same user. Use **Up/Down** to browse previous commands or
**Ctrl-R** to search them. Piped/non-interactive commands are not saved.

History is separate from saved sessions, so `--no-restore` does not clear it.
To clear it, close your clients and delete `~/.config/vcpi/history`.

## Host Startup Flags

These flags apply when starting the host server (`python -m vcpi serve`).

| Flag | Default | Description |
|---|---|---|
| `--sample-rate <hz>` | `44100` | Positive integer audio sample rate in Hz; startup-only |
| `--buffer-size <frames>` | `512` | Positive integer buffer size in frames; startup-only |
| `--bpm <value>` | restored, otherwise `120.0` | Positive finite tempo in beats per minute |
| `--link` / `--no-link` | restored, otherwise off | Explicitly enable or disable Ableton Link |
| `--clock-source <source>` | restored, otherwise `auto` | Timing authority: `auto`, `internal`, `link`, or `beatstep` |
| `--midi-input <port> [port ...]` | restored | Named MIDI inputs; repeatable, occurrences accumulate |
| `--midimix-input <port>` | restored | Named MIDI Mix input |
| `--midimix-output <port>` | restored | Named MIDI Mix output for LED feedback |
| `--beatstep-input <port>` | restored, otherwise discovered | Named BeatStep Pro input |
| `--output <endpoint>` | restored, otherwise unopened | Start master on channels 1 and 2 of this named endpoint, overriding the saved master route |
| `--session <path>` | `~/.config/vcpi/session.json` | Automatic session file path |
| `--autosave-interval <seconds>` | `60` | Periodic session save interval; `0` disables periodic saves |
| `--no-restore` | off | Skip restoring the automatic session at startup |

When running `serve`, buhl reopens saved master, cue and direct outputs by endpoint and
channel pair. An explicit `--output` overrides only the master, without opening
the saved master first. Without a saved or explicit route, audio stays stopped;
use `audio output` and `set master .out <endpoint> <left> <right>`.
If an output isn't ready at startup, the daemon checks again about every two
seconds and opens the requested route when it becomes available. It doesn't
substitute another device.

A saved headphone route can reopen on its own and keeps its saved on/off state.
If the headphone endpoint is missing or its channels overlap the master on the
same endpoint, only cue stays closed. `--no-restore` skips all saved routes.

Precedence for tempo, timing source, Link, and device connections is **defaults → restored
session → explicit startup options**. Overridden saved connections are not
opened first. Explicit `--midi-input` replaces the saved input selection; use
multiple values or repeated occurrences to open several inputs. Sample rate and
buffer size come from startup options/defaults, not the session.

```bash
./vcpi --sample-rate 48000 --buffer-size 512 --bpm 128 --no-link
./vcpi --midi-input "Pad Controller" --midi-input "Keyboard MIDI" --output "USB Audio"
```

Only one server instance per user is allowed, even if you pass a different
socket path. If a server is already running (e.g. via systemd `payload.service`),
`./vcpi` will refuse to start. Connect to the running instance with `./buhl`
instead. The server lock is released when the process exits, even after a crash.

## USB startup screen

On macOS and Linux, the daemon automatically shows a neon owl in a moonlit
clearing when it finds a Turing/TURZX 3.5-inch Rev A screen (`1a86:5722`,
`USB35INCHIPSV2`). The spirals in its eyes drift apart, then snap into sync.
The buhl wordmark sits above the owl, and the orange tagline
“Bassy Unikalniq Hardware Layer” sits beneath its branch.
The splash and dashboard are rotated 180° from standard landscape. If the screen
is absent or disconnects, the daemon looks for it once a second and redraws
the dashboard when it returns. No flag or separate driver setup is needed.
Unplugging is detected even when the dashboard is idle. On Linux, the daemon
user needs read/write access to the panel's `/dev/ttyACM*` device (usually through
the `dialout` group or a udev rule). Only one program should drive the screen at
a time.

The logo gives way to **Overview**: tempo, clock, transport, running beat count,
four-beat bar phase, and master and cue outputs. Every dashboard page shows
system-wide **CPU** and **MEM** usage. The percentages refresh about once a
second, and each readout turns red when its usage exceeds 80%. CPU usage is
averaged across all cores. The bar phase lights one marker at a time and
jumps to the next on each beat. The beat count and marker follow the shared
transport and freeze when it stops.
**MASTER OUT** and **CUE OUT** each show the device name and its status.
**ON** means the output is enabled, not that sound is necessarily playing.
Below **CUE OUT**, **VOL** and **MIX** show the headphone settings as percentages,
even when cue is off. A mix of 100% is master-only.
Each dashboard page shows the daemon's seven-character commit ID beside the buhl
wordmark when the revision is known.
Clock health shows Link peer count, BeatStep Pro lock, or waiting/holdover
status. The warning line stays blank when healthy. An audio output or owner
failure takes priority over a failed track, then a recent underrun. An
underrun warning clears five seconds after the last increase in the counter.

Use `screen decks` for the focused deck and its track waveform, or `screen mixer`
for eight track strips and a dedicated master strip. `screen playlist` pins the
focused deck's playlist, and `screen overview` returns to the first page.
**Follow** is the startup default: it switches to Overview on clock, transport,
audio, or Xone:K2 headphone rotary changes; Mixer on mixer adjustments or MIDI Mix
bank changes; Playlist on song selection; Session on Xone:K2 or BeatStep loop
controls; Decks on other deck controls; and Track Focus on instrument source
controls. Selecting a track, even if it's already focused, brings up
Decks for a deck or Track Focus otherwise. Routine beat and playback progress
do not switch pages.
`screen auto` rotates through the performance pages every 10 seconds, starting
from the current page (or Overview if Signal Check was open).
`screen follow` returns to Follow mode.
`screen` reports the current page and mode. Selecting a named page or pressing
a page pad pins the result and leaves Follow or slideshow mode.

Decks, Playlist, Session, and Signal Check show the song’s embedded artist and
title when available. If the title is missing, they use the playlist title
(normally the filename).
On Decks, long labels scroll so you can read the full text. For the featured
deck, it shows the phase offset in beats and on a centered
meter: left means delayed, right means advanced. It also shows the momentary
nudge value while a nudge is active.
The vertical pitch fader shows slower playback above zero and faster playback
below it. The BPM readouts compare the song's grid tempo (Auto, ×2 or ×½),
current playback tempo, and shared clock. The color waveform under the seek bar highlights
changes in energy. See the [Decks example](dashboard.md#decks--screen-decks).

Playlist shows up to seven songs per page in the controller's tempo order, with
their original slot numbers, artist and title (falling back to the playlist
title), and grid BPM. The visible songs stay in place until you move past
the first or last song on the page. A requested song is marked as loading
until the deck confirms it. Turning the index control
still requests a load immediately; displaying the playlist does not change
playback or add a confirmation step.

`screen track` pins **Track Focus**. It shows the focused track's source and
assigned generic MIDI channels. For a deck, it shows the current song instead
of the deck name; for an instrument, it shows the last source control you
touched and its applied value. Mixer, deck transport, and playlist controls
retain their own pages.

`screen session` pins **Session**, a live map of deck loops. Each column shows
the track number, current song, loop length in bars, and state. Decks with the
loop off still show the chosen length. When a held loop differs from the chosen
length, the `SET` line shows the chosen length separately. If there are more than
six decks, track focus chooses the group of columns; in Follow mode, touching
a loop control shows that deck's group instead. Viewing the page doesn't change
playback or loop settings.

`screen signal` pins **Signal Check** for the focused track. It shows the
first known issue, if any, plus the cached path from MIDI input through the
source, track FX, master, and output. A missing MIDI route doesn't prove a track
is silent, and “No known blocker” doesn't mean a signal was measured. Follow and
the slideshow never open Signal Check on their own.

On the factory BeatStep Pro CONTROL map, G#/Mixolydian and A# cycle backward
and forward through the pages. Changing track focus or MIDI Mix banks does
not change the pinned page. The mixer follows the connected MIDI Mix's bank, or
the focused track's bank when no MIDI Mix input is open. The eight strips sit
side by side, with a tall peak meter and dBFS readout above each strip's controls.
Track meters read after EQ, fader, mute and solo, but before the master bus.
The master strip stays on the right in either bank. It shows master fader gain
and peaks after master effects and gain, before output clipping.
The bars rise from −30 to 0 dBFS; the numeric readouts still show quieter
peaks. `OVER` means the signal reached 0 dBFS. On a track it warns about
headroom, not necessarily clipping at the output. `-inf` means silence, and
`--` means audio is off. L, M and H are the track EQ bands; EQ and fader gain
are shown in dB.

The daemon turns off the display on clean shutdown. A missing screen is skipped
quietly, and an inaccessible screen does not block startup. If a previous
program left the screen garbled, unplug it and plug it back in before starting
buhl.

## Server and client socket flags

| Mode | Flag | Default | Description |
|---|---|---|---|
| `serve` | `--socket <path>` | auto (see above) | Unix socket to bind |
| `cli` | `--socket <path>` | auto (see above) | Unix socket to connect to |

For a custom socket, pass the same path to both launchers:

```bash
./vcpi --socket /tmp/my-buhl.sock
./buhl --socket /tmp/my-buhl.sock
```

The daemon replaces a stale socket only. It refuses to overwrite a regular
file, symlink, or a socket that is already accepting connections.

## Setting lifetime

| Settings | Lifetime and source |
|---|---|
| Sample rate, buffer size, socket, automatic session path, autosave interval | Startup options; restart the daemon to change |
| Instruments/effects, mixer, routing, tempo, Link, sequences, device targets | Session state; explicit startup options override matching restored settings |
| `debug on` / `debug off` | Current daemon and workers only; not saved in sessions |
| `LOG_LEVEL`, `VST3_PATH`, `VST_PATH`, `VCPI_PATCHES_DIR`, `CARDINAL_VST3_PATH`, `PLUGDATA_VST3_PATH` | Environment inherited at startup; runtime commands do not edit shell/service configuration |

## Logging

Startup logging level is controlled by environment variable `LOG_LEVEL`.
Core and `./vcpi` defaults are `INFO` if unset, showing activity messages,
warnings, and errors without DEBUG noise. The Raspberry Pi `payload.service`
explicitly sets `LOG_LEVEL=INFO`. An explicit `LOG_LEVEL=WARNING` hides INFO.

From a connected client, use `debug` to inspect the current daemon logging level,
`debug on` to enable DEBUG, and `debug off` to return to INFO without restarting.
The change applies to the daemon, live audio/track workers, and subsequently
created workers. It lasts until the daemon exits and does not edit service or
shell configuration. Logs remain in the daemon terminal or service journal,
not in the client response. Use `help debug` for command help.

The daemon and its workers omit timestamps from log messages; `journalctl`
shows the journal's own timestamps.

Applied mixer changes (gain, EQ, mute, and solo) and source/FX parameter
changes still appear at INFO. Each control reports its latest applied value
after about 300 ms of quiet, rather than logging every MIDI event. Deck seeks,
cue recalls, and song selections report only after the deck confirms the change.
Song selection logs include the committed playlist index and song title.

Raw native/plugin stdout and stderr (including ALSA/JACK probing and plugin
print statements) are discarded unless DEBUG is enabled. With `debug on`, they
stream to the daemon terminal with `[daemon]`, `[audio]`, or `[track N]` prefixes.
There are no per-process log files or replay buffers. `debug off` stops
streaming and discards subsequent raw output; structured activity messages,
warnings, and errors continue to appear. Long or unterminated lines may be split into bounded
prefixed fragments. Existing service-journal retention is managed by systemd,
not by buhl.

To see runtime startup diagnostics, use `LOG_LEVEL=DEBUG ./vcpi` before the
daemon starts. The launcher's native CMake configure and build output always
streams with `[build]` prefixes, regardless of `LOG_LEVEL`, including on the
first launch. Failed builds report the failing command and stop startup.

Examples:

```bash
LOG_LEVEL=INFO ./vcpi
LOG_LEVEL=WARNING python -m vcpi serve
```

### Logged events

- CLI command execution (`[CLI] ...`)
- MIDI input events at `DEBUG`
- MIDI Mix fader/knob events at `DEBUG`; mute/solo actions remain at `INFO`
- Final applied track/master gains at `INFO`, after that gain has been quiet for
  300 ms. Further updates replace the pending summary and restart its quiet
  interval, even across queue drains. Gain changes themselves remain immediate;
  only logging is delayed. Track replacement discards the old track's pending
  summary, and shutdown flushes pending final values without waiting.
- Final applied plugin parameters at `INFO`, whether set manually with `set`,
  changed by automatic parameter updates, or changed by MIDI controls. Summaries use a 300 ms
  quiet interval independently for each track/master, effect, and parameter,
  and report the acknowledged value rather than the requested value. Further
  changes replace the pending summary and restart its interval. Failed,
  unbound, and retired-track requests do not produce successful applied logs.
  Parameter changes are immediate; only the summary is delayed. Shutdown flushes
  pending final parameter values.
