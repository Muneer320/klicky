# Optional Qt Home window

The standalone window displays confirmed Klicky playback and output state and offers Pause, Resume, Mute and volume. When the engine reports an unavailable output and supports retry, Home offers Retry output while keeping manual Pause independent. It uses the existing CLI for each request. Open the window after starting Klicky through its usual desktop or service controls.

Build with a C++17 compiler, CMake 3.21 or later and Qt 6.4 or later with Qt Quick and Qt Quick Controls 2:

```sh
cmake -S packaging/qt-home -B build/qt-home -DCMAKE_BUILD_TYPE=Release
cmake --build build/qt-home --config Release
```

Run the resulting `klicky-home` executable with `klicky` on PATH, or pass `--cli` with the absolute path to the installed CLI. Windows developer builds can use the Qt environment to load the matching Qt libraries and QML modules.

The window refreshes state while visible. Playback controls become available after the engine confirms its state. A failed or timed-out write triggers a fresh read before another change can be sent. Closing the window ends its queries while leaving the existing engine running.

For the engine commands and status formats, see the [CLI reference](../../docs/CLI.md). For setup, see the [Windows guide](../../docs/WINDOWS.md) or [Linux installation guide](../../docs/INSTALLATION.md#linux-from-source).
