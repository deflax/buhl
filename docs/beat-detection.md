# BPM and phase detection: combined flowchart

buhl detects **source** BPM and beat phase from deck files or recorded takes. The **shared clock** supplies the target BPM and phase. A detected source grid never changes the shared clock.

```mermaid
flowchart TD
    subgraph FILE["Deck files"]
        LOAD["Load file or playlist"] --> CACHE{"Cached result for this source and BPM hint?"}
        RESTORE["Restore ordinary deck"] --> CACHE
        REFRESH["Reanalyze: discard cached result"] --> QM["Spectral onsets → Queen Mary beat tracker → fit stable regions"]
        CACHE -->|No, normal load| QM
        CACHE -->|No, restore only| MISSING["No grid available"]
        CACHE -->|Yes| RELIABLE{"Usable grid?"}
        QM --> STORE["Cache fit or rejection"] --> RELIABLE
        RELIABLE -->|Yes| FILEGRID["Source BPM and beat origin; optional phrase markers"]
        RELIABLE -->|No| MISSING
        MISSING --> FILTER{"Sync-ready selection required?"}
        FILTER -->|Yes| SKIP["Skip or reject entry"]
    end

    subgraph TAKE["Recorded loops"]
        REC["Finish recording"] --> FIT["Find attacks → autocorrelate → fit a 60–200 BPM grid"]
        FIT --> CUT{"Usable beat-aligned cut?"}
        CUT -->|No| RAW["Save unquantized WAV if non-silent; keep previous playback"]
        CUT -->|Yes| WAV["Cut whole bars or two beats; smooth seam; save WAV"]
        WAV --> READY{"Same loop track and mix/source ratio 0.5–2.0?"}
        READY -->|No| SAVED["Keep WAV; do not replace playback"]
        READY -->|Yes| EXACT["Exact BPM, zero file-grid origin; optional initial playback phase offset"]
        OLDTAKE["Restore a recorded take with its saved grid and offset"] --> EXACT
    end

    subgraph CLOCK["Shared clock"]
        MIDI["BeatStep Pro: filter 24 PPQN ticks; Start or SPP confirms position"] --> PICK["Auto priority: stable BeatStep, then Link peers, then internal"]
        LINK["Ableton Link: read peer-session BPM and beat"] --> PICK
        LOCAL["Internal: advance local beat at set or tapped BPM"] --> PICK
        PICK --> SHARED["Selected clock supplies BPM and continuous beat"]
    end

    subgraph PLAY["Native deck playback"]
        SYNC{"Sync on, usable grid and clock, ratio 0.5–2.0?"}
        SYNC -->|No| MANUAL["Manual speed; no phase wait"]
        SYNC -->|Yes| RATE["Set matched rate: mix BPM / source BPM"]
        RATE --> SONG["Ordinary deck: match launch/jump phase; correct drift with speed"]
        RATE --> LOOP["Armed deck loop: start on shared downbeat; correct drift at seam"]
        RATE --> RECPLAY["Recorded take: launch on shared downbeat; hold rate and crossfade drift corrections"]
    end

    FILEGRID --> SYNC
    EXACT -->|Bypass file analysis| SYNC
    SHARED --> SYNC
    SHARED -->|Mix BPM| READY
    FILTER -->|No, readable audio| MANUAL
```

A WAV saved by the recorder can also be loaded as an ordinary deck file. In that case it enters at **Load file or playlist**, not at the saved loop-grid bypass.

The [four original flowcharts](beat-detection-details.md) show the detector decisions and playback cases in more detail. See also [Decks](decks.md), [Loop tracks](cli.md#loop-tracks), and [MIDI and timing](midi-and-timing.md).
