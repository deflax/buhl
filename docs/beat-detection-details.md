# BPM and phase detection: detailed flowcharts

See the [combined BPM and phase flowchart](beat-detection.md) for how these four paths connect.

## 1. Deck files: detect a source beat grid

```mermaid
flowchart TD
    A["Load a file or playlist"] --> B["Selected entry first; remaining entries in background"]
    B --> C{"Source and BPM hint match a cached result?"}
    R["Session restore"] --> C
    C -->|Yes| G{"Usable source grid?"}
    C -->|No, cache-only restore| G
    C -->|No, normal load| D["Decode audio and measure spectral changes"]
    X["Explicit reanalyze: pause and discard cached result"] --> D
    D --> E["Queen Mary tracker proposes beats; keep those backed by onsets"]
    E --> F["Fit one BPM and beat origin from stable regions"]
    F --> H{"Enough support and confidence?"}
    H -->|No| N["Cache rejection"]
    H -->|Yes| O["Resolve half/double time; estimate phrase markers separately"]
    O --> P["Cache BPM, beat origin, confidence, and any phrase markers"]
    N --> G
    P --> G
    G -->|Yes| S["Grid available to playback"]
    G -->|No, sync-ready selection| T["Skip or reject entry"]
    G -->|No, grid not required| U["Readable audio can play manually"]
```

The fit uses the longest stable region for phase. Other regions can support the fit at the same phase or half a beat away. A `--bpm-hint` guides tracking and favors the nearest half/double-time interpretation without overriding the measured BPM. Without a hint, a two-step rhythm heuristic can favor double time. A failed non-default hint gets one retry with the ordinary 120 BPM tracking prior. See [the deck worker](../src/engine/deck_worker.cpp#L307) and [the native detector](../src/engine/beat_analysis.cpp#L216).

## 2. Loop recording: detect, cut, then launch

```mermaid
flowchart TD
    A["Finish recording; include the captured tail"] --> B["Find attacks from 5 ms peak-envelope rises"]
    B --> C["Autocorrelate attacks for 60–200 BPM candidates"]
    C --> D["Fit and score candidate grids against attack times"]
    D --> E{"Reliable fit and a usable cut?"}
    E -->|No| F["Save unquantized WAV; leave playback unchanged"]
    E -->|Yes| G["Cut from first matched attack to whole bars, or two beats if needed"]
    G --> H["Smooth seam; derive exact BPM from cut length"]
    H --> I["Use later attacks for a one-time phase offset, only if they agree"]
    I --> J["Save WAV"]
    J --> K{"Track still valid and mix/source ratio in range?"}
    K -->|No| L["Keep WAV; do not replace playback"]
    K -->|Yes| M["Pass exact BPM and zero file-grid origin to deck; launch on shared downbeat"]
```

The phase correction is a playback offset, not a change to the WAV or a measurement of interface latency. The loop track reuses the recorder’s grid, including on restore. Loading the WAV into an ordinary deck uses the file-grid path instead. A silent capture fails rather than saving an unquantized take. See [the loop detector](../src/vcpi/loop_analysis.py#L25) and [the recorder](../src/vcpi/loop_recording.py#L137).

## 3. Shared clock: where the target BPM and phase come from

```mermaid
flowchart TD
    A["BeatStep Pro MIDI ticks at 24 PPQN"] --> B["Reject erratic intervals; smooth BPM and tick phase"]
    P["MIDI Start or Song Position Pointer"] --> C["Anchor beat position; ticks alone do not confirm beat one"]
    B --> C
    L["Ableton Link"] --> M["Read session BPM and beat; no audio analysis"]
    I["Internal clock"] --> J["Advance from local BPM and monotonic time; tap tempo changes BPM only"]
    C --> K["Clock selection: Auto prefers stable BeatStep, then Link peers, then internal"]
    M --> K
    J --> K
    K --> N["Acquire external clock at next local bar while running; freewheel on clock loss"]
    N --> O["Send shared BPM, continuous beat, and timestamp to decks"]
```

Explicit clock selection overrides Auto’s priority. Transport Stop freezes the sequencer cursor, not the continuous phase sent to decks. See [the shared timeline](../src/vcpi/timeline.py#L108) and [the host’s clock feed](../src/vcpi/host.py#L92).

## 4. Playback: where the detected grid is used

```mermaid
flowchart TD
    A["Source BPM and beat origin"] --> C{"Sync on, usable clock and grid, ratio 0.5–2.0?"}
    B["Shared BPM and beat"] --> C
    C -->|No| D["Manual speed; no phase wait"]
    C -->|Yes| E["Base speed = mix BPM / source BPM"]
    E --> F["Ordinary deck: launch or live jump at matching phase; ease out drift with speed"]
    E --> G["Armed deck loop: start at shared downbeat; correct drift at the wrap"]
    E --> H["Recorded take: launch on shared downbeat; hold matched rate and crossfade phase corrections"]
```

The source grid also drives beat jumps, loop lengths, and playlist BPM sorting. Phrase jumps and waveform markers use the separate phrase-onset map. Slice pads detect transients inside an already-defined loop; they don’t estimate another BPM or beat grid. See [native playback](../src/engine/deck.cpp#L1198) and [slice detection](../src/engine/beat_analysis.cpp#L673).
