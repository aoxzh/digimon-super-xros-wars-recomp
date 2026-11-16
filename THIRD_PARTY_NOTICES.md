# Third-party notices

This project is a thin layer on top of other people's work. This file lists
what the repository and the Windows release contain, and under which license.
It is an attribution record, not legal advice.

## Never distributed

The game ROM, Nintendo DS BIOS dumps and DS firmware images are copyrighted
data. They are not in this repository and not in any release. The launcher
reads your own ROM on your own PC; the game code it produces (`game\`) stays
there and must not be shared.

No BIOS dump is needed: the game runs on **FreeBIOS**, an open reimplementation
of the DS BIOS that ships inside the framework.

## Release contents

| Component | Version | License | Where in the release |
| --- | --- | --- | --- |
| This project (launcher, build tools, config, docs) | see `VERSION` | MIT (`LICENSE`) | launcher exe, `kit/port/` |
| [ndsrecomp](https://github.com/mstan/ndsrecomp) framework | commit `3a57236`, plus `patches/ndsrecomp.patch` | Split: PolyForm Noncommercial 1.0.0 for project-owned code; MIT for `runner/src/` (except `melonds_compute/` and `frontend.cpp`), `recompiler/armv4t/`, `recompiler/support/`; GPL-3.0-or-later for melonDS-derived parts and `runner/src/frontend.cpp` | `kit/src/ndsrecomp/` (source), `kit/bin/nds_recompile.exe` (built from it) |
| [recomp-ui](https://github.com/mstan/recomp-ui) | commit `41c88ff` | MIT | `kit/src/recomp-ui/` |
| [arm-recomp-core](https://github.com/mstan/arm-recomp-core) | framework submodule | MIT | inside `kit/src/ndsrecomp/external/` |
| [FreeBIOS](https://github.com/mstan/freebios) | framework submodule | BSD-2-Clause | inside `kit/src/ndsrecomp/third_party/` |
| [melonDS](https://melonds.kuribo64.net/) GPU3D and related code (vendored in ndsrecomp) | 1.0rc | GPL-3.0-or-later | inside `kit/src/ndsrecomp/` |
| [toml++](https://github.com/marzer/tomlplusplus) | 3.4.0 | MIT | `kit/src/ndsrecomp/recompiler/third_party/toml.hpp` |
| [llvm-mingw](https://github.com/mstorsjo/llvm-mingw) (clang, lld, mingw-w64) | 20261020, x86_64 only | Apache-2.0 WITH LLVM-exception; mingw-w64 runtime: ZPL / public domain / MIT | `kit/llvm-mingw/` |
| [CMake](https://cmake.org/) | 4.4.4 | BSD-3-Clause | `kit/cmake/` |
| [Ninja](https://ninja-build.org/) | 1.13.2 | Apache-2.0 | `kit/ninja/` |
| [SDL3](https://libsdl.org/) | 3.4.18 | zlib | `kit/sdl3/` |
| [CPython](https://www.python.org/) via [python-build-standalone](https://github.com/astral-sh/python-build-standalone) | 3.12.16 | PSF License (plus bundled library licenses) | `kit/python/` |
| [ndspy](https://github.com/RoadrunnerWMC/ndspy) | 4.2.0 | GPL-3.0 | `kit/python/Lib/site-packages/` |

### Downloaded on demand for the Android build (not in the release)

`Build Android APK` downloads these from their official sources into `android-tools\`, checks them against `kit.lock.json`, and uses them only on your PC: [Eclipse Temurin](https://adoptium.net/) JDK 17 (GPL-2.0 with Classpath Exception), [Gradle](https://gradle.org/) 9.1.0 (Apache-2.0), and the Android SDK command-line tools, platform, build-tools, NDK and CMake, which are covered by the [Android SDK License Agreement](https://developer.android.com/studio/terms) that you accept at that point. Gradle also fetches the Android Gradle Plugin and AndroidX libraries (Apache-2.0) from Google's Maven repository.

License texts are in the release's `licenses/` folder; the framework and UI
sources carry their own.

### What the license split means for you

* The framework's project-owned code is **PolyForm Noncommercial**, so this
  whole port is for **noncommercial use only**.
* The `nds_runner.exe` you build links GPL-3.0 parts, so it is a
  GPL-3.0-or-later combined work. Its complete source is in `kit/src/`.
* `patches/ndsrecomp.patch` changes framework files and stays under the license
  of each file it touches.

## Thanks

The ndsrecomp, recomp-ui, arm-recomp-core and FreeBIOS projects (Matthew
Stanley and contributors); melonDS (Arisotura and contributors); GBATEK
(Martin Korth); ds-decomp and ndspy for DS file-format knowledge; and
[Egg of Time](https://github.com/power-pudu/egg-of-time), whose
"bring your own ROM, build on first start" release model this project follows.
