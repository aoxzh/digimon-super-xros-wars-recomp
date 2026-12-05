"""ROM-free checks for the repository. Run: python -m unittest discover -s tests -v"""
from __future__ import annotations

import hashlib
import json
import py_compile
import re
import subprocess
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ROM_SHA1 = "aee7dadd31becf0b33c5ac857a2c13978cb16bec"
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def tracked_files() -> list[Path]:
    try:
        out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], check=True,
                             capture_output=True).stdout.decode("utf-8")
        files = [REPO / p for p in out.split("\0") if p]
        if files:
            return [p for p in files if p.is_file()]
    except (OSError, subprocess.CalledProcessError):
        pass
    skip = {".git", "dist", ".kit-cache", "game", "rom", "save", "__pycache__"}
    return [p for p in REPO.rglob("*") if p.is_file() and not skip & set(p.relative_to(REPO).parts)]


class ConfigTests(unittest.TestCase):
    def test_game_toml_identity(self):
        game = tomllib.loads((REPO / "game.toml").read_text(encoding="utf-8"))["game"]
        self.assertEqual(game["id"], "TLTJ")
        self.assertEqual(game["sha1"], ROM_SHA1)
        self.assertEqual(game["sha256"], "8cdef262651828658a22b62c94ea0fc3e9509b09ede80de564d347eb4302cc94")
        self.assertEqual(game["rom_size"], 0x04000000)
        asset = (REPO / "android/app/src/main/assets/rom.sha1").read_text(encoding="ascii").strip()
        self.assertEqual(asset, ROM_SHA1)
        self.assertIn(ROM_SHA1, (REPO / "android/app/src/main/cpp/CMakeLists.txt").read_text(encoding="utf-8"))

    def test_tools_agree_on_rom_identity(self):
        identity = (REPO / "tools/rom_identity.py").read_text(encoding="utf-8")
        self.assertIn(ROM_SHA1, identity)
        for tool in ("tools/build_game.py", "tools/prepare_sxw.py", "tools/build_android.py"):
            self.assertIn("rom_identity", (REPO / tool).read_text(encoding="utf-8"), tool)
        self.assertIn(ROM_SHA1, (REPO / "tools/promote_coverage.py").read_text(encoding="utf-8"))
        self.assertIn("tools/rom_identity.py", (REPO / "scripts/make_kit.py").read_text(encoding="utf-8"))

    def test_lock_files(self):
        kit = json.loads((REPO / "kit.lock.json").read_text(encoding="utf-8"))
        for name in ("python", "ndspy", "llvm-mingw", "cmake", "ninja", "ninja-license", "sdl3"):
            self.assertTrue(kit[name]["url"].startswith("https://"), name)
            self.assertRegex(kit[name]["sha256"], HEX64, name)
        fw = json.loads((REPO / "framework.lock.json").read_text(encoding="utf-8"))
        for name in ("ndsrecomp", "recomp-ui"):
            self.assertRegex(fw[name]["commit"], r"^[0-9a-f]{40}$")
        self.assertTrue((REPO / fw["ndsrecomp"]["patch"]).is_file())
        self.assertRegex(fw["tomlplusplus"]["sha256"], HEX64)

    def test_seed_files_match_policy(self):
        policy = json.loads((REPO / "config/promotion.json").read_text(encoding="utf-8"))
        self.assertEqual(policy["rom_sha1"], ROM_SHA1)
        for key in ("main_image", "arm7_aliases"):
            seed = REPO / "config" / policy[key]["seed_file"]
            digest = hashlib.sha256(seed.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            self.assertEqual(digest, policy[key]["seed_sha256"], seed.name)

    def test_python_tools_compile(self):
        for path in list((REPO / "tools").glob("*.py")) + list((REPO / "scripts").glob("*.py")):
            py_compile.compile(str(path), doraise=True)


class PrivacyTests(unittest.TestCase):
    """Nothing private or game-derived may be committed."""

    def test_no_game_or_console_data(self):
        for path in tracked_files():
            name = path.name.lower()
            self.assertFalse(name.endswith((".nds", ".sav", ".dsv", ".srl")), path)
            self.assertFalse(re.match(r"bios(nds)?[79]?.*\.(bin|rom)$", name), path)
            self.assertFalse(name.startswith("firmware") and name.endswith(".bin"), path)
            self.assertLess(path.stat().st_size, 4_000_000, f"unexpectedly large file: {path}")

    def test_no_personal_paths(self):
        patterns = [re.compile(p, re.I) for p in (
            r"[a-z]:[\\/]+users[\\/]+(?!<|\.\.\.)[a-z0-9._-]+",  # C:\Users\<someone>
            r"/(?:home|Users)/(?!runner\b)[a-z0-9._-]+/",        # /home/<someone>/, /Users/<someone>/
            r"AppData[\\/]+Local[\\/]+Temp",
        )]
        for path in tracked_files():
            if path.suffix.lower() in (".png", ".jpg", ".ico", ".patch", ".exe", ".dll"):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pattern in patterns:
                match = pattern.search(text)
                self.assertIsNone(match, f"{path.relative_to(REPO)}: {match and match.group(0)}")


if __name__ == "__main__":
    unittest.main()
