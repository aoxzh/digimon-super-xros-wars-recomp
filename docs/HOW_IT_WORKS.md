# How it works

## Static recompilation in one page

A Nintendo DS has two ARM CPUs. The **ARM9** (ARMv5TE) runs the game. The **ARM7** (ARMv4T) handles sound, touch, the real-time clock and Wi-Fi. An emulator decodes and runs their instructions one at a time while the game is running. This port does that work **ahead of time** instead:

1. **Prepare.** [`tools/prepare_sxw.py`](../tools/prepare_sxw.py) checks that the file is a valid Nintendo DS cartridge of Super Xros Wars Red (Japan, `TLTJ`, revision 0, internal title `DXWTWILIGHT_`) and that its ARM9 program, ARM7 program and overlays match the clean dump. A translation patch may change the full-file SHA-1 and the file size; it may not change those programs. The tool then decompresses the ARM9 program (1,145,912 bytes, loaded at `0x02000000`) and extracts the ARM7 program and the six ARM9 overlays.
2. **Find and translate.** The [ndsrecomp](https://github.com/mstan/ndsrecomp) recompiler walks the code from its entry points and turns each function into a C function. Recompiling the main images leaves no unsupported instructions.
3. **Promote reviewed coverage.** Static analysis cannot find every function, for example code reached only through function pointers. [`tools/promote_coverage.py`](../tools/promote_coverage.py) adds three more banks from addresses that were seen executing during real play:
   - one ARM9 bank with 10,954 reviewed entry points (about 18,000 functions in total)
   - two banks for the ARM7 code the game copies into other memory at run time

   The address lists in [`config/`](../config) contain addresses only, never game bytes, and are pinned by SHA-256 in [`config/promotion.json`](../config/promotion.json).
4. **Link.** clang compiles the generated C with the framework's DS runtime, and the result is `nds_runner.exe`. The runtime provides the memory map, both 2D engines, a melonDS-derived 3D renderer (software or OpenGL compute), the sound mixer, DMA, timers, IPC, the 64 KiB EEPROM cartridge save and an SDL3 front end with the settings menu.

## Safety net: guarded native code and the interpreter

Every translated function keeps a copy of the bytes it was built from. Before native code runs at an address, the runtime checks that the same bytes are still in memory. If they are not, for example because the game loaded different code there, execution falls back to a bounded interpreter (the "Tier-3" path). The program never runs native code that does not match the bytes in memory.

On the tested route from a new game to the first save, about **2%** of executed ARM9 instructions take the interpreter path. For ARM7 it is about **0.0006%**.

## Why the overlays are not native yet

DS games load *overlays*, swappable code modules, into fixed memory slots. This game has six. Measurements on the tested route found:

- The `0x021F3D20` slot holds overlay 0 byte-for-byte, but none of its code ever executed.
- The `0x0221BF80` slot executes 392 distinct addresses. However, the game's loader rewrites the first 8,128 bytes of that slot with code that is not in the ROM in any form. We checked raw data, decompressed data and all NitroFS files.

Native code generated from the ROM's overlay images would therefore never match its guard and would never run. [`tools/promote_coverage.py`](../tools/promote_coverage.py) refuses to build overlay banks until a measurement shows matching bytes at executing addresses. A likely next step is to compile the code the loader produces, using captured run-time pages with byte guards, instead of the ROM images.

## No BIOS dump

The runner boots with **FreeBIOS**, an open BIOS reimplementation that ships in the framework (BSD-2-Clause). It also uses a generated firmware image and a direct cartridge boot. We compared a FreeBIOS run with a real-BIOS run, using the same save and the same inputs, through loading the save, the field, movement and the menus. The frames were identical at every checkpoint.

## First-start build (release)

The launcher (`launcher/launcher.c`, plain Win32) runs these steps:

1. If `game\build.json` matches the kit version, it starts the game right away.
2. Otherwise it asks for the ROM and copies it to `rom\SXW.nds`.
3. It runs `kit\python\python.exe kit\port\tools\build_game.py --kit kit --progress`. The progress window reads the `@progress` lines that the script prints.
4. The build uses the prebuilt `kit\bin\nds_recompile.exe` and the bundled clang, CMake, Ninja and SDL3. It needs no network access. It is fast because the recompiler is prebuilt and the compile runs on all CPU cores.
5. When the build finishes, it starts `game\nds_runner.exe`, keeping saves and settings in `save\`.
