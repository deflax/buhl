# buhl

![buhl splash screen: a neon owl perched above the orange words “Bassy Unikalniq Hardware Layer”](docs/images/buhl-splash.png)

buhl is a live performance host for hardware-centric setups. It runs Cardinal/VCV and plugdata/Pure Data patches, audio decks, and [live loops](docs/cli.md#loop-tracks), with VST3 effects, MIDI control, and Ableton Link tempo sync.

## Quick start

Install the build tools for your platform. The first launch needs internet access to fetch dependencies.

**Debian/Ubuntu**

```bash
sudo apt install build-essential cmake pkg-config git patch python3-dev python3-venv libasound2-dev
```

**macOS**

```bash
xcode-select --install
brew install python cmake git
```

From the repo root, run `./vcpi` to build the engine and start the daemon. In a second terminal, run `./buhl` to connect. The launchers manage the Python environment.

In the client, press **4** to set your master output, **5** to connect MIDI, and **3** to load a source. Number shortcuts work at an empty prompt; the [function keys](docs/startup.md#terminal-setup-panels) still work too. Decks and loops don't need external plugins; see [plugin setup](docs/plugins.md) for Cardinal and plugdata. For live loops, assign an input in **4 → Audio**, then use **Rec** on the loop track in **3 → Tracks** to start and stop a take. The saved take plays in sync with the shared clock.

## Documentation

- [User guide](docs/README.md): startup, controls, decks, timing, and sessions
- [Dashboard](docs/dashboard.md): performance screens for a browser or USB display
- [Raspberry Pi](rpi-build/README.md): build, provision, and update a bootable image
- [Development](docs/development.md): architecture, builds, and dependency licenses

## License

buhl is licensed under the [GNU Affero General Public License v3.0](LICENSE).
If users interact remotely with a modified version you run, offer them the corresponding source, including your changes.
