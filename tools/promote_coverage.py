#!/usr/bin/env python3
"""Promote reviewed SXW ARM7 aliases, ARM9 addresses and optional private captures.

Python 3.11+; no extra packages. Run from any directory, e.g.:
  python tools/promote_coverage.py --recompiler /path/to/nds_recompile
  python tools/promote_coverage.py /private/coverage.json --out generated/promotion-extra
  python tools/promote_coverage.py --check

Default address-only seeds are version-controlled; the prepared images remain
private. Optional captures must be supplied explicitly. Framework ingest checks
captured bytes and resolves ROM aliases. Every emitted bank uses
--validate-live-bytes; ARM7 aliases also disable inline leaf expansion. No
--prune-preceding-owned path is used. Whole-module aliases precede page banks
and the main-image bank is registered last. manifest.json is published only
when audit and inventory checks pass.
Existing output is retained in a uniquely named backup on regeneration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

TITLE = Path(__file__).resolve().parents[1]
OWNER = "sxw-coverage-promotion-v1"
# Program identity of the clean dump. A translation patch keeps these bytes, so
# coverage banks stay stamped with this hash. The runner's registration key is
# the full file hash and is chosen later, in build_game.py.
ROM_SHA1 = "aee7dadd31becf0b33c5ac857a2c13978cb16bec"
# Overlay banks are refused for this cartridge. A 2026-11-11 measurement run
# sampled both overlay windows at guest
# vblank9 2487 and 2719: the 0x021F3D20 slot holds arm9_overlay_000.bin byte for
# byte but never executes (0 Tier-3 rows at every checkpoint), and the
# 0x0221BF80 slot executes 392 Tier-3 PCs / 21,904 hits whose bytes are NOT the
# prepared image -- the loader rewrites the slot's first 8,128 bytes to code
# found in no ROM payload, and 0 of those 392 PCs match overlays/arm9_overlay_002.bin.
# A --validate-live-bytes row generated from a prepared overlay therefore fails
# its guard at every observed PC and falls back to the interpreter, so such a
# bank would claim coverage it cannot deliver. Replace with None only when a new
# measurement shows guards matching at executing PCs, and record that evidence
# in docs/HOW_IT_WORKS.md in the same change.
OVERLAY_PROMOTION_BLOCKED = (
    "resident image does not match the prepared overlay, so no reviewed bank can validate")
ROW = re.compile(r"^\s*\{0x([0-9A-Fa-f]+)u, ([01])u, (\w+), (&\w+|0)\},$", re.M)
DEFINITION = re.compile(r"^void (\w+)\(void\)\s*\{", re.M)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def seed_digest(path):
    # Git may check out text using CRLF even when the committed content is LF.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def read_toml(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def inventory(directory):
    files = {}
    for path in sorted(directory.rglob("*")):
        require(not path.is_symlink(), f"symlink in owned output: {path}")
        if path.is_file() and path != directory / "manifest.json":
            files[path.relative_to(directory).as_posix()] = digest(path)
    return files


def check_owned(directory):
    marker = directory / "manifest.json"
    require(marker.is_file() and not marker.is_symlink(),
            f"refusing existing output without owned manifest: {directory}")
    data = json.loads(marker.read_text(encoding="utf-8"))
    require(data.get("owner") == OWNER and data.get("rom_sha1") == ROM_SHA1,
            f"foreign promotion output: {directory}")
    require(data.get("files") == inventory(directory),
            f"modified, missing, or extra files in {directory}; preserve or move it before regenerating")
    return data


def run(command, cwd, log):
    result = subprocess.run([str(v) for v in command], cwd=cwd,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    text = result.stdout.replace(str(cwd), "$OUTPUT")
    log.write_text(text, encoding="utf-8")
    require(result.returncode == 0, f"command failed ({result.returncode}); see {log}\n{text[-2000:]}")
    return text


def validate_inputs(inputs, policy):
    require(policy["schema"] == 1 and policy["rom_sha1"] == ROM_SHA1,
            "promotion config is not for SXW Red TLTJ revision 0")
    require(policy["main_image_promotion"] is True, "main-image promotion must be enabled")
    main = policy["main_image"]
    require(main["bank"] == "sxwcov_arm9_maincoveraged" and main["shards"] == 4
            and main["seed_count"] == 10954, "unsupported main-image policy")
    require(policy["shards"] == 2 and policy["bank_prefix"] == "sxwcov", "unsupported bank naming policy")
    assert_no_overlay_policy(policy, "config/promotion.json")
    for relative, expected in policy["input_sha256"].items():
        path = (inputs / relative).resolve()
        require(path.is_relative_to(inputs), f"input escapes prepared directory: {relative}")
        require(digest(path) == expected, f"prepared input SHA-256 mismatch: {relative}")
    modules = {}
    for cpu, base, size, entry in ((7, 0x02380000, 156808, 0x02380000),
                                   (9, 0x02000000, 1145912, 0x02000800)):
        config = read_toml(inputs / f"arm{cpu}.toml")
        program = config["program"]
        blob = (inputs / f"arm{cpu}.bin").read_bytes()
        require(program["cpu"] == f"arm{cpu}" and program["load_address"] == base
                and program["size"] == size == len(blob) and program["entry_pc"] == entry,
                f"ARM{cpu} config identity mismatch")
        require(config["identity"]["sha1"] == hashlib.sha1(blob).hexdigest(),
                f"ARM{cpu} image identity mismatch")
        modules[f"arm{cpu}.bin"] = config
    overlays = json.loads((inputs / "overlays.json").read_text(encoding="utf-8"))
    return modules, {int(record["id"]): record for record in overlays}


def main_image_seeds(config_path, policy):
    main = policy["main_image"]
    seed_path = (config_path.parent / main["seed_file"]).resolve()
    require(seed_path.parent == config_path.parent and seed_path.is_file(),
            "main-image seed must be a file beside the policy")
    require(seed_digest(seed_path) == main["seed_sha256"], "main-image seed SHA-256 mismatch")
    source = json.loads(seed_path.read_text(encoding="utf-8"))
    require(set(source) == {"schema", "rom_sha1", "image_sha256", "cpu", "mode", "addresses"}
            and source["schema"] == 1 and source["rom_sha1"] == ROM_SHA1
            and source["image_sha256"] == policy["input_sha256"]["arm9.bin"]
            and source["cpu"] == "arm9" and source["mode"] == "arm",
            "invalid main-image seed identity or unexpected fields")
    addresses = source["addresses"]
    require(isinstance(addresses, list) and len(addresses) == main["seed_count"]
            and all(type(addr) is int and 0x02000000 <= addr < 0x02117c38
                    and addr % 4 == 0 for addr in addresses)
            and addresses == sorted(set(addresses)),
            "main-image seed addresses must be unique, sorted, aligned ARM9 image addresses")
    return [{"addr": addr, "mode": "arm", "cpu": "arm9"} for addr in addresses]


def arm7_alias_seeds(config_path, policy):
    spec = policy["arm7_aliases"]
    require(spec["codegen_options"] == ["--validate-live-bytes", "--inline-leaf-max-insns", "0"],
            "ARM7 alias codegen must validate live bytes without inline leaf expansion")
    seed_path = (config_path.parent / spec["seed_file"]).resolve()
    require(seed_path.parent == config_path.parent and seed_path.is_file(),
            "ARM7 alias seed must be a file beside the policy")
    require(seed_digest(seed_path) == spec["seed_sha256"], "ARM7 alias seed SHA-256 mismatch")
    source = json.loads(seed_path.read_text(encoding="utf-8"))
    require(set(source) == {"schema", "rom_sha1", "image_sha256", "cpu", "aliases"}
            and source["schema"] == 1 and source["rom_sha1"] == ROM_SHA1
            and source["image_sha256"] == policy["input_sha256"]["arm7.bin"]
            and source["cpu"] == "arm7", "invalid ARM7 alias seed identity or unexpected fields")
    expected = [("sxwcov_arm7_alias_027d0018", 0x027d0018, 0x027e0280, 33),
                ("sxwcov_arm7_alias_037f7d1c", 0x037f7d1c, 0x037f8448, 600)]
    aliases = source["aliases"]
    require(isinstance(aliases, list) and len(aliases) == len(expected), "invalid ARM7 alias list")
    for alias, (name, base, entry_pc, count) in zip(aliases, expected):
        require(set(alias) == {"bank", "base", "entry_pc", "entries"}
                and (alias["bank"], alias["base"], alias["entry_pc"]) == (name, base, entry_pc),
                "invalid ARM7 alias identity")
        entries = alias["entries"]
        require(isinstance(entries, list) and len(entries) == count, f"invalid seed count for {name}")
        for entry in entries:
            require(set(entry) == {"addr", "mode"} and type(entry["addr"]) is int
                    and entry["mode"] in ("arm", "thumb"), f"invalid seed fields for {name}")
            width = 2 if entry["mode"] == "thumb" else 4
            require(entry["addr"] % width == 0 and base <= entry["addr"]
                    and entry["addr"] + width <= base + 0x26488, f"invalid seed address for {name}")
        keys = [(item["addr"], item["mode"]) for item in entries]
        require(keys == sorted(set(keys)), f"unsorted or duplicate seeds for {name}")
    return aliases


def refuse_overlay_bank(bank, detail):
    """Fail loudly instead of publishing an overlay bank that cannot validate.

    See OVERLAY_PROMOTION_BLOCKED for the measurement behind this refusal. Used
    where a caller expects an overlay bank (a policy slot or a published
    manifest row): those must fail with a sentence naming the reason rather than
    passing while a bank that no guard can bring live is silently expected.
    """
    require(OVERLAY_PROMOTION_BLOCKED is None,
            f"refusing overlay bank {bank}: {OVERLAY_PROMOTION_BLOCKED} ({detail})")


def assert_no_overlay_policy(policy, context):
    """An `overlays` policy slot declares overlay banks; refuse it while blocked."""
    if OVERLAY_PROMOTION_BLOCKED is None:
        return
    overlays = policy.get("overlays")
    require(overlays in (None, {}),
            f"refusing overlay policy in {context}: {OVERLAY_PROMOTION_BLOCKED} "
            "(remove the overlays slot; it cannot describe a promotable bank)")


def assert_no_overlay_manifest_bank(result):
    """A published manifest row claiming an overlay bank must not pass --check."""
    if OVERLAY_PROMOTION_BLOCKED is None:
        return
    banks = [bank.get("bank", "?") for bank in result.get("banks", [])
             if bank.get("kind") == "overlay"]
    require(not banks,
            f"refusing published overlay bank {', '.join(banks)}: "
            f"{OVERLAY_PROMOTION_BLOCKED}")


def bank_config(path, bank, cpu, base, binary, entries, overlay=None, entry_pc=None):
    blob = binary.read_bytes()
    require(entries, f"no observed seeds for {bank}")
    for entry in entries:
        addr, mode = entry["addr"], entry["mode"]
        width = 2 if mode == "thumb" else 4
        require(mode in ("arm", "thumb") and addr % width == 0
                and base <= addr and addr + width <= base + len(blob),
                f"invalid {bank} seed {addr:#x}/{mode}")
        require(entry.get("cpu", f"arm{cpu}") == f"arm{cpu}", "seed CPU mismatch")
    lines = ["# Generated by SXW tools/promote_coverage.py.", "[program]",
             f'name = "SXW coverage {bank}"', f'id = "{bank}"',
             f'cpu = "arm{cpu}"', f'isa = "{"armv4t" if cpu == 7 else "armv5te"}"',
             f"load_address = 0x{base:08x}", f"size = 0x{len(blob):x}",
             f"entry_pc = 0x{(entry_pc if entry_pc is not None else entries[0]['addr']):08x}",
             "authoritative_entry_points = false", "", "[identity]",
             f'sha1 = "{hashlib.sha1(blob).hexdigest()}"', f'rom_sha1 = "{ROM_SHA1}"']
    if overlay:
        # Documentary only: the finder ignores this table (recompiler/finder/config.cpp
        # parses [program]/[identity]/[[entry_point]]/[[data_range]]/[[code_copy]]/
        # [[jump_table]]/[[exclude_func]] and silently drops unknown tables), so bss
        # size and the static-init range are recorded here but never consumed.
        lines += ["", "[overlay]", f"id = {overlay['id']}",
                  f"bss_size = {overlay['bss_size']}",
                  f"static_init_start = {overlay['static_init_start']}",
                  f"static_init_end = {overlay['static_init_end']}"]
    for entry in sorted(entries, key=lambda e: (e["addr"], e["mode"])):
        lines += ["", "[[entry_point]]", f"addr = 0x{entry['addr']:08x}",
                  f'mode = "{entry["mode"]}"', 'kind = "runtime_observed"']
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def inspect_bank(stage, bank, entries, conservative_alias=False, source_blob=None, source_base=None):
    bodies = sorted(stage.glob(f"{bank}_[0-9][0-9].c"))
    require(1 <= len(bodies) <= 4 and
            [p.name for p in bodies] == [f"{bank}_{i:02d}.c" for i in range(len(bodies))],
            f"CMake-compatible shards missing for {bank}")
    require((stage / f"{bank}.h").is_file(), f"header missing for {bank}")
    dispatch = (stage / f"{bank}_dispatch.c").read_text(encoding="utf-8")
    rows = ROW.findall(dispatch)
    require(rows and f"g_dispatch_{bank}[]" in dispatch, f"missing dispatch rows: {bank}")
    definitions = set()
    for path in bodies:
        text = path.read_text(encoding="utf-8")
        if conservative_alias:
            code = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
            require(not re.search(r"\bruntime_inline_leaf_admit\s*\(", code),
                    f"inline leaf expansion in guarded alias: {bank}")
            require(not re.search(r"\bruntime_unimplemented_op\s*\(", code),
                    f"unimplemented operation in generated alias: {bank}")
            declaration = rf"^\s*void\s+{re.escape(bank)}_\w+\(void\)\s*(?:;|\{{)"
            other = re.sub(declaration, "", code, flags=re.M)
            require(not re.search(rf"\b{re.escape(bank)}_\w+\s*\(", other),
                    f"direct generated-function call in guarded alias: {bank}")
        found = DEFINITION.findall(text)
        require(not definitions.intersection(found), f"duplicate function bodies: {bank}")
        definitions.update(found)
    require(all(fn in definitions for _, _, fn, _ in rows),
            f"dispatch refers to absent/pruned function body: {bank}")
    guards = set(re.findall(r"\bNdsStaticValidation (g_validation_\w+) =", dispatch))
    require(all(guard.startswith("&g_validation_") and guard[1:] in guards
                for _, _, _, guard in rows), f"unguarded dispatch row: {bank}")
    if conservative_alias:
        byte_arrays = {}
        for name, raw in re.findall(r"static const uint8_t (g_validation_\w+)_bytes\[\] = \{(.*?)\};",
                                    dispatch, flags=re.S):
            byte_arrays[name] = bytes(int(value, 16) for value in re.findall(r"0x([0-9A-Fa-f]{2})u", raw))
        spans = {}
        for name, start, size, array in re.findall(
                r"NdsStaticValidation (g_validation_\w+) = \{0x([0-9A-Fa-f]+)u, (\d+)u, (g_validation_\w+)_bytes, 0, 0u\};",
                dispatch):
            start, size = int(start, 16), int(size)
            require(name == array and name in byte_arrays and len(byte_arrays[name]) == size,
                    f"invalid validation bytes for {bank}/{name}")
            if source_blob is not None:
                offset = start - source_base
                require(0 <= offset <= offset + size <= len(source_blob)
                        and source_blob[offset:offset + size] == byte_arrays[name],
                        f"validation bytes differ from source image for {bank}/{name}")
            spans[name] = (start, size)
        require(set(spans) == guards, f"incomplete validation ranges for {bank}")
        for addr, mode, _, guard in rows:
            start, size = spans[guard[1:]]
            width = 2 if mode == "1" else 4
            require(start <= int(addr, 16) and int(addr, 16) + width <= start + size,
                    f"dispatch outside validation range for {bank}/{addr}")
    keys = [(int(addr, 16), int(mode)) for addr, mode, _, _ in rows]
    require(keys == sorted(set(keys)), f"duplicate or unsorted dispatch rows: {bank}")
    covered = set(keys)
    missing = [{"addr": f"0x{e['addr']:08x}", "mode": e["mode"]}
               for e in entries if (e["addr"], int(e["mode"] == "thumb")) not in covered]
    return {"dispatch_rows": len(rows), "functions": len(definitions),
            "observed_seeds": len(entries), "seeds_without_dispatch": missing,
            "live_byte_guards": len(rows), "shards": len(bodies)}


def generate(stage, args, policy, modules, overlays):
    framework = args.framework.resolve()
    recompile = (args.recompiler or framework / "recompiler/build/nds_recompile").resolve()
    ingest_tool = framework / "tools/ingest_coverage_manifests.py"
    (stage / "logs").mkdir()
    (stage / "configs").mkdir()
    policy_hash = digest(args.config)
    seed_hash = policy["main_image"]["seed_sha256"]
    reviewed_aliases = arm7_alias_seeds(args.config, policy)
    alias_by_base = {alias["base"]: alias for alias in reviewed_aliases}
    capture_hashes = {str(p): digest(p) for p in args.manifests}
    report = {"manifests_accepted": 0, "rom_sha1": ROM_SHA1,
              "rom_alias_findings": [], "skipped": "no private capture supplied"}
    if args.manifests:
        command = [sys.executable, ingest_tool, *args.manifests, "--images", args.inputs,
                   "--out", "ingest", "--bank-prefix", policy["bank_prefix"], "--rom-sha1", ROM_SHA1]
        run(command, stage, stage / "logs/ingest.log")
        report = json.loads((stage / "ingest/ingest-report.json").read_text(encoding="utf-8"))
        require(report["manifests_accepted"] == len(args.manifests)
                and report["rom_sha1"] == ROM_SHA1, "ingest did not accept every requested SXW capture")
        # The framework exits successfully after rejecting individual bad pages.
        require(not report["rejected"], f"ingest rejected records: {report['rejected']}")
        require(not report["manifests_incomplete"] and not report["problems"],
                f"incomplete or problematic ingest: {report['problems']}")
    aliases = {(f["module"], int(f["resident_base"], 16)): f
               for f in report["rom_alias_findings"] if f["cpu"] == "arm7"}
    banks, deferred = [], []
    for seed in sorted((stage / "ingest/seeds").glob("*.toml")):
        entries = read_toml(seed).get("entry_point", [])
        alias = re.fullmatch(r"arm7_arm7_([0-9a-f]{8})", seed.stem)
        overlay = re.fullmatch(r"arm9_arm9_overlay_(\d+)_([0-9a-f]{8})", seed.stem)
        if alias and ("arm7.bin", int(alias[1], 16)) in aliases:
            base = int(alias[1], 16)
            require(base != modules["arm7.bin"]["program"]["load_address"], "declared main bank is not an alias")
            bank, cpu, binary, rec, kind = f"sxwcov_arm7_alias_{base:08x}", 7, args.inputs / "arm7.bin", None, "arm7_alias"
            if base in alias_by_base:
                # One bank per alias: explicit captures may add seeds without
                # replacing the reviewed entry point or removing reviewed seeds.
                alias_group = alias_by_base[base]
                combined = {(e["addr"], e["mode"]) for e in alias_group["entries"]}
                combined.update((e["addr"], e["mode"]) for e in entries)
                alias_group["entries"] = [{"addr": addr, "mode": mode}
                                          for addr, mode in sorted(combined)]
                continue
        elif overlay:
            rec = overlays[int(overlay[1])]
            base = int(overlay[2], 16)
            require(base == int(rec["load_address"], 16) and
                    0x02000000 <= base < base + rec["size"] <= 0x02400000,
                    f"overlay {rec['id']} not at its declared DS main-RAM base")
            bank = f"sxwcov_arm9_ov{rec['id']:03d}"
            refuse_overlay_bank(bank, f"{len(entries)} captured seeds at 0x{base:08x}")
            bank, cpu, binary, kind = bank, 9, args.inputs / "overlays" / rec["file"], "overlay"
        else:
            deferred.append({"target": seed.stem, "seeds": len(entries),
                             "reason": "private capture main-image seeds are not merged into the reviewed seed set"
                             if re.fullmatch(r"arm[79]_arm[79]_[0-9a-f]{8}", seed.stem)
                             else "no proven module/base; only generation-bound page banks are eligible"})
            continue
        config = stage / "configs" / f"{bank}.toml"
        bank_config(config, bank, cpu, base, binary, entries, rec)
        banks.append((kind, bank, config, binary, entries))
    reviewed_banks = []
    for alias in reviewed_aliases:
        bank, entries = alias["bank"], alias["entries"]
        config, binary = stage / "configs" / f"{bank}.toml", args.inputs / "arm7.bin"
        bank_config(config, bank, 7, alias["base"], binary, entries, entry_pc=alias["entry_pc"])
        reviewed_banks.append(("arm7_alias", bank, config, binary, entries))
    banks = reviewed_banks + banks
    for config in sorted((stage / "ingest/images").glob("*.toml")):
        data = read_toml(config)
        binary = config.with_suffix(".bin")
        require(data["identity"].get("rom_sha1") == ROM_SHA1 and
                data["identity"]["sha1"] == hashlib.sha1(binary.read_bytes()).hexdigest(),
                f"page bank identity mismatch: {config.name}")
        entries = data.get("entry_point", [])
        program = data["program"]
        require(program["size"] == binary.stat().st_size, "page size mismatch")
        bank = program["id"]
        require(re.fullmatch(r"sxwcov_arm[79]_[0-9a-f]{8}_[0-9a-f]{8}", bank), "invalid page bank name")
        # Normalize config, retain exact bytes and entries, and avoid implicit
        # ARM entry at the start of an image when the observed entry is Thumb.
        normalized = stage / "configs" / f"{bank}.toml"
        bank_config(normalized, bank, int(program["cpu"][-1]), program["load_address"], binary, entries)
        banks.append(("page", bank, normalized, binary, entries))
    # Keep the original program entry for relocation discovery, and register
    # the guarded main-image bank after any generation-bound page banks.
    entries = main_image_seeds(args.config, policy)
    program = modules["arm9.bin"]["program"]
    bank = policy["main_image"]["bank"]
    config = stage / "configs" / f"{bank}.toml"
    binary = args.inputs / "arm9.bin"
    bank_config(config, bank, 9, program["load_address"], binary, entries,
                entry_pc=program["entry_pc"])
    banks.append(("main_image", bank, config, binary, entries))
    records = []
    for kind, bank, config, binary, entries in banks:
        print(f"audit + generate {bank}", flush=True)
        binary_arg = binary.relative_to(stage) if binary.is_relative_to(stage) else binary
        common = [recompile, "--config", config.relative_to(stage), "--bin", binary_arg]
        audit = run(common + ["--audit"], stage, stage / "logs" / f"{bank}.audit.log")
        match = re.search(r"\[audit\] codegen NOT-IMPLEMENTED ops[^\n]*\n(.*?)\n\[audit\] UNDEFINED", audit, re.S)
        require(match and match[1].strip() == "(none)", f"unsupported instructions in {bank} audit")
        undefined = re.search(r"UNDEFINED encodings \(distinct=(\d+) arm, (\d+) thumb\)", audit)
        decoded = re.search(r"decoded (\d+) instructions across (\d+) functions", audit)
        require(undefined and decoded, f"incomplete audit output for {bank}")
        shards = policy["main_image"]["shards"] if kind == "main_image" else policy["shards"]
        codegen_options = (policy["arm7_aliases"]["codegen_options"] if kind == "arm7_alias"
                           else ["--validate-live-bytes"])
        run(common + ["--out", ".", "--bank", bank, "--shards", str(shards)] + codegen_options,
            stage, stage / "logs" / f"{bank}.generate.log")
        record = {"bank": bank, "kind": kind, "image_sha256": digest(binary),
                  "codegen_options": codegen_options,
                  "config": str(config.relative_to(stage)), "not_implemented": 0,
                  "audit_decoded_instructions": int(decoded[1]),
                  "audit_undefined_distinct_arm": int(undefined[1]),
                  "audit_undefined_distinct_thumb": int(undefined[2]),
                  **inspect_bank(stage, bank, entries, conservative_alias=kind == "arm7_alias",
                                 source_blob=binary.read_bytes() if kind == "arm7_alias" else None,
                                 source_base=read_toml(config)["program"]["load_address"]
                                 if kind == "arm7_alias" else None)}
        records.append(record)
    names = [bank for _, bank, *_ in banks]
    (stage / "registration-order.txt").write_text("\n".join(names) + "\n")
    expected_c = {f"{r['bank']}_{suffix}.c" for r in records
                  for suffix in ["dispatch", *[f"{i:02d}" for i in range(r["shards"])]]}
    require({p.name for p in stage.glob("*.c")} == expected_c, "unexpected generated C inventory")
    # Check inputs again before publication, including source captures.
    validate_inputs(args.inputs, policy)
    require(digest(args.config) == policy_hash, "policy changed during generation")
    main_image_seeds(args.config, policy)
    arm7_alias_seeds(args.config, policy)
    require(capture_hashes == {str(p): digest(p) for p in args.manifests}, "capture changed during generation")
    result = {"owner": OWNER, "schema": 1, "rom_sha1": ROM_SHA1,
              "policy_sha256": policy_hash, "main_image_seed_sha256": seed_hash,
              "arm7_alias_seed_sha256": policy["arm7_aliases"]["seed_sha256"],
              "script_sha256": digest(Path(__file__)),
              "recompiler_sha256": digest(recompile), "captures": capture_hashes,
              "framework_tools_sha256": {name: digest(framework / "tools" / name)
                  for name in ("ingest_coverage_manifests.py", "rom_alias.py", "coverage_stream.py")},
              "input_sha256": policy["input_sha256"], "banks": records,
              "deferred_seed_groups": deferred, "ingest": report,
              "registration_order": names,
              "limitations": ["Generator checks only; parent owns build and gameplay validation.",
                  "Main-image bank uses sampled ARM9 addresses; pruning is not enabled.",
                  "Private capture main-image seeds are not automatically merged with the reviewed seed set.",
                  "Optional observed pages may have evicted versions; dropped=0 is not whole-game coverage.",
                  "UNDEFINED audit encodings may include literal pools; listed separately from unsupported codegen ops.",
                  "ROM SHA-1 must also gate CMake title registration; every generated row has a live-byte guard.",
                  "Unresolved flat seeds are not arbitrarily assigned to overlapping page generations."],
              "cmake": {"NDS_TITLE_BANK_DIRS": str(args.out), "NDS_TITLE_ROM_SHA1S": ROM_SHA1},
              "files": inventory(stage)}
    write_json(stage / "manifest.json", result)
    check_owned(stage)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("manifests", nargs="*", type=Path,
                        help="optional private coverage JSON files; default: reviewed address seeds only")
    parser.add_argument("--inputs", type=Path, default=TITLE / "generated/inputs")
    parser.add_argument("--out", type=Path, default=TITLE / "generated/promotion")
    parser.add_argument("--framework", type=Path, default=TITLE.parent / "ndsrecomp")
    parser.add_argument("--recompiler", type=Path, help="existing nds_recompile executable (never built here)")
    parser.add_argument("--config", type=Path, default=TITLE / "config/promotion.json")
    parser.add_argument("--root", type=Path, default=TITLE / "generated",
                        help="folder that must directly contain the promotion* output")
    parser.add_argument("--check", action="store_true", help="verify published file hashes and bank inventory without generating")
    args = parser.parse_args()
    raw_out = args.out.absolute()
    require(not raw_out.is_symlink(), "output must not be a symlink")
    args.out = raw_out.resolve()
    root = args.root.resolve()
    require(args.out.parent == root and args.out.name.startswith("promotion"),
            "output must be a dedicated <root>/promotion* directory, never baseline/shared banks")
    if args.check:
        args.config = args.config.resolve()
        policy = json.loads(args.config.read_text(encoding="utf-8"))
        # Checked before the provenance comparison so a build that expects an
        # overlay bank fails with the measured reason, not with a hash mismatch.
        assert_no_overlay_policy(policy, "config/promotion.json")
        main_image_seeds(args.config, policy)
        reviewed_aliases = arm7_alias_seeds(args.config, policy)
        result = check_owned(args.out)
        assert_no_overlay_manifest_bank(result)
        require(result.get("policy_sha256") == digest(args.config)
                and result.get("main_image_seed_sha256") == policy["main_image"]["seed_sha256"]
                and result.get("arm7_alias_seed_sha256") == policy["arm7_aliases"]["seed_sha256"],
                "promotion output uses an outdated policy or seed; regenerate to a new directory")
        names = [bank["bank"] for bank in result["banks"]]
        require(len(names) == len(set(names)) and result.get("registration_order") == names
                and (args.out / "registration-order.txt").read_text(encoding="utf-8").splitlines() == names,
                "bank registration order or inventory mismatch")
        require(names[:len(reviewed_aliases)] == [alias["bank"] for alias in reviewed_aliases]
                and names[-1:] == [policy["main_image"]["bank"]],
                "reviewed aliases must be first and main-image bank must be last")
        for alias in reviewed_aliases:
            bank = next(item for item in result["banks"] if item["bank"] == alias["bank"])
            config = read_toml(args.out / bank["config"])
            program, identity = config["program"], config["identity"]
            require(bank["kind"] == "arm7_alias" and bank["image_sha256"] == policy["input_sha256"]["arm7.bin"]
                    and program["cpu"] == "arm7" and program["id"] == alias["bank"]
                    and program["load_address"] == alias["base"] and program["entry_pc"] == alias["entry_pc"]
                    and program["size"] == 0x26488 and identity["rom_sha1"] == ROM_SHA1
                    and identity["sha1"] == "14d526ea9da2b714b000dd942b680302bb364a31",
                    f"reviewed alias identity mismatch: {alias['bank']}")
            observed = {(entry["addr"], entry["mode"]) for entry in config["entry_point"]}
            reviewed = {(entry["addr"], entry["mode"]) for entry in alias["entries"]}
            require(reviewed <= observed and (result["captures"] or reviewed == observed),
                    f"reviewed alias seeds missing or unexpectedly changed: {alias['bank']}")
        for bank in result["banks"]:
            alias = bank["kind"] == "arm7_alias"
            require(bank.get("codegen_options") == (policy["arm7_aliases"]["codegen_options"] if alias
                                                     else ["--validate-live-bytes"]),
                    f"codegen option mismatch: {bank['bank']}")
            entries = read_toml(args.out / bank["config"])["entry_point"]
            actual = inspect_bank(args.out, bank["bank"], entries, conservative_alias=alias)
            require(all(bank[k] == v for k, v in actual.items()), f"bank inventory mismatch: {bank['bank']}")
    else:
        args.inputs = args.inputs.resolve()
        args.config = args.config.resolve()
        args.manifests = sorted({p.resolve() for p in args.manifests})
        policy = json.loads(args.config.read_text(encoding="utf-8"))
        modules, overlays = validate_inputs(args.inputs, policy)
        old = check_owned(args.out) if args.out.exists() else None
        args.out.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".sxw-promotion-", dir=args.out.parent))
        try:
            result = generate(stage, args, policy, modules, overlays)
            backup = None
            if old is not None:
                require(check_owned(args.out) == old, "published output changed during generation")
                backup = stage.with_name(stage.name + "-previous")
                args.out.rename(backup)
            else:
                require(not args.out.exists(), "output appeared during generation")
            try:
                stage.rename(args.out)
            except OSError:
                if backup:
                    backup.rename(args.out)
                raise
            if backup:
                print(f"previous promotion output preserved at {backup}", flush=True)
        except Exception:
            print(f"generation failed; diagnostic staging preserved at {stage}", file=sys.stderr)
            raise
    print(json.dumps({"output": str(args.out), "banks": len(result["banks"]),
                      "dispatch_rows": sum(b["dispatch_rows"] for b in result["banks"]),
                      "seeds_without_dispatch": sum(len(b["seeds_without_dispatch"]) for b in result["banks"]),
                      "cmake": result["cmake"]}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, tomllib.TOMLDecodeError) as exc:
        print(f"promotion error: {exc}", file=sys.stderr)
        raise SystemExit(1)
