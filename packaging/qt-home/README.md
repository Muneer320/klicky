# Optional Qt Home window

The standalone window displays confirmed Klicky playback and output state and offers Pause, Resume, Mute and volume. The output picker lists devices and changes routing through the existing CLI when the engine advertises those capabilities. When the engine reports an unavailable output and supports retry, Home offers Retry output while keeping manual Pause independent. It uses the existing CLI for each request. Open the window after starting Klicky through its usual desktop or service controls.

Build with a C++17 compiler, CMake 3.21 or later and Qt 6.4 or later with Qt Quick, Qt Quick Controls 2 and Qt Multimedia:

```sh
cmake -S packaging/qt-home -B build/qt-home -DCMAKE_BUILD_TYPE=Release
cmake --build build/qt-home --config Release
```

Run the resulting `klicky-home` executable with `klicky` on PATH, or pass `--cli` with the absolute path to the installed CLI. Windows developer builds can use the Qt environment to load the matching Qt libraries and QML modules.

Pack previews use short clips from the published prototype, converted to PCM WAV for Qt SoundEffect. On Windows, previews use the engine-confirmed WASAPI endpoint and confirmed volume. Preview requires a confirmed endpoint and is unavailable on platforms where an exact device match is unverified. The preview does not start the engine or request keyboard access.

Windows uses Qt Quick software rendering by default to limit idle memory. An explicit Qt Quick renderer setting overrides this default.

The window refreshes state while visible. Playback controls become available after the engine confirms its state. A failed or timed-out write triggers a fresh read before another change can be sent. Closing the window ends its queries while leaving the existing engine running.

For the engine commands and status formats, see the [CLI reference](../../docs/CLI.md). For setup, see the [Windows guide](../../docs/WINDOWS.md) or [Linux installation guide](../../docs/INSTALLATION.md#linux-from-source).

## Sound library

Open **Sound library** and search by name, switch type or pack ID. **Refresh packs** reads the installed list again. Windows uses `klicky list`. Linux and macOS use the pack names from `klicky status --json`.

On Windows, **Preview** and **Stop preview** play or stop a bundled sample without changing the active pack. A sample can be available even when its pack is not installed. Installed packs without a sample can still be selected. Search covers the full list, including packs beyond the first 32 cards. If refresh fails, the previous list stays visible and selection waits for a successful refresh.

Choose **Use pack** to run `klicky switch --live-only -- NAME`. If the engine exits, Home never saves a selection for the next start. Older CLIs reject the flag, so use a matching CLI build. **Selected** and the Home heading follow the engine's confirmed state. If a change fails, check the message and the confirmed selection before retrying.

### Check a rejected switch

1. Start Home with a CLI fixture that reports a paused engine, lists two packs and rejects the first switch while continuing to answer status queries.
2. Choose the second pack. Leave the library visible for six seconds (two automatic refreshes). Confirm that “The engine did not accept the change.” stays visible, the first pack remains selected and playback stays paused.
3. Allow the switch and retry. Confirm that the error clears, the second pack becomes selected after confirmation and playback stays paused.
