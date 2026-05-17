"""fetch_binaries.py -- local-development helper.

Downloads current stable Windows builds of ffmpeg and gifsicle into ./bin so
that `python gifslice.py` can run from a source checkout. These binaries are
deliberately NOT committed to the repository -- the CI release workflow
obtains them independently.

Usage:
    python fetch_binaries.py

The running gifslice application never makes network requests; this script is
a build-time / development convenience only.
"""

import io
import os
import sys
import zipfile
import urllib.request

BIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin")

# Stable Windows build sources. If a URL goes stale, update it here.
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
GIFSICLE_URL = (
    "https://eternallybored.org/misc/gifsicle/releases/"
    "gifsicle-1.95-win64.zip"
)


def _download(url):
    print(f"  downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "gifslice-fetch"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def _extract_member(zip_bytes, target_name, dest_path):
    """Extract the first archive member whose name ends with target_name."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        match = None
        for name in zf.namelist():
            if name.replace("\\", "/").lower().endswith(target_name.lower()):
                match = name
                break
        if match is None:
            raise RuntimeError(
                f"'{target_name}' not found inside the downloaded archive.")
        with zf.open(match) as src, open(dest_path, "wb") as dst:
            dst.write(src.read())
    print(f"  wrote {dest_path}")


def fetch(name, url, member):
    dest = os.path.join(BIN_DIR, member)
    if os.path.exists(dest):
        print(f"{name}: already present, skipping.")
        return
    print(f"{name}:")
    data = _download(url)
    _extract_member(data, member, dest)


def main():
    os.makedirs(BIN_DIR, exist_ok=True)
    try:
        fetch("ffmpeg", FFMPEG_URL, "ffmpeg.exe")
        fetch("gifsicle", GIFSICLE_URL, "gifsicle.exe")
    except Exception as e:  # noqa: BLE001
        print(f"\nERROR: {e}", file=sys.stderr)
        print("If a download URL is stale, edit the URL constants in "
              "fetch_binaries.py.", file=sys.stderr)
        sys.exit(1)
    print("\nDone. bin/ now contains ffmpeg.exe and gifsicle.exe.")


if __name__ == "__main__":
    main()
