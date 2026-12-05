#!/usr/bin/env python3
"""Assemble the Windows release folder and zip.

The result contains no game data at all: a launcher, the bundled toolchain
(``kit\\``) and the source the game is built from. The player's ROM is only
ever read on the player's machine, by the launcher, on first start.

    release/
      Digimon Super Xros Wars Recomp.exe
      README.txt
      licenses/
      kit/
        python/      CPython (python-build-standalone) + ndspy
        llvm-mingw/  clang/lld for x86_64 Windows (other targets removed)
        cmake/ ninja/ sdl3/
        bin/nds_recompile.exe   prebuilt from the bundled source
        src/ndsrecomp/          pinned framework source + patches/ndsrecomp.patch
        src/recomp-ui/
        port/                   this repository's build tools and config

Toolchain archives come from ``kit.lock.json`` (URL + SHA-256, verified) with
``--download``, or from local folders with the ``--*-dir`` options. Framework
sources come from the commits in ``framework.lock.json``.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

REPO = Path(__file__).resolve().parents[1]
APP = "Digimon Super Xros Wars Recomp"
ZIP_NAME = "DigimonSuperXrosWarsRecomp-win64"


def log(msg: str) -> None:
    print(f"[kit] {msg}", flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(entry: dict, cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    name = entry.get("file") or entry["url"].rsplit("/", 1)[-1].replace("%2B", "+")
    dest = cache / name
    if not dest.exists() or sha256(dest) != entry["sha256"]:
        log(f"download {entry['url']}")
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            with urllib.request.urlopen(entry["url"]) as r, tmp.open("wb") as f:
                shutil.copyfileobj(r, f)
        except OSError:
            # Some networks break Python's TLS stack; curl ships with Windows 10+.
            subprocess.run(["curl", "-fL", "--retry", "3", "-o", str(tmp), entry["url"]], check=True)
        tmp.replace(dest)
    actual = sha256(dest)
    if actual != entry["sha256"]:
        raise SystemExit(f"SHA-256 mismatch for {name}: {actual} != {entry['sha256']}")
    return dest


def extract(archive: Path, dest: Path, strip: int = 1) -> None:
    """Extract, dropping `strip` leading path components."""
    dest.mkdir(parents=True, exist_ok=True)
    def target(name: str) -> Path | None:
        parts = Path(name).parts[strip:]
        return dest.joinpath(*parts) if parts else None
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                t = target(info.filename)
                if t is None:
                    continue
                if info.is_dir():
                    t.mkdir(parents=True, exist_ok=True)
                else:
                    t.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(info) as src, t.open("wb") as out:
                        shutil.copyfileobj(src, out)
    else:
        with tarfile.open(archive) as tar:
            for member in tar.getmembers():
                t = target(member.name)
                if t is None:
                    continue
                if member.isdir():
                    t.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    t.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as src, t.open("wb") as out:
                        shutil.copyfileobj(src, out)


def copytree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, dirs_exist_ok=True)


def remove(root: Path, *names: str) -> None:
    for name in names:
        for p in root.glob(name):
            shutil.rmtree(p) if p.is_dir() else p.unlink()


def trim_llvm(root: Path) -> None:
    remove(root, "python", "share", "busybox", "aarch64-w64-mingw32", "armv7-w64-mingw32",
           "i686-w64-mingw32", "arm64ec-w64-mingw32")
    bin_ = root / "bin"
    for p in list(bin_.iterdir()):
        n = p.name.lower()
        other_target = (n.startswith(("aarch64-", "armv7-", "i686-", "arm64ec-")))
        unneeded = n.startswith(("lldb", "liblldb", "libpython", "clangd", "clang-tidy",
                                 "clang-format", "clang-doc", "clang-include", "clang-query",
                                 "clang-move", "clang-change", "clang-apply", "clang-reorder",
                                 "clang-pseudo", "find-all-symbols", "modularize", "pp-trace",
                                 "run-clang-tidy", "llvm-cov", "llvm-profdata"))
        if other_target or unneeded:
            shutil.rmtree(p) if p.is_dir() else p.unlink()


def trim_cmake(root: Path) -> None:
    remove(root, "doc", "man", "bin/cmake-gui.exe", "bin/cmcldeps.exe", "share/cmake-*/Help",
           "share/vim", "share/emacs", "share/bash-completion", "share/aclocal")


def trim_python(root: Path) -> None:
    remove(root, "tcl", "include", "libs", "Scripts", "Lib/test", "Lib/idlelib", "Lib/tkinter",
           "Lib/turtledemo", "Lib/ensurepip", "Lib/lib2to3", "DLLs/_tkinter.pyd", "DLLs/tcl*.dll",
           "DLLs/tk*.dll", "Lib/**/__pycache__")


def export_git(repo: str, commit: str, dest: Path, cache: Path) -> None:
    """Export `commit` of `repo` (local path or URL) plus its submodules."""
    local = Path(repo)
    if not local.exists():
        local = cache / Path(repo.rstrip("/")).stem
        if not local.exists():
            log(f"clone {repo}")
            subprocess.run(["git", "clone", "--filter=blob:none", "--no-checkout", repo, str(local)], check=True)
        else:
            subprocess.run(["git", "-C", str(local), "fetch", "--quiet", "origin"], check=True)
    dest.mkdir(parents=True, exist_ok=True)
    data = subprocess.run(["git", "-C", str(local), "archive", "--format=tar", commit],
                          check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")
    tree = subprocess.run(["git", "-C", str(local), "ls-tree", "-r", commit],
                          check=True, capture_output=True, text=True).stdout
    urls = {}
    gitmodules = subprocess.run(["git", "-C", str(local), "show", f"{commit}:.gitmodules"],
                                capture_output=True, text=True)
    if gitmodules.returncode == 0:
        current = None
        for raw in gitmodules.stdout.splitlines():
            line = raw.strip()
            if line.startswith("path"):
                current = line.split("=", 1)[1].strip()
            elif line.startswith("url") and current:
                urls[current] = line.split("=", 1)[1].strip()
    for line in tree.splitlines():
        meta, path = line.split("\t", 1)
        mode, kind, sub_commit = meta.split()
        if kind != "commit":
            continue
        sub = local / path
        # A checked-out submodule is used as is; otherwise clone it by URL.
        source = str(sub) if (sub / ".git").exists() else urls.get(path)
        if not source:
            raise SystemExit(f"no URL for submodule {path} in {repo}")
        export_git(source, sub_commit, dest / path, cache)


def run(cmd: list, env: dict | None = None, cwd: Path | None = None) -> None:
    subprocess.run([str(c) for c in cmd], check=True, env=env, cwd=cwd)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=REPO / "dist")
    ap.add_argument("--cache", type=Path, default=REPO / ".kit-cache")
    ap.add_argument("--download", action="store_true", help="fetch toolchains listed in kit.lock.json")
    ap.add_argument("--python-dir", type=Path, help="local python-build-standalone install")
    ap.add_argument("--llvm-mingw-dir", type=Path)
    ap.add_argument("--cmake-dir", type=Path)
    ap.add_argument("--ninja-dir", type=Path, help="folder containing ninja.exe")
    ap.add_argument("--sdl3-dir", type=Path, help="SDL3 mingw devel root (contains x86_64-w64-mingw32/)")
    ap.add_argument("--ndspy-wheel", type=Path)
    ap.add_argument("--framework-repo", help="ndsrecomp git repo (path or URL); default from framework.lock.json")
    ap.add_argument("--ui-repo", help="recomp-ui git repo (path or URL)")
    ap.add_argument("--tomlpp", type=Path, help="local toml.hpp (else downloaded and verified)")
    ap.add_argument("--no-zip", action="store_true")
    args = ap.parse_args()

    kit_lock = json.loads((REPO / "kit.lock.json").read_text(encoding="utf-8"))
    fw_lock = json.loads((REPO / "framework.lock.json").read_text(encoding="utf-8"))
    version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    release = args.out.resolve() / "release"
    if release.exists():
        shutil.rmtree(release)
    kit = release / "kit"
    kit.mkdir(parents=True)
    lic = release / "licenses"
    lic.mkdir()
    cache = args.cache.resolve()

    def source(name: str, local: Path | None) -> Path | None:
        if local:
            return local.resolve()
        if not args.download:
            raise SystemExit(f"--{name}-dir not given and --download not set")
        return None

    # --- toolchains ---------------------------------------------------------
    log("python")
    py = source("python", args.python_dir)
    if py:
        copytree(py, kit / "python")
    else:
        extract(fetch(kit_lock["python"], cache), kit / "python")
    trim_python(kit / "python")
    wheel = args.ndspy_wheel or fetch(kit_lock["ndspy"], cache)
    with zipfile.ZipFile(wheel) as z:
        z.extractall(kit / "python/Lib/site-packages")

    log("llvm-mingw")
    llvm = source("llvm-mingw", args.llvm_mingw_dir)
    if llvm:
        copytree(llvm, kit / "llvm-mingw")
    else:
        extract(fetch(kit_lock["llvm-mingw"], cache), kit / "llvm-mingw")
    trim_llvm(kit / "llvm-mingw")

    log("cmake")
    cm = source("cmake", args.cmake_dir)
    if cm:
        copytree(cm, kit / "cmake")
    else:
        extract(fetch(kit_lock["cmake"], cache), kit / "cmake")
    trim_cmake(kit / "cmake")

    log("ninja")
    nj = source("ninja", args.ninja_dir)
    (kit / "ninja").mkdir()
    if nj:
        shutil.copy2(nj / "ninja.exe", kit / "ninja/ninja.exe")
    else:
        extract(fetch(kit_lock["ninja"], cache), kit / "ninja", strip=0)

    log("SDL3")
    sdl = source("sdl3", args.sdl3_dir)
    stage = cache / "sdl3-stage"
    if stage.exists():
        shutil.rmtree(stage)
    if sdl:
        copytree(sdl, stage)
    else:
        extract(fetch(kit_lock["sdl3"], cache), stage)
    copytree(stage / "x86_64-w64-mingw32", kit / "sdl3")
    shutil.copy2(stage / "LICENSE.txt", lic / "SDL3-LICENSE.txt")

    # --- sources ------------------------------------------------------------
    log("framework source")
    nds = fw_lock["ndsrecomp"]
    export_git(args.framework_repo or nds["url"], nds["commit"], kit / "src/ndsrecomp", cache)
    # Keep git from discovering an enclosing repository, so paths stay relative
    # to the exported framework folder.
    apply_env = dict(os.environ, GIT_CEILING_DIRECTORIES=str((kit / "src").resolve()))
    run(["git", "apply", "--whitespace=nowarn", REPO / nds["patch"]], env=apply_env,
        cwd=kit / "src/ndsrecomp")
    toml = fw_lock["tomlplusplus"]
    toml_src = args.tomlpp or fetch(toml, cache)
    if sha256(toml_src) != toml["sha256"]:
        raise SystemExit("toml.hpp SHA-256 mismatch")
    (kit / "src/ndsrecomp" / toml["dest"]).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(toml_src, kit / "src/ndsrecomp" / toml["dest"])
    ui = fw_lock["recomp-ui"]
    export_git(args.ui_repo or ui["url"], ui["commit"], kit / "src/recomp-ui", cache)

    log("port tools")
    port = kit / "port"
    for rel in ("tools/build_game.py", "tools/build_android.py", "tools/prepare_sxw.py",
                "tools/promote_coverage.py", "tools/rom_identity.py", "game.toml",
                "VERSION", "LICENSE", "kit.lock.json"):
        (port / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, port / rel)
    copytree(REPO / "config", port / "config")
    copytree(REPO / "android", port / "android")

    # --- prebuilt recompiler and launcher (built with the kit itself) -------
    llvm_bin = kit / "llvm-mingw/bin"
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(llvm_bin), str(kit / "ninja"), str(kit / "cmake/bin"), env["PATH"]])
    build = args.out.resolve() / "kit-build"
    if build.exists():
        shutil.rmtree(build)
    log("nds_recompile.exe")
    run([kit / "cmake/bin/cmake.exe", "-S", kit / "src/ndsrecomp/recompiler", "-B", build / "recompiler",
         "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
         f"-DCMAKE_C_COMPILER={(llvm_bin / 'x86_64-w64-mingw32-clang.exe').as_posix()}",
         f"-DCMAKE_CXX_COMPILER={(llvm_bin / 'x86_64-w64-mingw32-clang++.exe').as_posix()}",
         f"-DNDSRECOMP_TOMLPP_HEADER={(kit / 'src/ndsrecomp' / toml['dest']).as_posix()}",
         "-DNDSRECOMP_COMPILER_CACHE=OFF"], env=env)
    run([kit / "cmake/bin/cmake.exe", "--build", build / "recompiler", "--target", "nds_recompile",
         "--parallel", str(os.cpu_count() or 4)], env=env)
    (kit / "bin").mkdir()
    shutil.copy2(build / "recompiler/nds_recompile.exe", kit / "bin/nds_recompile.exe")
    for dll in ("libc++.dll", "libunwind.dll"):
        shutil.copy2(llvm_bin / dll, kit / "bin" / dll)

    log("launcher")
    run([llvm_bin / "x86_64-w64-mingw32-windres.exe", "launcher.rc", "-O", "coff", "-o", build / "launcher.res"],
        env=env, cwd=REPO / "launcher")
    run([llvm_bin / "x86_64-w64-mingw32-clang.exe", "-O2", "-municode", "-mwindows",
         REPO / "launcher/launcher.c", build / "launcher.res", "-lcomctl32", "-lcomdlg32", "-lshell32",
         "-o", release / f"{APP}.exe"], env=env)

    # --- notices --------------------------------------------------------------
    log("licenses and readme")
    shutil.copy2(REPO / "LICENSE", lic / "LICENSE-this-project.txt")
    shutil.copy2(REPO / "THIRD_PARTY_NOTICES.md", lic / "THIRD_PARTY_NOTICES.md")
    for name in ("LICENSE", "LICENSE-MIT", "LICENSE-GPL"):
        shutil.copy2(kit / "src/ndsrecomp" / name, lic / f"ndsrecomp-{name}.txt")
    shutil.copy2(kit / "src/recomp-ui/LICENSE", lic / "recomp-ui-LICENSE.txt")
    shutil.copy2(kit / "llvm-mingw/LICENSE.TXT", lic / "llvm-mingw-LICENSE.txt")
    shutil.copy2(kit / "python/LICENSE.txt", lic / "python-LICENSE.txt")
    for cmake_lic in (kit / "cmake").glob("doc/**/Copyright.txt"):
        shutil.copy2(cmake_lic, lic / "cmake-Copyright.txt")
    cmake_copy = kit / "cmake/share"
    for p in cmake_copy.glob("cmake-*/Copyright.txt"):
        shutil.copy2(p, lic / "cmake-Copyright.txt")
    shutil.copy2(fetch(kit_lock["ninja-license"], cache), lic / "ninja-COPYING.txt")
    for p in (kit / "python/Lib/site-packages").glob("ndspy-*.dist-info/**/LICENSE*"):
        shutil.copy2(p, lic / "ndspy-LICENSE.txt")
    shutil.copy2(REPO / "docs/RELEASE_README.txt", release / "README.txt")
    (release / "Build Android APK.cmd").write_bytes(
        b"@echo off\r\n"
        b"rem Builds an APK of the game for your own phone (experimental).\r\n"
        b'start "" "%~dp0' + APP.encode() + b'.exe" --android\r\n')
    (kit / "VERSION").write_text(version + "\n", encoding="utf-8")

    # Last line of defence: nothing game-derived may ever be packaged.
    for p in release.rglob("*"):
        if p.suffix.lower() in (".nds", ".sav", ".dsv") or p.name.lower() in ("biosnds9.bin", "biosnds7.bin",
                                                                               "firmware.bin"):
            raise SystemExit(f"refusing to package private data: {p}")

    total = sum(p.stat().st_size for p in release.rglob("*") if p.is_file())
    log(f"release folder: {release} ({total / 1e6:.0f} MB)")
    if not args.no_zip:
        archive = args.out.resolve() / f"{ZIP_NAME}-{version}.zip"
        log(f"zip {archive}")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for p in sorted(release.rglob("*")):
                if p.is_file():
                    z.write(p, Path(f"{APP}") / p.relative_to(release))
        digest = sha256(archive)
        (archive.with_suffix(".zip.sha256")).write_text(f"{digest}  {archive.name}\n", encoding="ascii")
        log(f"{archive.stat().st_size / 1e6:.0f} MB, sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
