#!/usr/bin/env python3
"""Build the native game from the player's own ROM.

This is the one build driver. The Windows launcher runs it on first start with
the toolchain bundled in ``kit\\``; developers run it directly with their own
toolchain (see docs/BUILDING.md). Nothing here reads anything but the ROM, and
nothing it writes is ever meant to be shared: the output contains code
translated from the game.

Steps: verify + unpack the ROM, translate ARM9/ARM7 code to C, generate the
FreeBIOS and firmware placeholder banks, generate the reviewed coverage banks,
then compile and link ``nds_runner.exe``.

With ``--progress`` every step prints one ``@progress <done> <total> <label>``
line on stdout; the launcher turns those into its progress bar. All tool
output goes to ``<out>/build.log``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from rom_identity import (
    RomRejected,
    inspect_header,
    load_identity,
    rewrite_game_toml,
)

PORT = Path(__file__).resolve().parents[1]
MARKER = ".sxw-build"
FIRMWARE_BANKS = (
    "fw_arm7_calibration_save", "fw_arm7_date_alarm_save",
    "fw_arm7_download_play_shutdown", "fw_arm7_early", "fw_arm7_intermediate",
    "fw_arm7_irq_ready", "fw_arm7_menu", "fw_arm7_main_menu_controls",
    "fw_arm7_pictochat_room_a", "fw_arm7_profile_save", "fw_arm7_shared_ready",
    "fw_arm7_shutdown", "fw_arm7_system_options_save", "fw_arm9_calibration_save",
    "fw_arm9_date_alarm_save", "fw_arm9_download_play_shutdown", "fw_arm9_early",
    "fw_arm9_main_menu_controls", "fw_arm9_menu", "fw_arm9_pictochat_room_a",
    "fw_arm9_profile_save", "fw_arm9_shutdown", "fw_arm9_system_options_save",
)
EXE = ".exe" if os.name == "nt" else ""


class BuildError(Exception):
    pass


class Progress:
    def __init__(self, enabled: bool, total: int) -> None:
        self.enabled, self.total, self.done = enabled, total, 0

    def step(self, label: str) -> None:
        if self.enabled:
            print(f"@progress {self.done} {self.total} {label}", flush=True)
        else:
            print(f"[{self.done + 1}/{self.total}] {label}", flush=True)
        self.done += 1

    def finish(self) -> None:
        if self.enabled:
            print(f"@progress {self.total} {self.total} Done", flush=True)


def need_file(path: Path, what: str) -> Path:
    path = path.resolve()
    if not path.is_file():
        raise BuildError(f"{what} not found: {path}")
    return path


def find_tool(explicit: Path | None, kit_rel: str, name: str, kit: Path | None) -> Path:
    if explicit:
        return need_file(explicit, name)
    if kit and (kit / kit_rel).is_file():
        return (kit / kit_rel).resolve()
    found = shutil.which(name)
    if not found:
        raise BuildError(f"{name} not found: pass its path or add it to PATH")
    return Path(found).resolve()


def claim_dir(directory: Path) -> None:
    """Only ever write into a directory this driver created."""
    if directory.is_symlink():
        raise BuildError(f"output must not be a symlink: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / MARKER
    if marker.exists():
        return
    if any(p.name not in ("build.log",) for p in directory.iterdir()):
        raise BuildError(f"refusing to write into a non-empty folder this tool did not create: {directory}")
    marker.write_text("sxw build output; contains code translated from the game. Do not share.\n",
                      encoding="ascii")


class Runner:
    def __init__(self, log: Path, env: dict[str, str]) -> None:
        self.log, self.env = log, env

    def __call__(self, label: str, command: list) -> None:
        with self.log.open("a", encoding="utf-8", errors="replace") as out:
            out.write(f"\n==== {label}\n$ {' '.join(str(c) for c in command)}\n")
            out.flush()
            started = time.monotonic()
            result = subprocess.run([str(c) for c in command], stdout=out, stderr=subprocess.STDOUT,
                                    env=self.env, check=False,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out.write(f"==== {label}: exit {result.returncode} in {time.monotonic() - started:.1f}s\n")
        if result.returncode:
            rejected = self._rejected_rom()
            if rejected:
                raise BuildError(rejected)
            raise BuildError(f"{label} failed (exit {result.returncode}); see {self.log}")

    def _rejected_rom(self) -> str | None:
        text = self.log.read_text(encoding="utf-8", errors="replace")
        found = None
        for line in text.splitlines():
            if line.startswith("SXW_REJECT "):
                found = line[len("SXW_REJECT "):].strip()
        return found or None


def emit_bank(run: Runner, recompiler: Path, config: Path, binary: Path, destination: Path,
              bank: str, shards: int | None = None) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    dispatch = destination / f"{bank}_dispatch.c"
    dispatch.unlink(missing_ok=True)
    command = [recompiler, "--config", config, "--bin", binary, "--out", destination, "--bank", bank]
    if shards:
        command += ["--shards", str(shards)]
    run(f"bank {bank}", command)
    if not dispatch.is_file() or dispatch.stat().st_size == 0:
        raise BuildError(f"recompiler did not create {dispatch}")


def firmware_placeholders(directory: Path) -> list[tuple[Path, Path, str]]:
    directory.mkdir(parents=True, exist_ok=True)
    result = []
    for name in FIRMWARE_BANKS:
        arm9 = "arm9" in name
        cpu, isa = ("arm9", "armv5te") if arm9 else ("arm7", "armv4t")
        size, load, entry = ((0x408000, 0x01FF8000, 0x021F0000) if arm9
                             else (0x010000, 0x03800000, 0x0380F800))
        data = bytes(size)
        binary, config = directory / f"{name}.bin", directory / f"{name}.toml"
        binary.write_bytes(data)
        config.write_text(
            f'# Zero-row firmware placeholder; execution stays in the interpreter.\n'
            f'[program]\nname = "placeholder {name}"\nid = "{name}"\n'
            f'cpu = "{cpu}"\nisa = "{isa}"\nload_address = 0x{load:08X}\n'
            f'size = 0x{size:08X}\nentry_pc = 0x{entry:08X}\n\n'
            f'[identity]\nsha1 = "{hashlib.sha1(data).hexdigest()}"\n\n'
            f'[[exclude_func]]\naddr = 0x{entry:08X}\n'
            f'reason = "placeholder: keep dispatch empty"\n',
            encoding="utf-8", newline="\n")
        result.append((config, binary, name))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rom", type=Path, required=True,
                        help="your TLTJ revision 0 dump, or that dump with a text and graphics patch")
    parser.add_argument("--out", type=Path, required=True, help="output folder (the launcher uses game\\)")
    parser.add_argument("--kit", type=Path, help="bundled toolchain folder (release builds)")
    parser.add_argument("--framework", type=Path, help="ndsrecomp source (default: <kit>/src/ndsrecomp)")
    parser.add_argument("--ui", type=Path, help="recomp-ui source (default: <kit>/src/recomp-ui)")
    parser.add_argument("--recompiler", type=Path, help="prebuilt nds_recompile (default: <kit>/bin, else built)")
    parser.add_argument("--cmake", type=Path)
    parser.add_argument("--ninja", type=Path)
    parser.add_argument("--llvm-bin", type=Path, help="llvm-mingw bin folder")
    parser.add_argument("--sdl3-root", type=Path, default=os.environ.get("SDL3_ROOT"),
                        help="SDL3 prefix containing lib/cmake/SDL3 and bin/SDL3.dll")
    parser.add_argument("--jobs", type=int, default=max(1, os.cpu_count() or 1))
    parser.add_argument("--software-3d", action="store_true", help="build without the OpenGL compute renderer")
    parser.add_argument("--progress", action="store_true", help="print @progress lines for the launcher")
    args = parser.parse_args()

    kit = args.kit.resolve() if args.kit else None
    if sys.platform != "win32":
        raise BuildError("this driver currently targets Windows only")
    framework = (args.framework or (kit / "src/ndsrecomp" if kit else None))
    ui = (args.ui or (kit / "src/recomp-ui" if kit else None))
    if framework is None or ui is None:
        raise BuildError("pass --kit, or both --framework and --ui")
    framework, ui = framework.resolve(), ui.resolve()
    need_file(framework / "runner/CMakeLists.txt", "ndsrecomp runner source")
    need_file(framework / "third_party/freebios/drastic_bios_arm9.bin", "FreeBIOS ARM9 image")
    if not (ui / "src").is_dir():
        raise BuildError(f"recomp-ui source not found: {ui}")

    cmake = find_tool(args.cmake, "cmake/bin/cmake.exe", "cmake", kit)
    ninja = find_tool(args.ninja, "ninja/ninja.exe", "ninja", kit)
    if args.llvm_bin:
        llvm = args.llvm_bin.resolve()
    elif kit and (kit / "llvm-mingw/bin").is_dir():
        llvm = (kit / "llvm-mingw/bin").resolve()
    else:
        found = shutil.which("x86_64-w64-mingw32-clang")
        if not found:
            raise BuildError("llvm-mingw not found: pass --llvm-bin")
        llvm = Path(found).resolve().parent
    cc = need_file(llvm / f"x86_64-w64-mingw32-clang{EXE}", "llvm-mingw C compiler")
    cxx = need_file(llvm / f"x86_64-w64-mingw32-clang++{EXE}", "llvm-mingw C++ compiler")
    rc = need_file(llvm / f"llvm-rc{EXE}", "llvm resource compiler")
    sdl = args.sdl3_root or (kit / "sdl3" if kit else None)
    if not sdl:
        raise BuildError("SDL3 not found: pass --sdl3-root or set SDL3_ROOT")
    sdl = Path(sdl).resolve()
    need_file(sdl / "lib/cmake/SDL3/SDL3Config.cmake", "SDL3 CMake package")
    sdl_dll = need_file(sdl / "bin/SDL3.dll", "SDL3.dll")

    rom = need_file(args.rom, "ROM")
    try:
        with rom.open("rb") as handle:
            inspect_header(handle.read(0x200), rom.stat().st_size)
    except RomRejected as exc:
        raise BuildError(str(exc)) from exc

    out = args.out.absolute()
    claim_dir(out)
    out = out.resolve()
    build = out / "build"
    inputs, banks, system = build / "inputs", build / "recomp", build / "system"
    promotion, runner_dir = build / "promotion", build / "runner"
    log = out / "build.log"
    log.write_text(f"sxw build started {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")

    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(llvm), str(ninja.parent), str(cmake.parent), env.get("PATH", "")])
    run = Runner(log, env)
    common = ["-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release", f"-DCMAKE_MAKE_PROGRAM={ninja.as_posix()}",
              f"-DCMAKE_C_COMPILER={cc.as_posix()}", f"-DCMAKE_CXX_COMPILER={cxx.as_posix()}",
              f"-DCMAKE_RC_COMPILER={rc.as_posix()}", "-DNDSRECOMP_COMPILER_CACHE=OFF"]
    toml_hpp = framework / "recompiler/third_party/toml.hpp"
    if toml_hpp.is_file():  # bundled in the kit so the first start never needs the network
        common.append(f"-DNDSRECOMP_TOMLPP_HEADER={toml_hpp.as_posix()}")

    prebuilt = args.recompiler or (kit / f"bin/nds_recompile{EXE}" if kit else None)
    use_prebuilt = bool(prebuilt and Path(prebuilt).is_file())
    progress = Progress(args.progress, 8 + (0 if use_prebuilt else 1))
    started = time.monotonic()

    progress.step("Checking and unpacking your ROM")
    run("prepare", [sys.executable, PORT / "tools/prepare_sxw.py", "--rom", rom, "--out", inputs])
    try:
        identity = load_identity(inputs / "rom-identity.json")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise BuildError(f"ROM identity was not written: {exc}") from exc
    rom_sha1 = identity["sha1"]
    if identity["variant"] == "data-patch":
        print(
            "Accepted a translation patch of Super Xros Wars Red (Japan, TLTJ, revision 0). "
            f"File SHA-1 {rom_sha1}. The game programs match the supported dump.",
            flush=True,
        )
    if use_prebuilt:
        recompiler = need_file(Path(prebuilt), "nds_recompile")
    else:
        progress.step("Building the recompiler")
        rb = build / "recompiler"
        run("configure recompiler", [cmake, "-S", framework / "recompiler", "-B", rb, *common])
        run("build recompiler", [cmake, "--build", rb, "--target", "nds_recompile", "--parallel", str(args.jobs)])
        recompiler = need_file(rb / f"nds_recompile{EXE}", "built recompiler")

    progress.step("Translating ARM9 game code")
    emit_bank(run, recompiler, inputs / "arm9.toml", inputs / "arm9.bin", banks, "sxw_arm9", 8)
    progress.step("Translating ARM7 game code")
    emit_bank(run, recompiler, inputs / "arm7.toml", inputs / "arm7.bin", banks, "sxw_arm7", 4)

    progress.step("Generating BIOS and firmware support")
    # No BIOS dump is needed: the runner boots with the bundled FreeBIOS
    # (--freebios). The retail-BIOS slots are filled from the same FreeBIOS
    # images so the link is complete; they are never selected at run time.
    for cpu in (9, 7):
        image = framework / f"third_party/freebios/drastic_bios_arm{cpu}.bin"
        config = framework / f"bios/freebios{cpu}.toml"
        emit_bank(run, recompiler, config, image, system, f"arm{cpu}_bios")
        emit_bank(run, recompiler, config, image, system, f"freebios_arm{cpu}")
    for config, binary, name in firmware_placeholders(build / "fw-placeholder"):
        emit_bank(run, recompiler, config, binary, system, name)

    progress.step("Generating extra native code from reviewed coverage")
    if promotion.exists():
        shutil.rmtree(promotion)
    run("promote", [sys.executable, PORT / "tools/promote_coverage.py", "--root", build,
                    "--inputs", inputs, "--out", promotion, "--framework", framework,
                    "--recompiler", recompiler])
    run("check promotion", [sys.executable, PORT / "tools/promote_coverage.py", "--root", build,
                            "--out", promotion, "--check"])

    progress.step("Configuring the native build")
    run("configure runner", [
        cmake, "-S", framework / "runner", "-B", runner_dir, *common,
        "-DNDS_SDL_BACKEND=SDL3", f"-DSDL3_DIR={(sdl / 'lib/cmake/SDL3').as_posix()}",
        f"-DCMAKE_PREFIX_PATH={sdl.as_posix()}", f"-DNDS_GENERATED_DIR={system.as_posix()}",
        # The runner registers these banks only for this file's SHA-1. The banks
        # themselves were built from the retail programs, which a data patch keeps.
        f"-DNDS_TITLE_BANK_DIR={banks.as_posix()}", f"-DNDS_TITLE_ROM_SHA1={rom_sha1}",
        f"-DNDS_TITLE_BANK_DIRS={promotion.as_posix()}", f"-DNDS_TITLE_ROM_SHA1S={rom_sha1}",
        f"-DNDS_RECOMP_UI_ROOT={ui.as_posix()}",
        f"-DNDS_ENABLE_COMPUTE_RENDERER={'OFF' if args.software_3d else 'ON'}"])

    progress.step("Compiling the game (the longest step)")
    run("build runner", [cmake, "--build", runner_dir, "--target", "nds_runner", "--parallel", str(args.jobs)])

    progress.step("Installing")
    exe = need_file(runner_dir / f"nds_runner{EXE}", "built runner")
    shutil.copy2(exe, out / exe.name)
    for dll in (sdl_dll, llvm / "libc++.dll", llvm / "libunwind.dll"):
        shutil.copy2(need_file(dll, dll.name), out / dll.name)
    game_toml = rewrite_game_toml(
        (PORT / "game.toml").read_text(encoding="utf-8"),
        sha1=rom_sha1, sha256=identity["sha256"], rom_size=identity["size"])
    (out / "game.toml").write_text(game_toml, encoding="utf-8", newline="\n")
    (out / "bios").mkdir(exist_ok=True)
    stamp = {
        "rom_sha1": rom_sha1,
        "rom_sha256": identity["sha256"],
        "rom_size": identity["size"],
        "base_rom_sha1": identity["base_rom_sha1"],
        "rom_variant": identity["variant"],
        "port_version": (PORT / "VERSION").read_text(encoding="utf-8").strip()
        if (PORT / "VERSION").is_file() else "dev",
        "built": time.strftime("%Y-%m-%d %H:%M:%S"),
        "seconds": round(time.monotonic() - started, 1),
    }
    (out / "build.json").write_text(json.dumps(stamp, indent=2) + "\n", encoding="utf-8")
    progress.finish()
    print(f"Build finished in {stamp['seconds']:.0f} s: {out / exe.name}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BuildError as exc:
        print(f"@error {exc}", flush=True)
        print(f"build error: {exc}", file=sys.stderr)
        raise SystemExit(1)
