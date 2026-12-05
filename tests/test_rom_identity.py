"""Acceptance rules for a TLTJ dump and a text/graphics patch of it.

These tests build synthetic headers. They do not contain a game ROM.
"""
from __future__ import annotations

import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

from rom_identity import (  # noqa: E402
    ARM7_ROM_OFFSET,
    ARM7_SIZE,
    CLEAN_ROM_SHA1,
    CLEAN_ROM_SHA256,
    CLEAN_ROM_SIZE,
    LOGO_CRC,
    MAX_ROM_SIZE,
    RomRejected,
    binding_from_build_json,
    classify_variant,
    inspect_header,
    nds_crc16,
    rewrite_game_toml,
    verify_prepared_programs,
    write_identity,
)


def _logo() -> bytes:
    prefix = b"\xA5" * 154
    for last in range(65536):
        candidate = prefix + bytes((last & 0xFF, (last >> 8) & 0xFF))
        if nds_crc16(candidate) == LOGO_CRC:
            return candidate
    raise AssertionError("no logo checksum preimage")


LOGO = _logo()


def header_bytes(
    *,
    file_size: int = ARM7_ROM_OFFSET + ARM7_SIZE,
    code: bytes = b"TLTJ",
    title: bytes = b"DXWTWILIGHT_",
    revision: int = 0,
    arm9_size: int = 0x1000,
    arm9_entry: int = 0x02000800,
    arm7_offset: int = ARM7_ROM_OFFSET,
    arm7_size: int = ARM7_SIZE,
    fix_header_crc: bool = True,
    fix_logo: bool = True,
) -> bytes:
    blob = bytearray(0x200)
    blob[0:12] = title[:12].ljust(12, b"\0")
    blob[0x0C:0x10] = code
    blob[0x1E] = revision
    struct.pack_into(
        "<IIIIIIII", blob, 0x20,
        0x4000, arm9_entry, 0x02000000, arm9_size,
        arm7_offset, 0x02380000, 0x02380000, arm7_size,
    )
    blob[0xC0:0x15C] = LOGO if fix_logo else b"\x00" * 0x9C
    struct.pack_into("<H", blob, 0x15C, LOGO_CRC if fix_logo else 0)
    crc = nds_crc16(blob[:0x15E]) if fix_header_crc else 0
    struct.pack_into("<H", blob, 0x15E, crc)
    if file_size < 0:
        raise ValueError(file_size)
    return bytes(blob)


class CrcTests(unittest.TestCase):
    def test_modbus_check_value(self):
        self.assertEqual(nds_crc16(b"123456789"), 0x4B37)


class HeaderTests(unittest.TestCase):
    def test_layout_constants_match_game_toml(self):
        from rom_identity import (
            ARM7_ENTRY, ARM7_LOAD, ARM9_ENTRY, ARM9_LOAD, ARM9_ROM_OFFSET,
        )
        game = tomllib.loads((REPO / "game.toml").read_text(encoding="utf-8"))
        self.assertEqual(game["arm9"]["rom_offset"], ARM9_ROM_OFFSET)
        self.assertEqual(game["arm9"]["entry_pc"], ARM9_ENTRY)
        self.assertEqual(game["arm9"]["load_address"], ARM9_LOAD)
        self.assertEqual(game["arm7"]["rom_offset"], ARM7_ROM_OFFSET)
        self.assertEqual(game["arm7"]["entry_pc"], ARM7_ENTRY)
        self.assertEqual(game["arm7"]["load_address"], ARM7_LOAD)
        self.assertEqual(game["arm7"]["size"], ARM7_SIZE)
        self.assertEqual(game["game"]["revision"], 0)

    def test_clean_layout_is_accepted_at_retail_and_other_sizes(self):
        for size in (ARM7_ROM_OFFSET + ARM7_SIZE, 0x02000000, CLEAN_ROM_SIZE):
            info = inspect_header(header_bytes(file_size=size), size)
            self.assertEqual(info.game_code, "TLTJ")
            self.assertEqual(info.title, "DXWTWILIGHT_")
            self.assertEqual(info.revision, 0)
            self.assertEqual(info.file_size, size)

    def test_rejects_wrong_game_region_title_and_revision(self):
        cases = {
            "blue": header_bytes(code=b"TLUJ"),
            "region": header_bytes(code=b"TLTE"),
            "title": header_bytes(title=b"DXWENGLISH_"),
            "revision": header_bytes(revision=1),
        }
        for name, blob in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(RomRejected) as caught:
                    inspect_header(blob, ARM7_ROM_OFFSET + ARM7_SIZE)
                message = str(caught.exception)
                self.assertIn("not supported", message)
                self.assertNotIn("\n", message)
                self.assertNotIn("programs do not match", message)

    def test_rejects_corrupt_or_non_cartridge(self):
        valid = bytearray(header_bytes())
        valid[0] ^= 0xFF
        too_big = header_bytes(file_size=MAX_ROM_SIZE + 1)
        cases = {
            "checksum": bytes(valid),
            "logo": header_bytes(fix_logo=False),
            "empty": b"",
            "huge": too_big,
        }
        sizes = {
            "checksum": ARM7_ROM_OFFSET + ARM7_SIZE,
            "logo": ARM7_ROM_OFFSET + ARM7_SIZE,
            "empty": 0,
            "huge": MAX_ROM_SIZE + 1,
        }
        for name, blob in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(RomRejected) as caught:
                    inspect_header(blob, sizes[name])
                self.assertIn("not supported", str(caught.exception))
                self.assertNotIn("\n", str(caught.exception))

    def test_rejects_layout_that_is_not_this_dump(self):
        cases = {
            "moved": header_bytes(arm7_offset=0xE00000, file_size=0xE00000 + ARM7_SIZE),
            "overlap": header_bytes(arm9_size=0x100000),
            "truncated": header_bytes(file_size=0x8000),
            "entry": header_bytes(arm9_entry=0x02001000),
        }
        sizes = {
            "moved": 0xE00000 + ARM7_SIZE,
            "overlap": ARM7_ROM_OFFSET + ARM7_SIZE,
            "truncated": 0x8000,
            "entry": ARM7_ROM_OFFSET + ARM7_SIZE,
        }
        for name, blob in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(RomRejected) as caught:
                    inspect_header(blob, sizes[name])
                self.assertIn("not supported", str(caught.exception))
                self.assertIn("layout", str(caught.exception))


class ProgramTests(unittest.TestCase):
    def test_matching_programs_pass_and_a_changed_byte_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "overlays").mkdir()
            expected = {}
            for rel, payload in (
                ("arm9.bin", b"arm9-program"),
                ("arm7.bin", b"arm7-program"),
                ("overlays/arm9_overlay_000.bin", b"overlay-0"),
                ("overlays.json", b"{\"overlays\":[]}\n"),
            ):
                path = root / rel
                path.write_bytes(payload)
                expected[rel] = hashlib.sha256(payload).hexdigest()
            verify_prepared_programs(root, expected)
            target = root / "arm9.bin"
            target.write_bytes(b"arm9-program-patched-code")
            with self.assertRaises(RomRejected) as caught:
                verify_prepared_programs(root, expected)
            message = str(caught.exception)
            self.assertIn("not supported", message)
            self.assertIn("arm9.bin", message)
            self.assertIn("text and graphics", message)
            self.assertNotIn("\n", message)


class IdentityTests(unittest.TestCase):
    def test_data_patch_binding_and_retail_binding(self):
        self.assertEqual(classify_variant(CLEAN_ROM_SHA1), "retail")
        patched = "b" * 40
        self.assertEqual(classify_variant(patched), "data-patch")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rom-identity.json"
            payload = write_identity(path, sha1=patched, sha256="c" * 64, size=0x02000000)
            self.assertEqual(payload["variant"], "data-patch")
            self.assertEqual(payload["base_rom_sha1"], CLEAN_ROM_SHA1)
            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["sha1"], patched)
            with self.assertRaises(ValueError):
                write_identity(path, sha1=CLEAN_ROM_SHA1, sha256=CLEAN_ROM_SHA256, size=0x02000000)

    def test_rewrite_keeps_cartridge_settings_and_binds_the_patched_file(self):
        original = (REPO / "game.toml").read_text(encoding="utf-8")
        patched_sha1 = "0123456789abcdef" * 2 + "01234567"
        patched_sha256 = "fedcba98" * 8
        rewritten = rewrite_game_toml(
            original, sha1=patched_sha1, sha256=patched_sha256, rom_size=0x02000000)
        game = tomllib.loads(rewritten)["game"]
        self.assertEqual(game["sha1"], patched_sha1)
        self.assertEqual(game["sha256"], patched_sha256)
        self.assertEqual(game["rom_size"], 0x02000000)
        self.assertEqual(game["id"], "TLTJ")
        self.assertEqual(tomllib.loads(rewritten)["cartridge"]["save_type"], "eeprom")
        self.assertEqual(tomllib.loads(rewritten)["cartridge"]["save_size"], 65536)
        retail = rewrite_game_toml(
            original, sha1=CLEAN_ROM_SHA1, sha256=CLEAN_ROM_SHA256, rom_size=CLEAN_ROM_SIZE)
        self.assertEqual(tomllib.loads(retail)["game"]["sha1"], CLEAN_ROM_SHA1)

    def test_build_json_accepts_only_a_matching_variant(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "build.json"
            patched = "a" * 40
            stamp = {
                "rom_sha1": patched,
                "rom_sha256": "d" * 64,
                "rom_size": 0x03000000,
                "base_rom_sha1": CLEAN_ROM_SHA1,
                "rom_variant": "data-patch",
                "port_version": "0.1.1",
            }
            path.write_text(json.dumps(stamp), encoding="utf-8")
            self.assertEqual(binding_from_build_json(path)["sha1"], patched)
            stamp["rom_variant"] = "retail"
            path.write_text(json.dumps(stamp), encoding="utf-8")
            with self.assertRaises(ValueError):
                binding_from_build_json(path)


class PrepareSmokeTests(unittest.TestCase):
    """prepare_sxw.py on a synthetic cartridge. Skipped when ndspy is absent."""

    def setUp(self):
        try:
            import ndspy.rom  # noqa: F401
        except ImportError:
            self.skipTest("ndspy is not installed")

    def _run(self, rom: Path, out: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(REPO / "tools/prepare_sxw.py"), "--rom", rom, "--out", out],
            check=False, capture_output=True, text=True,
        )

    def test_lookalike_with_different_programs_is_rejected(self):
        file_size = ARM7_ROM_OFFSET + ARM7_SIZE
        blob = bytearray(file_size)
        blob[:0x200] = header_bytes(file_size=file_size)
        with tempfile.TemporaryDirectory() as tmp:
            rom = Path(tmp) / "lookalike.nds"
            rom.write_bytes(blob)
            result = self._run(rom, Path(tmp) / "out")
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertIn("SXW_REJECT ", result.stdout)
        self.assertIn("not supported", result.stdout)
        self.assertIn("programs do not match", result.stdout)

    def test_blue_cartridge_is_rejected_before_unpack(self):
        file_size = ARM7_ROM_OFFSET + ARM7_SIZE
        blob = bytearray(file_size)
        blob[:0x200] = header_bytes(file_size=file_size, code=b"TLUJ")
        with tempfile.TemporaryDirectory() as tmp:
            rom = Path(tmp) / "blue.nds"
            rom.write_bytes(blob)
            result = self._run(rom, Path(tmp) / "out")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("TLUJ", result.stdout)
        self.assertNotIn("programs do not match", result.stdout)


if __name__ == "__main__":
    unittest.main()
