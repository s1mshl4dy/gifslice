"""build.py -- reproducible local PyInstaller build for gifslice.

Produces a standalone --onedir build (a folder containing gifslice.exe and its
dependencies). --onedir is used deliberately rather than --onefile: onefile
builds unpack to a temp directory at launch, which heuristic antivirus engines
false-flag far more often.

The bundled ffmpeg.exe / gifsicle.exe are copied into dist/gifslice/bin/ so the
packaged app finds them relative to its own executable.

Prerequisites:
    pip install -r requirements.txt pyinstaller
    python fetch_binaries.py        (populates ./bin)

Usage:
    python build.py
"""

import os
import sys
import shutil
import subprocess

ROOT = os.path.dirname(os.path.abspath(__file__))


def main():
    bin_src = os.path.join(ROOT, "bin")
    for tool in ("ffmpeg.exe", "gifsicle.exe"):
        if not os.path.exists(os.path.join(bin_src, tool)):
            sys.exit(f"Missing bin/{tool}. Run 'python fetch_binaries.py' "
                     f"first.")

    for d in ("build", "dist"):
        shutil.rmtree(os.path.join(ROOT, d), ignore_errors=True)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name", "gifslice",
        "--icon", os.path.join(ROOT, "gifslice.ico"),
        os.path.join(ROOT, "gifslice.py"),
    ]
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)

    out_dir = os.path.join(ROOT, "dist", "gifslice")
    bin_dst = os.path.join(out_dir, "bin")
    os.makedirs(bin_dst, exist_ok=True)
    for tool in ("ffmpeg.exe", "gifsicle.exe"):
        shutil.copyfile(os.path.join(bin_src, tool),
                        os.path.join(bin_dst, tool))
        print(f"Copied {tool} -> {bin_dst}")

    shutil.copyfile(os.path.join(ROOT, "gifslice.ico"),
                    os.path.join(out_dir, "gifslice.ico"))

    print(f"\nBuild complete: {out_dir}")
    print("Zip that folder for distribution.")


if __name__ == "__main__":
    main()
