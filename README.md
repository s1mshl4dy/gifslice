# gifslice

**gifslice** is a standalone Windows and macOS desktop app for cropping animated GIFs —
and for turning video clips into GIFs. Load a GIF or a video (mp4, webm, mov,
mkv, avi, …), place and shape a crop rectangle over a looping preview, and
export a cropped (and optionally scaled) GIF. It can target a Discord profile
banner in one click, automatically hit a file-size budget, or (for GIF input)
perform a genuinely lossless crop.

It is a GUI front end over a bundled `ffmpeg` + `gifsicle` pipeline.

## Zero-network guarantee

**The running application makes zero network requests.** No telemetry, no
analytics, no update checks, no crash reporting, no remote config. Every GIF
and video is decoded and encoded entirely on your machine. You are invited to confirm this
yourself with a network monitor — gifslice opens no connections, ever. This is
the primary safety property of the app.

## What it does

- Loads an animated GIF — or a video clip — and plays it on a continuous
  loop in the preview. Videos always export as GIF; long/large videos get a
  downscaled, frame-capped preview, but the export always reads the
  full-quality source.
- Overlays a movable, resizable crop rectangle. The discarded area is shown with
  a dark mask plus a diagonal hatch.
- **Freestyle-then-lock workflow:** shape the crop freely by eye, then lock the
  aspect ratio and scale that exact shape.
- Aspect-ratio presets: Discord (17:6), 16:9, 1:1, or Custom.
- **Discord banner mode:** one checkbox sets a 680x240 export at 17:6 with a
  10 MB size limit.
- **Automatic file-size budget:** set a target size in MB and gifslice searches
  for the highest-fidelity encode that fits. If the budget genuinely cannot be
  met, it offers to drop frames (keeping playback speed unchanged).
- **Lossless crop:** for GIF input, with the size limit off and the export
  resolution equal to the crop region, the exported region is bit-identical
  to the source.

## Using the app

1. Click **Open GIF / video…** and pick a GIF or a video clip.
2. Drag the crop rectangle and its handles to frame the region you want.
   - With **Lock aspect ratio** off, dragging a handle reshapes the box freely.
   - Turn **Lock aspect ratio** on to freeze the current shape, then drag to
     scale it.
3. Optionally pick an aspect-ratio preset, enable **Discord banner**, set an
   **Export resolution**, or adjust the **Limit file size** budget.
4. Click **Export…** and choose where to save.

**Reset** (bottom-left) returns all controls to defaults while keeping the GIF;
it takes two clicks to confirm. **New** drops the loaded GIF; it takes two
clicks if you have unsaved changes, one click otherwise.

## Headless CLI and agent use

Everything the GUI does is also available headlessly, so scripts and AI
agents can drive gifslice directly:

```
gifslice probe  input.gif --json
gifslice export input.gif -o banner.gif --discord-banner --allow-frame-drop --json
gifslice export clip.mp4  -o out.gif --start 3 --duration 5 --max-mb 8 --allow-frame-drop
```

Results go to stdout (optionally as JSON), progress to stderr, and distinct
exit codes report what went wrong (0 success, 2 bad arguments, 3 file
problem, 4 encoder failure, 5 size budget unreachable). **If you are an AI
agent learning this app, read [AGENTS.md](AGENTS.md)** — it is the complete,
authoritative reference for the headless interface.

## Fully self-contained

The released download is fully self-contained. There is **no install, no
dependencies, and no setup** for the end user — `ffmpeg` and `gifsicle` are
bundled inside the app.

- **Windows:** download the Windows zip, extract it, and run `gifslice.exe`.
- **macOS:** download the DMG matching your Mac (`apple-silicon` for M-series
  Macs or `intel` for older Macs), open it, and drag `gifslice` to Applications.

The macOS build is ad-hoc signed but not Apple-notarized. The first time you
open it, macOS may require you to right-click the app, choose **Open**, and
confirm. This exception is recorded for subsequent launches.

## Why might the operating system warn about this app?

gifslice does not use paid platform distribution certificates. Because of this:

- **Windows SmartScreen** may show a blue "Windows protected your PC" dialog
  for the new, unsigned executable.
- **Some antivirus engines** may flag it.
- **macOS Gatekeeper** may block the first double-click because the app is not
  notarized. Right-click the app and choose **Open** to approve it explicitly.

These warnings reflect an unrecognized publisher, **not** observed malicious
behavior. New, unsigned PyInstaller executables are also prone to antivirus
false positives from heuristic engines.

### How to proceed

On the SmartScreen dialog, click **More info → Run anyway**.

### How to verify the app is safe

You do not have to take our word for it. The trust model here is
**transparency**, not a certificate:

1. **Read the source.** The entire application is the single file
   [`gifslice.py`](gifslice.py) — public and auditable.
2. **Inspect the public CI build.** Every release is built by GitHub Actions
   from this public source. The build log is public; you can see exactly how
   the executable was produced.
3. **Verify the checksum.** Every release publishes a SHA-256 checksum next to
   the zip. Confirm your download matches:
   ```powershell
   Get-FileHash gifslice-<version>-windows.zip -Algorithm SHA256
   ```
4. **Check the VirusTotal scan** linked on the release page.
5. **Confirm zero network activity.** Run the app with a network monitor (e.g.
   TCPView, Wireshark, or the Windows Resource Monitor) — gifslice makes no
   connections.

## Building from source

```
pip install -r requirements.txt
python fetch_binaries.py     # downloads ffmpeg.exe + gifsicle.exe into bin/
python gifslice.py
```

To produce a packaged build:

```
pip install pyinstaller
python build.py
```

On Windows this creates `dist/gifslice/`; on macOS it creates
`dist/gifslice.app`. The build uses tools in `bin/` when present, otherwise
macOS tools from `PATH`. If Homebrew tools have non-system library dependencies,
install `dylibbundler` so they are copied into the app. Packaged downloads are
large because `ffmpeg` dominates their size; that is expected.

## Trademark disclaimer

gifslice is not affiliated with, sponsored by, or endorsed by Discord Inc.
"Discord" is a trademark of its respective owner and is referenced here only to
describe the target format of a built-in export preset.

## Maintainer note

Each released executable should also be submitted to the Microsoft Security
Intelligence false-positive portal
(<https://www.microsoft.com/en-us/wdsi/filesubmission>) to reduce Microsoft
Defender flags over time.

## License

MIT — see [LICENSE](LICENSE).
