# Development

[Documentation index](README.md)

For the runtime architecture, source layout, and focused regression tests, see the
[project codemap](codemap.md).

## Native build cache

See [startup and configuration](startup.md#manual-setup) for the manual build
and [macOS SDK troubleshooting](startup.md#macos-sdk-troubleshooting).

CMake links `_vcpi_native` in the build cache at
`build/engine/<platform-architecture-python-abi>/<checkout-id>/`. After a
successful build, `build_native.py` atomically publishes the selected extension
under the checkout lock. When Python's extension suffix already identifies the
CPU (including on Raspberry Pi), the file lives in `src/vcpi/`. Otherwise, as on
macOS, it lives in `src/vcpi/_native/<architecture>/`. Each Python process picks
its architecture, so switching builds doesn't redirect a running daemon's new
audio workers.

The checkout ID is derived from the resolved checkout path. Moving or copying a
checkout selects a fresh cache rather than reusing incompatible absolute
CMake paths. Existing caches are left untouched, and the first build at the new
location may download the pinned build dependencies again.

## Dependency licenses

The native engine uses JUCE (AGPL-3.0), pybind11 (BSD-3-Clause), PortAudio
(under its own permissive license), and [Queen Mary DSP](https://github.com/c4dm/qm-dsp)
(GPL-2.0-or-later). See [the build configuration](../src/engine/CMakeLists.txt)
for the pinned revisions. Queen Mary DSP's original notices and bundled KissFFT
license remain in the fetched sources. `aalink` retains its GPL-3.0 license; the
GPLv3 text is included in [LICENSE](../LICENSE). Separately installed VST3 plugins
retain their respective licenses.
