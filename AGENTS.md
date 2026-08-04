# gifslice — agent guide

gifslice crops, scales, and size-budgets animated GIFs — and converts video
clips (mp4, m4v, mov, webm, mkv, avi, wmv, mpg, mpeg) into GIFs. The output
is always a GIF. Besides the desktop GUI it has a **headless CLI** designed
to be driven by scripts and AI agents. This file is the contract for that
interface.

Everything runs locally — gifslice makes **zero network requests**.

## Invocation

From a source checkout (requires `pip install -r requirements.txt` and, on
Windows, `python fetch_binaries.py`):

```
python gifslice.py <command> ...
```

From the packaged Windows app:

```
gifslice.exe <command> ...
```

From the packaged macOS app:

```
/Applications/gifslice.app/Contents/MacOS/gifslice <command> ...
```

With no arguments, the GUI opens. Always pass a command for headless use.

> **Packaged exe caveat:** `gifslice.exe` is a windowed binary. Its
> stdout/stderr work normally when **captured or piped** (the normal way a
> program invokes another), but an interactive console without redirection
> shows no output, and `cmd.exe` does not wait for windowed programs unless
> output is piped or you use `start /wait`. Capture both streams and you get
> output and exit codes reliably.

Tool binaries: packaged Windows and macOS apps always use the copies bundled
inside the application. Windows source builds also use `bin\ffmpeg.exe` +
`bin\gifsicle.exe` (never the system PATH). On macOS/Linux source checkouts,
a local `bin/ffmpeg` + `bin/gifsicle` is preferred when present, otherwise the
system PATH is used.

## Output contract

- **stdout** carries only the result (human text, or one JSON object with
  `--json`).
- **stderr** carries progress messages and the human-readable error text.
- The **exit code** states the outcome:

| code | meaning |
|------|---------|
| 0 | success |
| 1 | unexpected internal error |
| 2 | invalid command line or option values (bad flags, crop out of bounds, ratio mismatch) |
| 3 | file problem (input missing or not a GIF, output exists without `--overwrite`, output directory missing) |
| 4 | `ffmpeg`/`gifsicle` missing or failed |
| 5 | size budget cannot be met (rerun with `--allow-frame-drop`, loosen `--max-mb`, or shrink `--size`) |

Prefer `--json` and parse stdout; on failure the JSON object is
`{"ok": false, "error": "<code>", "message": "<human text>", ...}`.

## Commands

### `probe` — inspect the input first

You need the source dimensions to compute a crop rectangle.

```
python gifslice.py probe input.gif --json
```

```json
{
  "ok": true,
  "kind": "gif",
  "path": "/abs/input.gif",
  "width": 480,
  "height": 270,
  "frames": 120,
  "duration_s": 4.8,
  "size_bytes": 9764864
}
```

For a video, `kind` is `"video"` and an `fps` field is added. Video
`frames` is an estimate (`duration × fps`); GIF `frames` is exact.

### `export` — crop / scale / encode

```
python gifslice.py export INPUT -o OUTPUT.gif [options]
```

INPUT is a GIF or a video; OUTPUT must end in `.gif` (the output is always
a GIF).

| option | meaning |
|--------|---------|
| `--crop X Y W H` | crop rectangle in source pixels (default: full frame) |
| `--size W H` | export resolution (default: crop size) |
| `--discord-banner` | preset: 680x240 export at 17:6, 10 MB budget. Without `--crop`, the largest centered 17:6 region is used; with `--crop`, the rectangle must already be 17:6 |
| `--max-mb MB` | size budget; gifslice binary-searches the highest-fidelity lossy level that fits (default: no limit) |
| `--allow-frame-drop` | if the budget is unreachable, automatically keep 1 in N frames (lengthening each kept frame's delay so playback duration is unchanged) instead of exiting 5 |
| `--frame-step N` | force keeping 1 frame in every N up front (default 1); for video this divides the frame rate |
| `--start SECONDS` | video input only: start the clip here (default 0) |
| `--duration SECONDS` | video input only: clip length to convert (default: to the end) |
| `--overwrite` | required to replace an existing output file |
| `--json` | machine-readable result on stdout |

Success JSON:

```json
{
  "ok": true,
  "path": "/abs/out.gif",
  "input_kind": "gif",
  "width": 680,
  "height": 240,
  "frames": 120,
  "size_bytes": 9100000,
  "lossy": 110,
  "frame_step": 1,
  "crop": [0, 45, 480, 169]
}
```

`lossy` is `null` when no lossy recompression was needed, otherwise the
gifsicle `--lossy` level used. `frame_step` > 1 means frames were dropped
(playback duration preserved).

## Recipes

Discord profile banner from any GIF, one call (auto 17:6 crop, 680x240,
fits under 10 MB, drops frames only if it must):

```
python gifslice.py export in.gif -o banner.gif --discord-banner --allow-frame-drop --json
```

Lossless crop (GIF input only) — the exported region is bit-identical to
the source. Holds when there is no `--max-mb`/`--discord-banner` and no
`--size` (or `--size` equals the crop W H):

```
python gifslice.py export in.gif -o out.gif --crop 40 20 320 180
```

Fit an existing GIF under 8 MB without cropping or scaling:

```
python gifslice.py export in.gif -o small.gif --max-mb 8 --allow-frame-drop
```

Turn seconds 3–8 of a video into a GIF that fits under 8 MB:

```
python gifslice.py export clip.mp4 -o out.gif --start 3 --duration 5 --max-mb 8 --allow-frame-drop
```

Video straight to a Discord banner:

```
python gifslice.py export clip.mp4 -o banner.gif --discord-banner --allow-frame-drop --json
```

Probe, then crop a centered square and scale it to 256x256:

```
python gifslice.py probe in.gif --json     # → width 480, height 270
python gifslice.py export in.gif -o sq.gif --crop 105 0 270 270 --size 256 256
```

## Constraints worth knowing

- GIF input is detected by content (any extension); video input is detected
  by extension. Anything else exits 3.
- Lossless crop applies to GIF input only — video conversion always
  re-encodes (256-color GIF palette).
- Video dimensions account for rotation metadata; compute crops against the
  `probe` output and they will match what ffmpeg decodes.
- The crop rectangle must lie fully inside the source bounds; violations
  exit 2 with the source dimensions in the message.
- `--discord-banner` fixes the export size, so it rejects `--size`, and a
  supplied `--crop` must match 17:6 within a 0.005 ratio tolerance.
- Size budgets use binary MB (1 MB = 1,048,576 bytes).
- The GUI (`gifslice.py gui [input.gif]`) is the same pipeline if you need
  to hand off to a human for visual framing.
