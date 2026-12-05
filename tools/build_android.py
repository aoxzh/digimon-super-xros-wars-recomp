#!/usr/bin/env python3
"""Build an Android APK of the game on this PC, from the player's own ROM.

The APK contains code translated from the game, exactly like ``game\\``. It is
for the player's own phone only and must never be shared or uploaded.

It reuses the banks the Windows build already generated (``game\\build``), so
run the normal first start first; the launcher does that for you. The Android
toolchain (JDK 17, Gradle, Android SDK + NDK) is not bundled: on first use it
is downloaded from the official sources, checked against ``kit.lock.json`` and
kept in ``android-tools\\`` next to the launcher (several GB). Installing the
Android SDK needs the Android SDK License to be accepted, which the launcher
asks the player for and passes on as ``--accept-android-licenses``.
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile

from rom_identity import CLEAN_ROM_SHA1, binding_from_build_json, rewrite_game_toml

PORT = Path(__file__).resolve().parents[1]
APK_NAME = "DigimonSuperXrosWarsRecomp.apk"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class BuildError(Exception):
    pass


class Progress:
    def __init__(self, enabled: bool, total: int) -> None:
        self.enabled, self.total, self.done = enabled, total, 0

    def step(self, label: str) -> None:
        print(f"@progress {self.done} {self.total} {label}" if self.enabled
              else f"[{self.done + 1}/{self.total}] {label}", flush=True)
        self.done += 1

    def finish(self) -> None:
        if self.enabled:
            print(f"@progress {self.total} {self.total} Done", flush=True)


def digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(entry: dict, cache: Path, log) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / entry["url"].rsplit("/", 1)[-1].replace("%2B", "+")
    algo = "sha256" if "sha256" in entry else "sha1"
    want = entry[algo]
    if dest.exists() and digest(dest, algo) == want:
        return dest
    log(f"download {entry['url']}")
    tmp = dest.with_name(dest.name + ".part")
    # curl ships with Windows 10+ and copes with flaky networks (retries, resume,
    # stall detection); Python's own downloader is only the fallback.
    curl = shutil.which("curl")
    if curl:
        subprocess.run([curl, "-fsSL", "--retry", "5", "--retry-all-errors", "--speed-limit", "1024",
                        "--speed-time", "60", "-C", "-", "-o", str(tmp), entry["url"]], check=True,
                       creationflags=NO_WINDOW)
    else:
        with urllib.request.urlopen(entry["url"], timeout=60) as r, tmp.open("wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
    if digest(tmp, algo) != want:
        tmp.unlink(missing_ok=True)
        raise BuildError(f"download check failed for {dest.name} ({algo} mismatch)")
    tmp.replace(dest)
    return dest


def unzip(archive: Path, dest: Path, strip: int = 1) -> None:
    tmp = dest.with_name(dest.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            parts = Path(info.filename).parts[strip:]
            if not parts:
                continue
            target = tmp.joinpath(*parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)
    if dest.exists():
        shutil.rmtree(dest)
    tmp.rename(dest)


# CMake copies an out-of-tree source path into the object directory as C_/...,
# so every object path repeats the folder the kit was unpacked into. The ninja
# that ships with the SDK's CMake 3.22.1 (1.10) cannot stat a path of 260+
# characters: the file then looks missing, build.ninja never looks up to date
# and the build dies with "manifest 'build.ninja' still dirty after 100 tries".
# Spelling the kit through a temporary drive letter keeps all of it short.
DRIVE_LETTERS = "ZYXWVUTSRQPONMLK"


def map_short_root(target: Path) -> tuple[Path, str | None]:
    """Return *target* spelled through a freshly mapped drive letter."""
    if os.name != "nt":
        return target, None
    for letter in DRIVE_LETTERS:
        if Path(f"{letter}:/").exists():
            continue
        result = subprocess.run(["subst", f"{letter}:", str(target)], capture_output=True,
                                creationflags=NO_WINDOW, check=False)
        mapped = Path(f"{letter}:/")
        if result.returncode == 0 and mapped.exists():
            return mapped, letter
    return target, None


def unmap_drive(letter: str) -> None:
    subprocess.run(["subst", f"{letter}:", "/d"], capture_output=True, creationflags=NO_WINDOW, check=False)


class Runner:
    def __init__(self, logfile: Path, env: dict[str, str]) -> None:
        self.logfile, self.env = logfile, env

    def log(self, text: str) -> None:
        with self.logfile.open("a", encoding="utf-8", errors="replace") as out:
            out.write(text + "\n")

    def __call__(self, label: str, command: list, stdin: str | None = None, cwd: Path | None = None) -> None:
        with self.logfile.open("a", encoding="utf-8", errors="replace") as out:
            out.write(f"\n==== {label}\n$ {' '.join(str(c) for c in command)}\n")
            out.flush()
            started = time.monotonic()
            result = subprocess.run([str(c) for c in command], stdout=out, stderr=subprocess.STDOUT,
                                    input=stdin.encode() if stdin else None, env=self.env, cwd=cwd,
                                    check=False, creationflags=NO_WINDOW)
            out.write(f"==== {label}: exit {result.returncode} in {time.monotonic() - started:.1f}s\n")
        if result.returncode:
            raise BuildError(f"{label} failed (exit {result.returncode}); see {self.logfile}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kit", type=Path, help="release kit folder (default: two levels above this script)")
    ap.add_argument("--game", type=Path, help="Windows build output with build\\{system,recomp,promotion}")
    ap.add_argument("--out", type=Path, required=True, help="folder that receives the APK")
    ap.add_argument("--tools", type=Path, required=True, help="where the Android toolchain is kept")
    ap.add_argument("--jdk", type=Path, help="existing JDK 17 (skips the download)")
    ap.add_argument("--gradle", type=Path, help="existing Gradle 9.1+ folder (skips the download)")
    ap.add_argument("--android-sdk", type=Path, help="existing Android SDK with the packages from kit.lock.json")
    ap.add_argument("--accept-android-licenses", action="store_true",
                    help="the user has accepted the Android SDK License (needed to install SDK packages)")
    ap.add_argument("--abis", default="arm64-v8a", help="comma-separated ABIs (arm64-v8a, x86_64)")
    ap.add_argument("--setup-only", action="store_true", help="only download and verify the toolchain")
    ap.add_argument("--progress", action="store_true")
    args = ap.parse_args()

    kit = (args.kit or PORT.parent).resolve()
    lock_path = PORT / "kit.lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))["android"]
    tools = args.tools.resolve()
    tools.mkdir(parents=True, exist_ok=True)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    logfile = out / "android-build.log"
    logfile.write_text(f"android build started {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")
    env = dict(os.environ)
    run = Runner(logfile, env)
    cache = tools / "downloads"
    progress = Progress(args.progress, 3 if args.setup_only else 5)

    progress.step("Getting Java and Gradle (first time only)")
    if args.jdk:
        jdk = args.jdk.resolve()
    else:
        jdk = tools / "jdk"
        if not (jdk / "bin/java.exe").is_file():
            unzip(fetch(lock["jdk"], cache, run.log), jdk)
    if not (jdk / "bin/java.exe").is_file():
        raise BuildError(f"JDK not found at {jdk}")
    if args.gradle:
        gradle_home = args.gradle.resolve()
    else:
        gradle_home = tools / "gradle"
        if not (gradle_home / "bin/gradle.bat").is_file():
            unzip(fetch(lock["gradle"], cache, run.log), gradle_home)
    gradle = gradle_home / "bin/gradle.bat"
    if not gradle.is_file():
        raise BuildError(f"Gradle not found at {gradle_home}")

    env.update({
        "JAVA_HOME": str(jdk),
        "GRADLE_USER_HOME": str(tools / "gradle-home"),
        "ANDROID_USER_HOME": str(tools / "android-home"),
        "PATH": os.pathsep.join([str(jdk / "bin"), env.get("PATH", "")]),
    })

    progress.step("Getting the Android SDK and NDK (first time only, large download)")
    sdk = (args.android_sdk or tools / "sdk").resolve()
    packages = lock["sdk_packages"]
    def installed(pkg: str) -> bool:
        return (sdk / pkg.replace(";", "/")).is_dir()
    missing = [p for p in packages if not installed(p)]
    if missing:
        if args.android_sdk:
            raise BuildError(f"the Android SDK at {sdk} is missing: {', '.join(missing)}")
        if not args.accept_android_licenses:
            raise BuildError("installing the Android SDK needs the Android SDK License to be accepted "
                             "(https://developer.android.com/studio/terms)")
        if not (sdk / "cmdline-tools/latest/bin").is_dir():
            unzip(fetch(lock["cmdline-tools"], cache, run.log), sdk / "cmdline-tools/latest")
        # cmdline-tools 23 turned sdkmanager into a shim for the newer "Android CLI",
        # which ignores --sdk_root and installs one package per call. Older tools keep
        # the classic sdkmanager, so prefer whichever binary this toolchain ships.
        cli = sdk / "cmdline-tools/latest/bin/android.exe"
        manager = sdk / "cmdline-tools/latest/bin/sdkmanager.bat"
        if cli.is_file():
            for pkg in missing:
                run(f"install {pkg}", [cli, f"--sdk={sdk}", "sdk", "install", pkg])
        else:
            run("accept Android SDK licenses", [manager, f"--sdk_root={sdk}", "--licenses"],
                stdin="y\n" * 40)
            run("install Android SDK packages", [manager, f"--sdk_root={sdk}", "--install", *missing],
                stdin="y\n" * 40)
        still = [p for p in packages if not installed(p)]
        if still:
            raise BuildError(f"the Android SDK packages did not install: {', '.join(still)}; "
                             f"see {logfile}")
    env.update({"ANDROID_HOME": str(sdk), "ANDROID_SDK_ROOT": str(sdk)})

    if args.setup_only:
        progress.step("Checking Gradle")
        run("gradle version", [gradle, "--version", "--no-daemon"])
        progress.finish()
        print(f"Android toolchain ready in {tools}", flush=True)
        return 0

    if not args.game:
        raise BuildError("pass --game (the Windows build folder)")
    game = args.game.resolve()
    build = game / "build"
    for sub in ("system", "recomp", "promotion"):
        if not (build / sub).is_dir():
            raise BuildError(f"{build / sub} is missing: build the Windows game first")

    # Build through a drive letter so no generated path hits the 260 character
    # limit (see DRIVE_LETTERS above). Everything the player sees keeps the real
    # path: only Gradle and CMake are pointed at the short spelling.
    try:
        real_root = Path(os.path.commonpath([str(kit), str(game)]))
    except ValueError:  # kit and game on different drives: nothing to shorten
        real_root = kit
    short, mapped = map_short_root(real_root)
    if mapped:
        atexit.register(unmap_drive, mapped)
        run.log(f"building through {short} -> {real_root}")

    def at(path: Path) -> Path:
        """*path* spelled under the (possibly remapped) build root."""
        try:
            return short / path.relative_to(real_root)
        except ValueError:
            return path

    project = at(game) / "android-project"

    progress.step("Preparing the Android project")
    try:
        binding = binding_from_build_json(game / "build.json")
    except ValueError as exc:
        raise BuildError(str(exc)) from exc
    # Native banks register only for this file. Gradle's CMake inherits the
    # environment; the copied project is also rewritten so a dropped variable
    # still binds the same cartridge.
    env["SXW_ROM_SHA1"] = binding["sha1"]
    shutil.copytree(PORT / "android", project, dirs_exist_ok=True)
    assets = project / "app/src/main/assets"
    toml_path = assets / "game.toml"
    toml_path.write_text(
        rewrite_game_toml(toml_path.read_text(encoding="utf-8"), sha1=binding["sha1"],
                          sha256=binding["sha256"], rom_size=binding["size"]),
        encoding="utf-8", newline="\n")
    (assets / "rom.sha1").write_text(binding["sha1"] + "\n", encoding="ascii", newline="\n")
    cmake_path = project / "app/src/main/cpp/CMakeLists.txt"
    cmake_text = cmake_path.read_text(encoding="utf-8")
    if CLEAN_ROM_SHA1 not in cmake_text:
        raise BuildError("Android CMakeLists.txt is missing the ROM SHA-1")
    cmake_path.write_text(cmake_text.replace(CLEAN_ROM_SHA1, binding["sha1"]),
                          encoding="utf-8", newline="\n")
    (project / "local.properties").write_text(f"sdk.dir={sdk.as_posix()}\n", encoding="utf-8")
    version = (PORT / "VERSION").read_text(encoding="utf-8").strip() if (PORT / "VERSION").is_file() else "0.0.0"
    major, minor, patch = (int(x) for x in (version.split(".") + ["0", "0"])[:3])
    # Forward slashes: CMake treats "\U" in a Windows path as an escape sequence.
    env.update({
        "SXW_FRAMEWORK_ROOT": at(kit / "src/ndsrecomp").as_posix(),
        "SXW_RECOMP_UI_ROOT": at(kit / "src/recomp-ui").as_posix(),
        "SXW_SYSTEM_BANKS": at(build / "system").as_posix(),
        "SXW_TITLE_BANKS": at(build / "recomp").as_posix(),
        "SXW_PROMOTION_BANKS": at(build / "promotion").as_posix(),
    })

    progress.step("Compiling the Android app (the longest step)")
    run("gradle assembleRelease", [
        gradle, "--no-daemon", "--console=plain", "-p", project, ":app:assembleRelease",
        f"-PsxwAbis={args.abis}", f"-PsxwVersionName={version}",
        f"-PsxwVersionCode={major * 10000 + minor * 100 + patch}"])
    apks = sorted((project / "app/build/outputs/apk/release").glob("*.apk"))
    if not apks:
        raise BuildError("Gradle finished but produced no APK")

    progress.step("Copying the APK")
    target = out / APK_NAME
    shutil.copy2(apks[0], target)
    progress.finish()
    print(f"APK ready: {target}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (BuildError, subprocess.CalledProcessError, OSError) as exc:
        print(f"@error {exc}", flush=True)
        print(f"android build error: {exc}", file=sys.stderr)
        raise SystemExit(1)
