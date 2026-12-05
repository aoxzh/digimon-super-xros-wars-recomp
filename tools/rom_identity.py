#!/usr/bin/env python3
"""Decide whether a cartridge is Super Xros Wars Red (Japan) we can build.

The supported game is the retail dump of Digimon Story: Super Xros Wars Red
(Japan, game code TLTJ, revision 0). A translation patch changes text and
graphics, so the full-file SHA-1 and sometimes the file size no longer match
that dump. The ARM9 program, the ARM7 program and the overlays do not change.

Acceptance is therefore:

* the file is a valid Nintendo DS header (logo checksum and header checksum)
* the game code, internal title, revision and ARM9/ARM7 layout are this dump
* after unpacking, those programs and overlays match the hashes in
  ``config/promotion.json``

Anything else is rejected: the wrong game, the wrong region (the game code's
region letter), a truncated or corrupt file, or a patch that rewrites the
game program. The clean file hash stays the identity of the *programs*. The
runner, which refuses any other full-file SHA-1, is told the hash of the file
that was actually built.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Retail Digimon Story: Super Xros Wars Red (Japan), TLTJ revision 0.
CLEAN_ROM_SHA1 = "aee7dadd31becf0b33c5ac857a2c13978cb16bec"
CLEAN_ROM_SHA256 = "8cdef262651828658a22b62c94ea0fc3e9509b09ede80de564d347eb4302cc94"
CLEAN_ROM_SIZE = 0x04000000
GAME_CODE = b"TLTJ"
TITLE = b"DXWTWILIGHT_"
REVISION = 0
# CRC-16 of the Nintendo logo at header 0xC0. Every real DS cartridge matches.
LOGO_CRC = 0xCF56
MAX_ROM_SIZE = 0x20000000  # 512 MiB; larger than any DS cartridge

ARM9_ROM_OFFSET = 0x00004000
ARM9_ENTRY = 0x02000800
ARM9_LOAD = 0x02000000
ARM7_ROM_OFFSET = 0x000CC600
ARM7_ENTRY = 0x02380000
ARM7_LOAD = 0x02380000
ARM7_SIZE = 0x00026488

_SHA1_LINE = re.compile(r'^(sha1\s*=\s*")[0-9a-fA-F]{40}(")\s*$', re.M)
_SHA256_LINE = re.compile(r'^(sha256\s*=\s*")[0-9a-fA-F]{64}(")\s*$', re.M)
_ROM_SIZE_LINE = re.compile(r'^(rom_size\s*=\s*)0x[0-9A-Fa-f]+\s*$', re.M)
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class RomRejected(Exception):
    """The file must not be built. The message is one line and says it is not supported."""


@dataclass(frozen=True)
class HeaderInfo:
    game_code: str
    title: str
    revision: int
    file_size: int
    arm9_size: int


def nds_crc16(data: bytes) -> int:
    """Nintendo DS CRC-16 (same polynomial as CRC-16/MODBUS)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


def _u16(data: bytes, offset: int) -> int:
    return data[offset] | (data[offset + 1] << 8)


def _u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 4], "little")


def _text(raw: bytes) -> str:
    if raw and all(32 <= byte < 127 for byte in raw):
        return raw.decode("ascii")
    return raw.hex()


def _reject(detail: str) -> None:
    raise RomRejected(f"this ROM is not supported. {detail}")


def inspect_header(header: bytes, file_size: int) -> HeaderInfo:
    """Accept a TLTJ revision 0 header. The rest of the file may be a data patch.

    ``header`` is the start of the file (at least 0x160 bytes). ``file_size``
    is the full length on disk, which a translation patch may change.
    """
    if file_size > MAX_ROM_SIZE:
        _reject("The file is larger than a Nintendo DS cartridge.")
    if file_size < 0x160 or len(header) < 0x160:
        _reject("The file is too small to be a Nintendo DS cartridge.")
    if nds_crc16(header[:0x15E]) != _u16(header, 0x15E):
        _reject("The Nintendo DS header checksum does not match, so the dump is corrupt or not a cartridge.")
    if nds_crc16(header[0xC0:0x15C]) != LOGO_CRC or _u16(header, 0x15C) != LOGO_CRC:
        _reject("The Nintendo logo checksum does not match, so this is not a Nintendo DS cartridge.")

    code = header[0x0C:0x10]
    title = header[0x00:0x0C]
    revision = header[0x1E]
    if code != GAME_CODE or title != TITLE or revision != REVISION:
        _reject(
            "Expected Digimon Story: Super Xros Wars Red (Japan, TLTJ, revision 0, "
            f"internal title {_text(TITLE)}). This file is game code {_text(code)}, "
            f"title {_text(title)}, revision {revision}."
        )

    arm9_off = _u32(header, 0x20)
    arm9_entry = _u32(header, 0x24)
    arm9_load = _u32(header, 0x28)
    arm9_size = _u32(header, 0x2C)
    arm7_off = _u32(header, 0x30)
    arm7_entry = _u32(header, 0x34)
    arm7_load = _u32(header, 0x38)
    arm7_size = _u32(header, 0x3C)
    layout_ok = (
        arm9_off == ARM9_ROM_OFFSET and arm9_entry == ARM9_ENTRY and arm9_load == ARM9_LOAD
        and arm7_off == ARM7_ROM_OFFSET and arm7_entry == ARM7_ENTRY
        and arm7_load == ARM7_LOAD and arm7_size == ARM7_SIZE
        and arm9_size > 0
    )
    arm9_end = arm9_off + arm9_size
    arm7_end = arm7_off + arm7_size
    fits = arm9_end <= file_size and arm7_end <= file_size and arm9_end <= arm7_off
    if not layout_ok or not fits:
        _reject(
            "The header name is TLTJ revision 0, but the ARM9/ARM7 layout does not match "
            "the supported dump, or the program does not fit in the file."
        )
    return HeaderInfo(_text(code), _text(title), revision, file_size, arm9_size)


def classify_variant(file_sha1: str) -> str:
    """``retail`` for the clean dump, ``data-patch`` after the programs have matched."""
    if not _HEX40.fullmatch(file_sha1):
        raise ValueError("ROM SHA-1 must be 40 lowercase hex digits")
    return "retail" if file_sha1 == CLEAN_ROM_SHA1 else "data-patch"


def expected_program_hashes(policy_path: Path | None = None) -> dict[str, str]:
    path = policy_path or (ROOT / "config" / "promotion.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("rom_sha1") != CLEAN_ROM_SHA1:
        raise ValueError("promotion policy is not for the TLTJ revision 0 program")
    hashes = data.get("input_sha256")
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError("promotion policy has no program hashes")
    for rel, digest in hashes.items():
        if not isinstance(rel, str) or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise ValueError(f"promotion policy has an unsafe path: {rel}")
        if not isinstance(digest, str) or not _HEX64.fullmatch(digest):
            raise ValueError(f"promotion policy hash is not SHA-256: {rel}")
    return dict(hashes)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_prepared_programs(prepared: Path, expected: dict[str, str] | None = None) -> None:
    """Reject when unpacked programs differ from the clean TLTJ dump.

    Call this only after ``inspect_header`` has accepted the cartridge.
    """
    hashes = expected_program_hashes() if expected is None else expected
    root = prepared.resolve()
    mismatched: list[str] = []
    for rel in sorted(hashes):
        path = (root / rel).resolve()
        if not path.is_relative_to(root) or path.is_symlink() or not path.is_file():
            mismatched.append(rel)
            continue
        if _sha256_file(path) != hashes[rel]:
            mismatched.append(rel)
    if not mismatched:
        return
    if len(mismatched) > 3:
        shown = ", ".join(mismatched[:3]) + f" and {len(mismatched) - 3} more"
    else:
        shown = ", ".join(mismatched)
    _reject(
        "This file is Super Xros Wars Red (Japan, TLTJ, revision 0), but the extracted "
        f"programs do not match the supported dump ({shown}). A translation patch is "
        "accepted only when it changes text and graphics and leaves the ARM9 program, "
        "the ARM7 program and the overlays unchanged."
    )


def write_identity(path: Path, *, sha1: str, sha256: str, size: int) -> dict:
    variant = classify_variant(sha1)
    if not _HEX64.fullmatch(sha256):
        raise ValueError("ROM SHA-256 must be 64 lowercase hex digits")
    if not isinstance(size, int) or not 0 < size <= MAX_ROM_SIZE:
        raise ValueError("ROM size is not a supported cartridge length")
    if variant == "retail" and size != CLEAN_ROM_SIZE:
        raise ValueError("the clean ROM SHA-1 belongs to the 64 MiB dump")
    payload = {
        "schema": 1,
        "game_code": GAME_CODE.decode("ascii"),
        "revision": REVISION,
        "variant": variant,
        "sha1": sha1,
        "sha256": sha256,
        "size": size,
        "base_rom_sha1": CLEAN_ROM_SHA1,
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def load_identity(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != 1 or data.get("base_rom_sha1") != CLEAN_ROM_SHA1:
        raise ValueError(f"ROM identity is not for this port: {path}")
    if data.get("variant") != classify_variant(str(data.get("sha1", ""))):
        raise ValueError(f"ROM identity variant does not match its SHA-1: {path}")
    if not _HEX64.fullmatch(str(data.get("sha256", ""))):
        raise ValueError(f"ROM identity has no SHA-256: {path}")
    size = data.get("size")
    if not isinstance(size, int) or not 0 < size <= MAX_ROM_SIZE:
        raise ValueError(f"ROM identity has no size: {path}")
    if data["variant"] == "retail" and size != CLEAN_ROM_SIZE:
        raise ValueError(f"ROM identity claims the clean dump at the wrong size: {path}")
    return data


def binding_from_build_json(path: Path) -> dict:
    """The cartridge a finished Windows build was made from."""
    message = "game/build.json has no accepted ROM identity. Build the Windows game again from your ROM."
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(message) from exc
    sha1 = str(data.get("rom_sha1", ""))
    variant = str(data.get("rom_variant", ""))
    sha256 = str(data.get("rom_sha256", ""))
    size = data.get("rom_size")
    if (
        data.get("base_rom_sha1") != CLEAN_ROM_SHA1
        or variant not in ("retail", "data-patch")
        or not _HEX40.fullmatch(sha1)
        or classify_variant(sha1) != variant
        or not _HEX64.fullmatch(sha256)
        or not isinstance(size, int)
        or not 0 < size <= MAX_ROM_SIZE
    ):
        raise ValueError(message)
    return {"sha1": sha1, "sha256": sha256, "size": size, "variant": variant}


def rewrite_game_toml(text: str, *, sha1: str, sha256: str | None = None, rom_size: int | None = None) -> str:
    """Point [game] identity at the file that was built. Other settings stay."""
    if not _HEX40.fullmatch(sha1):
        raise ValueError("ROM SHA-1 must be 40 lowercase hex digits")
    if not _SHA1_LINE.search(text):
        raise ValueError("game.toml has no sha1 to bind to the ROM")
    text = _SHA1_LINE.sub(lambda match: f"{match.group(1)}{sha1}{match.group(2)}", text, count=1)
    if sha256 is not None and _SHA256_LINE.search(text):
        if not _HEX64.fullmatch(sha256):
            raise ValueError("ROM SHA-256 must be 64 lowercase hex digits")
        text = _SHA256_LINE.sub(lambda match: f"{match.group(1)}{sha256}{match.group(2)}", text, count=1)
    if rom_size is not None and _ROM_SIZE_LINE.search(text):
        if not isinstance(rom_size, int) or rom_size <= 0:
            raise ValueError("ROM size must be a positive integer")
        text = _ROM_SIZE_LINE.sub(lambda match: f"{match.group(1)}0x{rom_size:08X}", text, count=1)
    return text
