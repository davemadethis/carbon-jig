"""Mechanical code & test AST/symbol checks (C1-C2, T1-T4) + brace-accurate C KSF."""
from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from .core import flatten_systems, matches_any, worktrees_root

IMPURE_PY_MODULES = {
    "socket", "ssl", "http", "urllib", "subprocess", "sqlite3",
    "random", "secrets", "time", "datetime", "tkinter", "ctypes",
}
IMPURE_TS_GLOBALS = {
    "Date", "fetch", "XMLHttpRequest", "WebSocket", "EventSource",
    "setTimeout", "setInterval", "setImmediate", "crypto", "window", "navigator",
}
IMPURE_C_HEADERS_RE = re.compile(
    r'^\s*#\s*include\s*[<"](?:stm32|nrf|esp_|freertos/|zephyr/drivers/|driver/|hal_)',
    re.M,
)
TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+\.(?:py|c|cc|cpp)|[^/]+_test\.(?:py|c|cc|cpp|go|rs)|[^/]+\.(?:test|spec)\.[jt]sx?|smoke\.py)$"
)
HELPER_DIR_PARTS = {"helpers", "fixtures", "traces", "stub", "lvgl_stub", "setups", "node_modules", "dist", "build", "out"}
PRODUCT_CODE_EXTS = {".py", ".ts", ".tsx", ".js", ".mjs", ".c", ".cc", ".cpp", ".rs", ".go"}
TOOLING_ROOTS = ("scripts/", "tools/", "ci/", "tests/", "test/", "plugin/")

PY_ASSERT_CALLS = {
    "assertEqual", "assertNotEqual", "assertTrue", "assertFalse", "assertIs",
    "assertIsNone", "assertIsNotNone", "assertIn", "assertNotIn", "assertRaises",
    "assertAlmostEqual", "assertGreater", "assertLess", "fail",
}
C_ASSERT_RE = re.compile(
    r"\b(?:assert|TEST_ASSERT\w*|ASSERT_\w+|EXPECT_\w+|CHECK\w*|FAIL\w*|exit\s*\(\s*[1-9])\b"
)
TS_ASSERT_RE = re.compile(r"\b(?:expect|assert)\s*(?:\.\w+)?\s*\(")
STAMP_NAME_RE = re.compile(
    r"^(?:[A-Z0-9_]+_)?(?:LAYOUT_VERSION|SCHEMA_VERSION|HEADER_MAGIC|FOOTER_MAGIC|PROTOCOL_VERSION)$"
)


def _iter_repo_files(root: Path) -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(p.startswith(".") or p in {"node_modules", "__pycache__", "build", "dist", "out", "target"} for p in rel_parts):
            continue
        out.append((path, path.relative_to(root).as_posix()))
    return out


def _strip_c_comments(code: str) -> str:
    return re.sub(r"//.*|/\*[\s\S]*?\*/", lambda m: "\n" * m.group(0).count("\n"), code)


def _iter_c_functions(code: str):
    clean = _strip_c_comments(code)
    sig_re = re.compile(r"(?:^|\n)[^\n;{}]*?\b([A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{")
    pos = 0
    while m := sig_re.search(clean, pos):
        name = m.group(1)
        if name in {"if", "for", "while", "switch"}:
            pos = m.end()
            continue
        brace_start = m.end() - 1
        depth, idx = 1, m.end()
        while idx < len(clean) and depth > 0:
            if clean[idx] == "{":
                depth += 1
            elif clean[idx] == "}":
                depth -= 1
            idx += 1
        line = clean.count("\n", 0, m.start()) + 1
        yield name, line, clean[brace_start + 1 : idx - 1]
        pos = idx


def run_code_and_test_lint(root: Path, systems_doc: dict[str, Any]) -> list[str]:
    """Run C1, C2, T1, T2, and T3 checks across the repository."""
    errors: list[str] = []
    flat = flatten_systems(systems_doc)
    files = _iter_repo_files(root)

    # 0. System schema sanity: every system must declare page, code, tests
    for sname, cfg in flat.items():
        for key in ("page", "code", "tests"):
            if key not in cfg or (key in {"code", "tests"} and not cfg[key]):
                errors.append(f"systems.json: system '{sname}' has empty or missing '{key}'")

    # C2: Every product source file belongs to a system
    all_claimed_code: list[str] = []
    all_claimed_tests: list[str] = []
    for cfg in flat.values():
        all_claimed_code.extend(cfg.get("code", []))
        all_claimed_tests.extend(cfg.get("tests", []))

    if flat:
        for path, rel in files:
            if path.suffix not in PRODUCT_CODE_EXTS:
                continue
            if TEST_FILE_RE.search(rel) or rel.startswith(TOOLING_ROOTS):
                continue
            if not matches_any(rel, all_claimed_code) and not matches_any(rel, all_claimed_tests):
                errors.append(f"{rel} C2: product source file claimed by no system in .cjig/systems.json")

    # C1: Cross-system private imports, "pure": true boundaries, and declarative forbid_imports
    for sys_name, cfg in flat.items():
        is_pure = bool(cfg.get("pure", False))
        code_globs = cfg.get("code", [])
        forbid_patterns = cfg.get("forbid_imports", [])
        for path, rel in files:
            if not matches_any(rel, code_globs) or TEST_FILE_RE.search(rel):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")

            for fpat in forbid_patterns:
                for m in re.finditer(fpat, text):
                    ln = text.count("\n", 0, m.start()) + 1
                    errors.append(f"{rel}:{ln} C1 ({sys_name}): matches forbidden pattern '{fpat}'")

            for m in re.finditer(r"(?:from|import)\s+([A-Za-z0-9_./\"'@-]+)", text):
                spec = m.group(1).strip("\"'")
                parts = [p for p in re.split(r"[./]", spec) if p]
                if any(p.startswith("_") and p not in {"__init__", "__future__"} for p in parts):
                    cand = "/".join(parts) + ".py"
                    if not spec.startswith(".") and not matches_any(cand, code_globs):
                        ln = text.count("\n", 0, m.start()) + 1
                        errors.append(f"{rel}:{ln} C1: imports private module '{spec}' across system boundary")

            if not is_pure:
                continue

            if path.suffix == ".py":
                try:
                    tree = ast.parse(text, filename=rel)
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            if alias.name.split(".")[0] in IMPURE_PY_MODULES:
                                errors.append(f"{rel}:{node.lineno} C1 (pure:{sys_name}): imports '{alias.name}'")
                    elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                        if node.module.split(".")[0] in IMPURE_PY_MODULES:
                            errors.append(f"{rel}:{node.lineno} C1 (pure:{sys_name}): imports from '{node.module}'")
            elif path.suffix in {".ts", ".tsx", ".js", ".mjs"}:
                stripped = re.sub(r"//.*|/\*[\s\S]*?\*/", "", text)
                for g in IMPURE_TS_GLOBALS:
                    for m in re.finditer(rf"(?<![.\w]){re.escape(g)}\b", stripped):
                        ln = stripped.count("\n", 0, m.start()) + 1
                        errors.append(f"{rel}:{ln} C1 (pure:{sys_name}): uses impure global '{g}'")
                for m in re.finditer(r"\bMath\.random\b", stripped):
                    ln = stripped.count("\n", 0, m.start()) + 1
                    errors.append(f"{rel}:{ln} C1 (pure:{sys_name}): uses Math.random")
            elif path.suffix in {".c", ".h", ".cc", ".cpp", ".hpp"}:
                for m in IMPURE_C_HEADERS_RE.finditer(text):
                    ln = text.count("\n", 0, m.start()) + 1
                    errors.append(f"{rel}:{ln} C1 (pure:{sys_name}): includes hardware/RTOS header in pure module")

    # T1 & T2: Non-vacuous tests + no orphan tests
    source_files_for_t3: list[Path] = []
    for path, rel in files:
        if not TEST_FILE_RE.search(rel):
            if path.suffix in {".py", ".h", ".ts"}:
                source_files_for_t3.append(path)
            continue
        if set(path.relative_to(root).parts) & HELPER_DIR_PARTS:
            continue

        if flat and rel.startswith(("tests/", "test/")) and not matches_any(rel, all_claimed_tests):
            errors.append(f"{rel} T2: test file claimed by no system in .cjig/systems.json")

        text = path.read_text(encoding="utf-8", errors="ignore")
        if path.suffix in {".c", ".cc", ".cpp"}:
            for m in re.finditer(r'^\s*#\s*include\s+"([^"]+\.c)"', text, re.M):
                ln = text.count("\n", 0, m.start()) + 1
                errors.append(f"{rel}:{ln} T1: test includes implementation file '{m.group(1)}' directly")
            all_funcs = list(_iter_c_functions(text))
            helpers_with_assert = {n for n, _, b in all_funcs if C_ASSERT_RE.search(b)}
            for name, line, body in all_funcs:
                is_test = name.startswith("test_") or name in {"TEST", "TEST_F"}
                has_printf_fail = bool(re.search(r'printf\s*\(\s*"[^"]*(?:fail|bad|incorrect|error)', body, re.I))
                calls_helper = any(re.search(rf"\b{re.escape(h)}\s*\(", body) for h in helpers_with_assert if h != name)
                if (is_test or has_printf_fail) and not C_ASSERT_RE.search(body) and not calls_helper:
                    if is_test and any(re.search(rf"\b{re.escape(o)}\s*\(", body) for o, _, _ in all_funcs if o != name) and not has_printf_fail:
                        continue
                    errors.append(f"{rel}:{line} T1: '{name}' has no failure-propagating assertion")
        elif path.suffix == ".py":
            try:
                tree = ast.parse(text, filename=rel)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                    has_assert = any(
                        isinstance(sub, ast.Assert)
                        or (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr in PY_ASSERT_CALLS)
                        or (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id.startswith(("assert", "check_")))
                        for sub in ast.walk(node)
                    )
                    if not has_assert:
                        errors.append(f"{rel}:{node.lineno} T1: '{node.name}' executes no assertion")
        elif path.suffix in {".ts", ".tsx", ".js", ".mjs"}:
            if not TS_ASSERT_RE.search(text):
                errors.append(f"{rel}:1 T1: test file contains no expect(...) or assert(...) calls")

    # T3: Hardcoded structural stamps in tests
    stamps: dict[str, tuple[str, str]] = {}
    for src in source_files_for_t3:
        srel = src.relative_to(root).as_posix()
        stxt = src.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(
            r"^\s*(?:#define\s+([A-Z0-9_]+)\s+(0x[0-9A-Fa-f]+U?|\d{2,})|(?:export\s+const\s+)?([A-Z0-9_]+)\s*=\s*(0x[0-9A-Fa-f]+|\d{2,}))",
            stxt,
            re.M,
        ):
            cname = m.group(1) or m.group(3)
            val = (m.group(2) or m.group(4)).rstrip("Uu")
            if STAMP_NAME_RE.match(cname):
                stamps[val] = (cname, srel)

    if stamps:
        for path, rel in files:
            if not TEST_FILE_RE.search(rel):
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if line.lstrip().startswith(("#", "//")):
                    continue
                for val, (cname, srel) in stamps.items():
                    if re.search(rf"(?<![\w.]){re.escape(val)}(?![\w.])", line) and cname not in line:
                        errors.append(f"{rel}:{lineno} T3: hard-codes '{val}' matching {cname} ({srel}); import the constant")

    return errors


ASSERT_LINE_RE = re.compile(r"\b(?:assert\w*|expect|TEST_ASSERT\w*|ASSERT_\w+|EXPECT_\w+)\b")
SKIP_LINE_RE = re.compile(r"\b(?:it\.skip|describe\.skip|test\.skip|pytest\.mark\.skip|unittest\.skip|TEST_IGNORE)\b")


def detect_t4_assertion_shrink(root: Path, base_ref: str) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(root), "diff", "--unified=0", f"{base_ref}..HEAD"],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        return []
    flags: list[str] = []
    cur_file: str | None = None
    removed_asserts = added_asserts = added_skips = 0

    def flush() -> None:
        if cur_file and TEST_FILE_RE.search(cur_file):
            if removed_asserts > added_asserts or added_skips > 0:
                flags.append(
                    f"- [ ] {cur_file} (T4: -{removed_asserts}/+{added_asserts} assertions, +{added_skips} skips): ___"
                )

    for line in proc.stdout.splitlines():
        if line.startswith("+++ b/"):
            flush()
            cur_file = line[6:]
            removed_asserts = added_asserts = added_skips = 0
        elif line.startswith("-") and not line.startswith("---"):
            if ASSERT_LINE_RE.search(line):
                removed_asserts += 1
        elif line.startswith("+") and not line.startswith("+++"):
            if ASSERT_LINE_RE.search(line):
                added_asserts += 1
            if SKIP_LINE_RE.search(line):
                added_skips += 1
    flush()
    return flags


def _parse_jsonc_lenient(raw: str) -> dict[str, Any] | None:
    stripped = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", raw)
    stripped = re.sub(r",\s*([}\]])", r"\1", stripped)
    try:
        val = json.loads(stripped)
        return val if isinstance(val, dict) else None
    except json.JSONDecodeError:
        return None


def check_worktree_globber_hazards(root: Path, config: dict[str, Any] | None = None) -> list[str]:
    """Warn if tsconfig/vitest/jest/eslint configs may traverse .cjig/worktrees/<job>/."""
    wt_root = worktrees_root(root, config)
    try:
        wt_rel = wt_root.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return []
    wt_top_dir = wt_rel.split("/", 1)[0]

    warnings: list[str] = []
    wt_resolved = wt_root.resolve()
    for path, rel in _iter_repo_files(root):
        if not wt_resolved.is_relative_to(path.parent.resolve()):
            continue
        name = path.name
        if re.match(r"^tsconfig(?:\.[^/]+)?\.json$", name):
            doc = _parse_jsonc_lenient(path.read_text(encoding="utf-8", errors="ignore"))
            if doc is None:
                continue
            if isinstance(doc.get("files"), list) and "include" not in doc:
                continue
            excludes = [str(x) for x in doc.get("exclude", []) if isinstance(x, str)]
            has_exclude = any(
                ex.rstrip("/") in {wt_top_dir, wt_rel, f"**/{wt_top_dir}"}
                or ex in {f"{wt_top_dir}/**", f"{wt_rel}/**", f"**/{wt_top_dir}/**"}
                for ex in excludes
            )
            if not has_exclude:
                warnings.append(
                    f"warning: '{rel}' lacks '{wt_top_dir}' in \"exclude\" (open worktrees in {wt_rel}/ may be traversed by tsc)"
                )
        elif re.match(r"^(?:vitest|jest|eslint)\.config\.[A-Za-z0-9]+$", name):
            txt = path.read_text(encoding="utf-8", errors="ignore")
            if wt_top_dir not in txt and wt_rel not in txt:
                warnings.append(
                    f"warning: '{rel}' lacks '{wt_top_dir}' ignore pattern (open worktrees in {wt_rel}/ may be traversed)"
                )
    return warnings
