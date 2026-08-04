"""Build a self-contained gifslice application with PyInstaller.

Windows produces ``dist/gifslice/`` and macOS produces
``dist/gifslice.app``. Both bundles include ffmpeg and gifsicle.

Prerequisites:
    pip install -r requirements.txt pyinstaller

Windows also needs ``python fetch_binaries.py``. On macOS, ffmpeg and
gifsicle may either be placed in ``./bin`` or installed on PATH. When the
PATH copies use non-system dynamic libraries, install ``dylibbundler`` so
those libraries can be copied into the app as well.

Usage:
    python build.py
"""

import os
import platform
import plistlib
import shutil
import subprocess
import sys


ROOT = os.path.dirname(os.path.abspath(__file__))
APP_ID = "com.s1mshl4dy.gifslice"


def _tool_source(name):
    suffix = ".exe" if os.name == "nt" else ""
    filename = name + suffix
    bundled = os.path.join(ROOT, "bin", filename)
    if os.path.exists(bundled):
        return bundled

    if os.name == "nt":
        sys.exit(
            f"Missing bin/{filename}. Run 'python fetch_binaries.py' first."
        )

    found = shutil.which(name)
    if found:
        return found
    sys.exit(
        f"Missing {name}. Put it in bin/ or install it on PATH before building."
    )


def _bundle_macos_libraries(executables, libraries_dir):
    """Copy non-system dylibs used by a Homebrew tool into the app."""
    external = False
    for executable in executables:
        output = subprocess.run(
            ["otool", "-L", executable],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for line in output.splitlines()[1:]:
            dependency = line.strip().split(" ", 1)[0]
            if dependency.startswith(("/opt/homebrew/", "/usr/local/")):
                external = True

    if not external:
        return

    bundler = shutil.which("dylibbundler")
    if not bundler:
        sys.exit(
            "An encoder uses non-system libraries, but dylibbundler is "
            "missing. Install it with 'brew install dylibbundler'."
        )

    cmd = [
        bundler,
        "-od",
        "-b",
    ]
    for executable in executables:
        cmd.extend(("-x", executable))
    cmd.extend(
        (
            "-d",
            libraries_dir,
            "-p",
            "@executable_path/../../Frameworks/gifslice-tools/",
        )
    )
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, check=True)


def _build_windows(tool_sources):
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        "gifslice",
        "--icon",
        os.path.join(ROOT, "gifslice.ico"),
        os.path.join(ROOT, "gifslice.py"),
    ]
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)

    out_dir = os.path.join(ROOT, "dist", "gifslice")
    bin_dst = os.path.join(out_dir, "bin")
    os.makedirs(bin_dst, exist_ok=True)
    for name, source in tool_sources.items():
        destination = os.path.join(bin_dst, name + ".exe")
        shutil.copy2(source, destination)
        print(f"Copied {source} -> {destination}")
    shutil.copy2(os.path.join(ROOT, "gifslice.ico"), out_dir)
    return out_dir


def _build_macos(tool_sources):
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        "gifslice",
        "--icon",
        os.path.join(ROOT, "gifslice.ico"),
        "--osx-bundle-identifier",
        APP_ID,
        os.path.join(ROOT, "gifslice.py"),
    ]
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)

    app_dir = os.path.join(ROOT, "dist", "gifslice.app")
    contents_dir = os.path.join(app_dir, "Contents")
    bin_dst = os.path.join(contents_dir, "MacOS", "bin")
    frameworks_dir = os.path.join(contents_dir, "Frameworks")
    tool_libraries_dir = os.path.join(frameworks_dir, "gifslice-tools")
    os.makedirs(bin_dst, exist_ok=True)

    executables = []
    for name, source in tool_sources.items():
        destination = os.path.join(bin_dst, name)
        shutil.copy2(source, destination)
        os.chmod(destination, 0o755)
        print(f"Copied {source} -> {destination}")
        executables.append(destination)
    _bundle_macos_libraries(executables, tool_libraries_dir)

    version = os.environ.get("GIFSLICE_VERSION", "").removeprefix("v")
    if version:
        plist_path = os.path.join(contents_dir, "Info.plist")
        with open(plist_path, "rb") as src:
            info = plistlib.load(src)
        info["CFBundleShortVersionString"] = version
        info["CFBundleVersion"] = version
        with open(plist_path, "wb") as dst:
            plistlib.dump(info, dst)

    # PyInstaller ad-hoc signs its collected binaries. Re-sign after adding
    # the encoder tools and any of their copied libraries.
    subprocess.run(
        ["codesign", "--force", "--deep", "--sign", "-", app_dir], check=True
    )
    return app_dir


def main():
    if os.name != "nt" and sys.platform != "darwin":
        sys.exit("Packaged builds are supported on Windows and macOS only.")

    tool_sources = {name: _tool_source(name) for name in ("ffmpeg", "gifsicle")}
    for directory in ("build", "dist"):
        shutil.rmtree(os.path.join(ROOT, directory), ignore_errors=True)

    if os.name == "nt":
        output = _build_windows(tool_sources)
    else:
        output = _build_macos(tool_sources)

    print(f"\nBuild complete: {output}")
    if sys.platform == "darwin":
        print(f"Architecture: {platform.machine()}")
        print("Package the app in a DMG for distribution.")
    else:
        print("Zip that folder for distribution.")


if __name__ == "__main__":
    main()
