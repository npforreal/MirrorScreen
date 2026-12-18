# Mirror Screen

Mirror an Android device on a desktop over USB with a Python client for the
scrcpy server protocol. The device uses its hardware encoder; the client
decodes the stream with PyAV and renders YUV planes with Qt/OpenGL. No Android
app or root access is required.

## User

### Requirements

- macOS, Linux, or Windows
- Python 3.11 or newer for source installs
- An Android device with USB debugging enabled
- `adb`; `mirror-screen setup` can download Google's official platform-tools

The desktop must be able to run PySide6 and OpenGL. `ffmpeg` is only needed by
the `selftest` command; video decoding uses the FFmpeg libraries bundled with
PyAV.

### Install

```bash
git clone <this-repository> && cd MirrorScreen
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
source .venv/bin/activate
```

### Start mirroring

Enable **Developer options > USB debugging** on the phone and accept the USB
debugging prompt. Then run:

```bash
mirror-screen setup       # install adb and the pinned scrcpy server
mirror-screen devices     # check that the phone is authorized and visible
mirror-screen             # open the mirroring window
```

The first run downloads the tools into the Mirror Screen cache. Use
`mirror-screen --help` for all options. If several devices are connected, add
`--serial SERIAL`.

For a settings window before connecting, use:

```bash
mirror-screen ui
```

The setup window uses a native minimalist 3-tab layout: **Stream nhanh** (connected
device, purpose quick-modes, cable/Wi-Fi connection, OBS clean capture, and PC audio),
**OBS & Âm thanh** (aspect ratio lock, detached control palette, audio output, and
Discord Rich Presence), and **Nâng cao** (quality profile, codec, resolution, frame
rate, bitrate, buffering, and Discord Client ID). Values passed on the command line
are kept. The stream window is dedicated to the phone display (with an optional
detached control palette that stays outside OBS Window Capture); closing it stops the
session and returns to the main control window.

On macOS, `Mirror Screen.command` can also be double-clicked in Finder:

```bash
./"Mirror Screen.command" --max-size 1280 --no-vsync
```

### Wireless & Profiles

#### Wireless setup (ADB over Wi-Fi)

Mirror Screen supports wireless mirroring using ADB over TCP/IP:

1. Connect the phone over USB once with USB debugging enabled.
2. Enable wireless debugging and remember the device IP:
   ```bash
   mirror-screen devices --enable-wireless
   ```
3. Disconnect the USB cable and start mirroring over Wi-Fi:
   ```bash
   mirror-screen --transport tcp
   # or explicitly with endpoint
   mirror-screen --tcp 192.0.2.15:5555
   ```
4. To forget the saved wireless endpoint:
   ```bash
   mirror-screen --disconnect-wireless
   ```

#### Find a phone on your network

In the app choose **Wi-Fi**: it searches once and lists the phones it sees; click one to select it (**Tìm lại** repeats the search). From the command line:

```bash
mirror-screen devices --scan
```

The search asks adb's mDNS browser and probes TCP port 5555 (or `--tcp` port) across the `/24` of up to two private LAN addresses (VPN, virtual and link-local adapters are skipped). The app searches when you choose Wi-Fi; the CLI only with `--scan`; on managed networks a port scan may be flagged. It will not find phones behind router client isolation or on another subnet.

Android 11+ **Wireless debugging** needs pairing once. Open *Pair device with pairing code* on the phone, then use **Ghép đôi…** in the app, or:

```bash
mirror-screen devices --pair <HOST>:<PAIRING_PORT>
```

The connection port differs from the pairing port and changes after a phone reboot, so search again if a remembered address stops working.

*Caveats*: A phone reboot restarts `adbd` in USB-only mode; connect the USB cable once to re-run `--enable-wireless`. 5 GHz Wi-Fi is strongly recommended over 2.4 GHz for minimal latency and packet jitter.

#### Measured stream profiles (Samsung SM-A176B baseline)

List all profiles with `mirror-screen --list-profiles`:

| Profile | Transport | Video Codec | Bitrate | Audio Bitrate | Jitter Buffer | Target Device / Use Case |
|---|---|---|---|---|---|---|
| `native_usb` | USB | H.264 | 32 Mbps | 320 kbps | 0 ms | USB baseline: lowest latency, native resolution (~58 fps, 6.4 ms decode) |
| `native_usb_smooth` | USB | H.264 | 32 Mbps | 320 kbps | 300 ms | Bounded jitter buffer for smooth playback |
| `native_wifi` | TCP/Wi-Fi | H.265 | 12 Mbps | 192 kbps | 0 ms | Wi-Fi optimized: compact H.265 stream (~58 fps, 6.1 ms decode) |
| `balanced` | Any | H.264 | 24 Mbps | 320 kbps | 0 ms | 1440p capped fallback |
| `weak` | Any | H.264 | 8 Mbps | 192 kbps | 0 ms | 1280p capped for weak hosts or links |
| `very_weak` | Any | H.264 | 4 Mbps | 128 kbps | 0 ms | 720p fallback |

#### Script to App Flag Mapping

| Reference Shell Script | Mirror Screen Equivalent |
|---|---|
| `scrcpy-usb.sh` (32M / audio 320k) | `mirror-screen --link-quality native_usb` |
| `scrcpy-usb.sh --video-buffer=300` | `mirror-screen --link-quality native_usb_smooth` |
| `scrcpy-wifi.sh` (H.265 / 12M / audio 192k) | `mirror-screen --transport tcp --link-quality native_wifi` |

### Audio

Audio is disabled by default. Enable it with `--audio`:

```bash
mirror-screen --audio
mirror-screen --audio --audio-output OUTPUT_ID --mute-phone-audio
```

Forwarded audio plays through the system default output unless an output device
is selected. The phone keeps playing audio by default; use
`--mute-phone-audio` to play it only on the desktop. Output-device enumeration
depends on the available PySide6 multimedia backend, and the system default is
always the fallback. If audio cannot start, video continues and the error is
reported.

### Controls

| Input | Action |
| --- | --- |
| Left click / drag | Tap / swipe |
| Right click | Back |
| Middle click | Home |
| Scroll wheel / trackpad | Scroll; use `--scroll-scale -1` to reverse it |
| Keyboard | Send key events; printable characters use text injection when needed |
| `F11`, `Cmd+F`, `Ctrl+F` | Toggle full screen |
| `Esc` | Leave full screen, otherwise send Escape to the device |
| `Cmd/Ctrl+R` | Rotate the device |
| `Cmd/Ctrl+0` | Refit the window after rotation or resizing |
| `Cmd/Ctrl+P` | Toggle the device display |
| `Cmd/Ctrl+V` | Send the desktop clipboard and paste |
| `Cmd/Ctrl+S` | Save a full-resolution PNG screenshot |
| `Cmd/Ctrl+Q` | Quit |

### Presence

While streaming, the window title and the setup window badge show the app on
the phone (`Mirror Screen — Chrome · DEVICE · 58 fps`). Mirror Screen can also
publish the same details as Discord Rich Presence through Discord's local IPC
socket; nothing is sent to a Mirror Screen server.

Presence is on by default with the shipped Discord application id. Change or
clear the id in the setup window's Discord field (the choice is remembered in
the per-user cache directory), or pass `--discord-client-id <id>` for one run.
Use `--no-discord-presence` to disable it. Presence is best effort: if Discord
is not running, or activity sharing is off (`Discord Settings > Activity
Privacy`), video is unaffected and the reason is logged once. Discord's IPC
socket is only supported on macOS and Linux; Windows keeps the title/badge but
skips Rich Presence.

If the activity card shows a placeholder instead of the Mirror Screen logo,
upload `src/mirror_screen/assets/icon.png` once under the Discord Developer
Portal (`Applications > Mirror Screen > General Information > App Icon`, minimum
512x512) and restart Discord. The icon belongs to the Discord application, so it
cannot be set over the local IPC connection.

### Tuning and diagnostics

```bash
mirror-screen --max-size 0 --bit-rate 40000000  # native size, high bitrate
mirror-screen --no-vsync --no-stats             # prioritize latency
mirror-screen --integer-scale --nearest         # crisp pixel scaling
mirror-screen --max-size 1280 --max-fps 60 --bit-rate 8000000
mirror-screen --codec h265                      # when supported by the device
mirror-screen --trace                            # log rolling pipeline metrics
```

The client keeps only the newest decoded frame. A slow repaint drops stale
frames instead of building latency. `--no-vsync` can remove up to one display
refresh interval of latency, at the cost of possible tearing. Rotation and
folding update the capture size and window aspect ratio automatically unless
`--no-auto-resize` is used.

Use `probe` to test a real device without opening a window:

```bash
mirror-screen probe --duration 6 --screenshot phone.png
```

Use `selftest` to verify demuxing, decoding, colour conversion, and rendering
without a device:

```bash
mirror-screen selftest
```

Common fixes:

- `no Android device found`: unlock the phone, reconnect USB, and accept the
  debugging prompt.
- Unauthorized device: revoke USB debugging authorizations on the phone and
  accept the new prompt.
- Version mismatch: remove the Mirror Screen cache and run `mirror-screen setup`.
- Stutter: try `--no-vsync`, a smaller `--max-size`, a higher bitrate, or H.264.
- Incorrect colours: try `--color-matrix bt601` or `--color-range full`.

### macOS app bundle

Install PyInstaller and build locally:

```bash
.venv/bin/python -m pip install pyinstaller
./packaging/build_macos_app.sh
```

The script creates `dist/Mirror Screen.app`, a platform-named ZIP, and
`dist/SHA256SUMS.txt`. Verify the archive with:

```bash
shasum -a 256 -c dist/SHA256SUMS.txt
```

The app is not signed or notarized. The first launch may still download `adb`
and the pinned server into the user's cache.

## Developer

### Project setup

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
```

Run the deterministic test suite with:

```bash
.venv/bin/python -m pytest
```

The `tests/` package covers protocol framing, control messages, configuration,
audio transport and buffering, decoding, the low-latency pipeline, UI/session
lifecycle, and device probing. `mirror-screen selftest` is the device-free
end-to-end check. Real-device checks still require an authorized Android phone.

### Architecture

```text
src/mirror_screen/
  adb/       platform-tools discovery, installation, and device commands
  scrcpy/    pinned server download, launch, and socket setup
  protocol/  scrcpy wire framing, constants, control, and device messages
  video/     PyAV decoding, frame planes, and the single-slot frame mailbox
  ui/        settings, window, input mapping, geometry, and OpenGL rendering
  audio.py   audio worker, decode/resample, and bounded low-latency buffering
  audio_sink.py  Qt audio output selection and system-default fallback
  app.py     session startup, supervision, reconnection, and teardown
  cli.py     command-line parsing and command dispatch
```

The server is pinned to scrcpy 4.1. The client speaks its video, audio, and
control socket protocol directly and validates the expected framing. The
default tunnel uses `adb reverse`; `--force-adb-forward` exists for devices
where reverse tunnels are unavailable.

Qt/OpenGL work stays on the GUI thread. Device I/O, decoding, audio, and
session supervision run outside it. The video mailbox has one slot, so new
frames replace stale work. The renderer uploads YUV planes directly and does
colour conversion in the shader rather than converting each frame to RGB on
the CPU.

### Packaging

`packaging/build_macos_app.sh` builds the macOS PyInstaller application and
archive. Generated `build/` and `dist/` output should not be committed. The
repository also contains Windows and macOS entry points for frozen builds.

### Current limitations and validation gaps

- One device is supported per session; select it with `--serial` when needed.
- Keyboard mapping targets a US layout.
- There is no gamepad/UHID support or automatic clipboard synchronization.
- H.264 is the compatibility default; other codecs require device encoder and
  decoder support.
- Output selection depends on the host multimedia backend.
- Manual validation remains for native-resolution performance, rotation/folding,
  reconnects, audio keep/mute behavior, output selection, Retina displays, and
  light/dark mode.

### Credits

The wire protocol, server, and overall approach come from
[scrcpy](https://github.com/Genymobile/scrcpy) by Genymobile, licensed under
Apache-2.0. Mirror Screen is an independent client and downloads the official
server release rather than bundling it.

### License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
