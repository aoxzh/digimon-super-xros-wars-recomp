# Building

There are two ways to build:

- **Players:** use the release zip. The launcher does everything (see the [README](../README.md)).
- **Developers:** build from this repository, as below. You can also produce the release zip yourself.

Windows x64 is the only supported host for now.

## Requirements

| Tool | Tested version |
| --- | --- |
| Python | 3.11 or newer, with `pip install -r requirements.txt` (ndspy) |
| [llvm-mingw](https://github.com/mstorsjo/llvm-mingw/releases) (UCRT, x86_64) | 20261020 |
| [CMake](https://cmake.org/download/) | 4.4.4 |
| [Ninja](https://github.com/ninja-build/ninja/releases) | 1.13.2 |
| [SDL3](https://github.com/libsdl-org/SDL/releases) mingw devel package | 3.4.18 |
| git | any recent version |

And your own ROM: the clean `TLTJ` revision 0 dump, or that dump with a text and graphics translation patch (see the README). The build is tied to the file you pass.

## 1. Get the framework source

The port builds on [ndsrecomp](https://github.com/mstan/ndsrecomp) and [recomp-ui](https://github.com/mstan/recomp-ui) at the commits pinned in [`framework.lock.json`](../framework.lock.json), plus [`patches/ndsrecomp.patch`](../patches/ndsrecomp.patch):

```bash
git clone https://github.com/mstan/ndsrecomp.git external/ndsrecomp
git -C external/ndsrecomp checkout 3a57236bb23d25dcb4caad7d58d733311062ff5e
git -C external/ndsrecomp submodule update --init
git -C external/ndsrecomp apply --whitespace=nowarn ../../patches/ndsrecomp.patch
git clone https://github.com/mstan/recomp-ui.git external/recomp-ui
git -C external/recomp-ui checkout 41c88ffea852b970af8d50312620b17404e455ad
```

## 2. Build the game

```bash
python tools/build_game.py --rom path/to/your.nds --out game --framework external/ndsrecomp --ui external/recomp-ui --llvm-bin C:/llvm-mingw/bin --cmake C:/cmake/bin/cmake.exe --ninja C:/ninja/ninja.exe --sdl3-root C:/SDL3/x86_64-w64-mingw32
```

Leave out any tool option for a tool that is on `PATH`. The output is `game\nds_runner.exe`. Do not commit or share it; `.gitignore` already excludes it.

## 3. Run

```bash
game/nds_runner.exe game/bios --interactive --freebios --rom path/to/your.nds --generated-firmware --boot direct --rtc-host --config game/game.toml --save-path save/SXW.sav
```

## 4. Build the Android APK (optional)

[`tools/build_android.py`](../tools/build_android.py) turns the Windows build into an APK, reusing `game\build\{system,recomp,promotion}`. It expects the framework laid out like the release kit (`kit\src\ndsrecomp`, `kit\src\recomp-ui`) and downloads anything missing:

```bash
python tools/build_android.py --kit kit --game game --out android --tools android-tools --android-sdk C:/Android/Sdk --accept-android-licenses
```

`--jdk` and `--gradle` reuse installed copies instead of downloading them. Versions and SHA-256 of the JDK, Gradle and the Android SDK packages are pinned in [`kit.lock.json`](../kit.lock.json) under `android`. The APK is written to `android\DigimonSuperXrosWarsRecomp.apk`; the full Gradle log is `android\android-build.log`. It contains the game, so do not share it. `--setup-only` downloads and verifies the toolchain without building, and `--abis arm64-v8a,x86_64` changes the target ABIs.

The build runs through a temporary `subst` drive (highest free letter, Z first) because Ninja 1.10 in the SDK's CMake cannot handle paths longer than 260 characters; keep `--tools` and the kit on the same drive.

## Making the release zip

[`scripts/make_kit.py`](../scripts/make_kit.py) assembles exactly what players download. The pieces are the launcher, a trimmed toolchain in `kit\`, the pinned and patched framework source, a prebuilt `nds_recompile.exe`, the Android project with `Build Android APK.cmd`, and license texts.

```bash
python scripts/make_kit.py --download
```

`--download` fetches every toolchain archive listed in [`kit.lock.json`](../kit.lock.json) and checks its SHA-256. You can use local copies instead with `--python-dir`, `--llvm-mingw-dir`, `--cmake-dir`, `--ninja-dir`, `--sdl3-dir`, `--framework-repo` and `--ui-repo`. The zip never contains anything built from a ROM, and the script refuses to package `.nds`, `.sav` or BIOS files.

Pushing a `v*` tag runs the same script in [GitHub Actions](../.github/workflows/release.yml) and attaches the zip and its `.sha256` to a release.

## Tests

```bash
python -m unittest discover -s tests -v
```

These tests need no ROM. They check the configuration, the lock files and the seed hashes, and they check that no game data or private file paths are in the tree.
