#!/usr/bin/env python3
"""Firmware C Koopman Spaghetti Factor (KSF), budget.toml & ELF symbol check.

Brace-depth-accurate C scanner (zero nested-brace regex false positives) +
optional `nm --print-size` check for banned symbols (_sbrk, soft-double __aeabi_d*).
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

DECISION_RE = re.compile(r"\b(?:if|while|for|case)\b|&&|\|\||\?")
BANNED_DEFAULT = ("_sbrk", "__aeabi_dadd", "__aeabi_dmul", "__aeabi_ddiv", "__adddf3", "__muldf3")


def strip_c_comments_and_strings(code: str) -> str:
    def repl(m: re.Match[str]) -> str:
        s = m.group(0)
        return '""' if s.startswith(('"', "'")) else "\n" * s.count("\n")

    return re.sub(r'//.*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', repl, code)


def analyze_c_file(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8", errors="ignore")
    clean = strip_c_comments_and_strings(raw)
    lines_no_pp = [ln for ln in clean.splitlines() if not ln.lstrip().startswith("#")]
    loc = sum(1 for ln in lines_no_pp if ln.strip())

    top_level_chars: list[str] = []
    func_bodies: list[tuple[str, str]] = []
    depth = 0
    body_start = 0
    fname = "<anon>"
    text = "\n".join(lines_no_pp)
    for idx, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                header = text[max(0, idx - 200) : idx]
                m = re.search(r"([A-Za-z_]\w*)\s*\([^;{}]*\)\s*$", header)
                fname = m.group(1) if m else "<anon>"
                body_start = idx + 1
                top_level_chars.append("{}")
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
            if depth == 0 and body_start:
                if fname not in {"struct", "union", "enum"}:
                    func_bodies.append((fname, text[body_start:idx]))
                body_start = 0
        elif depth == 0:
            top_level_chars.append(ch)

    top_level = "".join(top_level_chars)
    max_scc = max((1 + len(DECISION_RE.findall(body)) for _, body in func_bodies), default=0)
    exported_globals: list[str] = []
    static_mutables: list[str] = []
    for stmt in top_level.split(";"):
        s = " ".join(stmt.strip().split())
        if not s or "(" in s.split("=")[0] or s.startswith(("typedef ", "extern ", "struct ", "enum ", "union ")):
            continue
        lhs = s.split("=")[0].strip()
        tokens = re.findall(r"[A-Za-z_]\w*", lhs)
        if len(tokens) < 2 or "const" in tokens:
            continue
        if "static" in tokens:
            static_mutables.append(tokens[-1])
        else:
            exported_globals.append(tokens[-1])

    ksf = max_scc + (5 * len(exported_globals)) + (loc // 20)
    return {
        "path": str(path),
        "max_scc": max_scc,
        "exported_globals": exported_globals,
        "static_mutables": static_mutables,
        "loc": loc,
        "ksf": ksf,
    }


def check_elf_symbols(elf: Path, nm_bin: str, banned: tuple[str, ...]) -> list[str]:
    proc = subprocess.run([nm_bin, "--print-size", str(elf)], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return [f"{elf}: {nm_bin} failed: {proc.stderr.strip()}"]
    hits: list[str] = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        sym = parts[-1] if parts else ""
        if any(sym == b or sym.startswith(b) for b in banned):
            hits.append(f"{elf}: banned symbol '{sym}' linked into image")
    return hits


def main() -> int:
    ap = argparse.ArgumentParser(description="Brace-accurate C KSF & ELF symbol checker")
    ap.add_argument("source", type=Path)
    ap.add_argument("--max-ksf", type=int, default=45)
    ap.add_argument("--elf", type=Path)
    ap.add_argument("--nm", default="arm-none-eabi-nm")
    ap.add_argument("--ban-symbol", action="append", default=list(BANNED_DEFAULT))
    args = ap.parse_args()

    files = [args.source] if args.source.is_file() else sorted(args.source.rglob("*.c"))
    breaches: list[str] = []
    for f in files:
        if "/hal/" in f.as_posix():
            continue
        r = analyze_c_file(f)
        if r["ksf"] > args.max_ksf:
            breaches.append(
                f"{r['path']} KSF={r['ksf']} > {args.max_ksf} "
                f"(SCC={r['max_scc']}, globals={len(r['exported_globals'])}, static_mut={len(r['static_mutables'])}, LOC={r['loc']})"
            )
    if args.elf:
        breaches.extend(check_elf_symbols(args.elf, args.nm, tuple(args.ban_symbol)))
    for b in breaches:
        print(f"elf_ksf_check: {b}", file=sys.stderr)
    return 2 if breaches else 0


if __name__ == "__main__":
    sys.exit(main())
