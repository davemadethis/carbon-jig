"""Shared ~/.config/jig/repos.json registry, cross-repo staging, and tool feedback loop."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import unicodedata
from pathlib import Path
from typing import Any, Callable

from .core import CjigError, die, find_git_roots, run_git, state_dir, write_json

KINDS = (
    "spec",
    "doc",
    "decisions",
    "user-story",
    "feature-request",
    "feedback",
    "roadmap",
    "pin-bump",
)
HEADER_KEYS = (
    "staged",
    "target",
    "kind",
    "change",
    "destination",
    "source",
    "status",
)
VALID_CHANGES = {"new", "update", "append", "amend", "replace"}
PROSE_DEST_KINDS = {"feedback", "user-story", "feature-request"}


def repos_file() -> Path:
    raw = os.environ.get("JIG_CONFIG", "").strip()
    if raw:
        cand = Path(raw).expanduser()
        if cand.suffix == ".json" or cand.is_file():
            return cand
        return cand / "repos.json"
    xdg = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))).expanduser()
    return xdg / "jig" / "repos.json"


def feedback_dir() -> Path:
    return repos_file().parent / "feedback"


def _fold_punct(name: str) -> str:
    norm = unicodedata.normalize("NFKD", name)
    ascii_only = "".join(ch for ch in norm if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", ascii_only.lower())


def inspect_checkout_meta(checkout: Path) -> dict[str, str]:
    """Read live tool, kind, and board name from a checkout without mutating repos.json."""
    candidates = [
        ("cjig", checkout / ".cjig" / "config.json"),
        ("jig", checkout / ".jig" / "process" / "config.json"),
        ("jig", checkout / ".jig" / "config.json"),
    ]
    for tool, cfg_fp in candidates:
        if cfg_fp.is_file():
            try:
                cfg = json.loads(cfg_fp.read_text(encoding="utf-8"))
                if isinstance(cfg, dict):
                    kind = str(cfg.get("kind", "") or "").strip()
                    if not kind:
                        if (checkout / ".cjig" / "para.json").is_file() or (checkout / ".jig" / "process" / "para.json").is_file():
                            kind = "para"
                        else:
                            kind = "standalone"
                    return {
                        "tool": tool,
                        "kind": kind,
                        "board_name": str(cfg.get("name", "") or "").strip(),
                    }
            except json.JSONDecodeError:
                pass
    return {"tool": "none", "kind": "plain", "board_name": ""}


def _load_repos_envelope() -> tuple[str, dict[str, Any], dict[str, dict[str, Any]]]:
    rf = repos_file()
    if not rf.is_file():
        return "flat", {}, {}
    try:
        raw = json.loads(rf.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CjigError(f"{rf}: invalid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise CjigError(f"{rf}: top-level JSON value must be an object")

    if "repos" in raw and isinstance(raw["repos"], dict) and "path" not in raw["repos"]:
        mode = "wrapped"
        meta = {k: v for k, v in raw.items() if k != "repos"}
        src_entries = raw["repos"]
    else:
        mode = "flat"
        meta = {}
        src_entries = {}
        for k, v in raw.items():
            if isinstance(v, dict) and "path" in v:
                src_entries[k] = v
            elif isinstance(v, str):
                src_entries[k] = {"path": v}
            else:
                meta[k] = v

    entries: dict[str, dict[str, Any]] = {}
    for k, v in src_entries.items():
        if isinstance(v, dict):
            copied = dict(v)
            copied.pop("kind", None)
            entries[str(k)] = copied
        elif isinstance(v, str):
            entries[str(k)] = {"path": v}
    return mode, meta, entries


def load_repos() -> dict[str, dict[str, Any]]:
    _, _, entries = _load_repos_envelope()
    return entries


def save_repos(entries: dict[str, dict[str, Any]], mode: str | None = None, meta: dict[str, Any] | None = None) -> None:
    rf = repos_file()
    if mode is None or meta is None:
        cur_mode, cur_meta, _ = _load_repos_envelope()
        mode = mode or cur_mode
        meta = cur_meta if meta is None else meta

    clean_entries: dict[str, dict[str, Any]] = {}
    for name, entry in entries.items():
        ed = dict(entry)
        ed.pop("kind", None)
        clean_entries[name] = ed

    out_doc = {**meta, "repos": clean_entries} if mode == "wrapped" else {**meta, **clean_entries}
    write_json(rf, out_doc)


def resolve_repo_query(
    query: str,
    entries: dict[str, dict[str, Any]] | None = None,
    *,
    strict_near_miss: bool = True,
) -> tuple[str, dict[str, Any]] | None:
    """Match repo name case-insensitively across names, aliases, and checkout config name."""
    if entries is None:
        entries = load_repos()
    q = query.strip()
    if not q:
        return None
    q_low = q.lower()

    # Pass 1: exact case-insensitive match on listed key, aliases, or checkout board name
    board_names: dict[str, str] = {}
    for name, entry in entries.items():
        if name.lower() == q_low:
            return name, entry
        aliases = [str(a) for a in entry.get("aliases", []) if isinstance(a, str)]
        if any(a.lower() == q_low for a in aliases):
            return name, entry
        raw_p = str(entry.get("path", "") or "").strip()
        if raw_p:
            cp = Path(raw_p).expanduser()
            if cp.is_dir():
                bname = inspect_checkout_meta(cp)["board_name"]
                board_names[name] = bname
                if bname and bname.lower() == q_low:
                    return name, entry

    # Pass 2: punctuation/diacritic near-miss refusal (e.g. MyApp vs my-app)
    if strict_near_miss:
        q_fold = _fold_punct(q)
        if q_fold:
            for name, entry in entries.items():
                cands = [name, *[str(a) for a in entry.get("aliases", []) if isinstance(a, str)]]
                if board_names.get(name):
                    cands.append(board_names[name])
                if any(_fold_punct(c) == q_fold for c in cands if c):
                    raise CjigError(
                        f"near-miss repo name '{q}': registered as '{name}' "
                        f"(use '{name}' or add an alias via 'cjig repos alias {name} {q}')"
                    )
    return None


def repo_path(name: str, *, strict_near_miss: bool = False) -> Path | None:
    found = resolve_repo_query(name, strict_near_miss=strict_near_miss)
    if found is None:
        return None
    raw_p = str(found[1].get("path", "") or "").strip()
    if not raw_p:
        return None
    p = Path(raw_p).expanduser()
    return p.resolve() if p.exists() else p


def names_this_repo(target: str, main_top: Path) -> bool:
    t_low = target.strip().lower()
    if not t_low:
        return False
    known: set[str] = {main_top.name.lower()}
    meta = inspect_checkout_meta(main_top)
    if meta["board_name"]:
        known.add(meta["board_name"].lower())
    try:
        entries = load_repos()
    except CjigError:
        entries = {}
    for name, entry in entries.items():
        raw_p = str(entry.get("path", "") or "").strip()
        if raw_p:
            ep = Path(raw_p).expanduser()
            if ep.exists() and ep.resolve() == main_top.resolve():
                known.add(name.lower())
                for a in entry.get("aliases", []):
                    if isinstance(a, str):
                        known.add(a.lower())
    return t_low in known


def cmd_repos(args: argparse.Namespace) -> int:
    action = args.repos_cmd or "list"
    mode, meta, entries = _load_repos_envelope()

    if action == "list":
        if not entries:
            print(f"No repositories registered in {repos_file()}.")
        else:
            for name in sorted(entries):
                entry = entries[name]
                raw_p = str(entry.get("path", "") or "")
                p = Path(raw_p).expanduser()
                exists = p.is_dir()
                info = inspect_checkout_meta(p) if exists else {"tool": "missing", "kind": "missing", "board_name": ""}
                aliases = entry.get("aliases") or []
                alias_str = f" (aliases: {', '.join(str(a) for a in aliases)})" if aliases else ""
                status_tag = "" if exists else " [missing]"
                print(f"  {name}: {raw_p} [{info['tool']}:{info['kind']}]{alias_str}{status_tag}")
        if repo_path("carbon-jig", strict_near_miss=False) is None:
            print("tool reports wait in ~/.config/jig/feedback while the carbon-jig repo isn't registered")
        return 0

    if action == "which":
        if not args.arg1:
            die("usage: cjig repos which <name>")
        matched = resolve_repo_query(args.arg1, entries, strict_near_miss=True)
        if matched is None:
            die(f"repository '{args.arg1}' is not registered in {repos_file()}")
        raw_p = str(matched[1].get("path", "") or "")
        p = Path(raw_p).expanduser()
        if not p.is_dir():
            die(f"registered path for '{matched[0]}' does not exist: {raw_p}")
        print(str(p.resolve()))
        return 0

    if action == "add":
        if not args.arg1:
            die("usage: cjig repos add <name> [path]")
        name = args.arg1.strip()
        raw_target = args.arg2 or "."
        target_p = Path(raw_target).expanduser().resolve()
        if not target_p.is_dir():
            die(f"directory does not exist: {target_p}")
        existing = resolve_repo_query(name, entries, strict_near_miss=True)
        if existing is not None and existing[0] != name:
            die(f"'{name}' already resolves to registered repo '{existing[0]}'")
        prev = dict(entries.get(name, {}))
        prev["path"] = str(target_p)
        entries[name] = prev
        save_repos(entries, mode, meta)
        print(f"cjig: registered '{name}' -> {target_p}")
        return 0

    if action == "rename":
        if not args.arg1 or not args.arg2:
            die("usage: cjig repos rename <old> <new>")
        matched = resolve_repo_query(args.arg1, entries, strict_near_miss=True)
        if matched is None:
            die(f"repository '{args.arg1}' is not registered")
        old_key, entry = matched
        new_key = args.arg2.strip()
        if new_key != old_key:
            collision = resolve_repo_query(new_key, {k: v for k, v in entries.items() if k != old_key}, strict_near_miss=True)
            if collision is not None:
                die(f"cannot rename to '{new_key}': collides with '{collision[0]}'")
            entries.pop(old_key)
            entries[new_key] = entry
            save_repos(entries, mode, meta)
        print(f"cjig: renamed '{old_key}' -> '{new_key}'")
        return 0

    if action == "remove":
        if not args.arg1:
            die("usage: cjig repos remove <name>")
        matched = resolve_repo_query(args.arg1, entries, strict_near_miss=True)
        if matched is None:
            die(f"repository '{args.arg1}' is not registered")
        entries.pop(matched[0])
        save_repos(entries, mode, meta)
        print(f"cjig: removed '{matched[0]}'")
        return 0

    if action == "alias":
        if not args.arg1 or not args.arg2:
            die("usage: cjig repos alias <name> <alias> [--remove]")
        matched = resolve_repo_query(args.arg1, entries, strict_near_miss=True)
        if matched is None:
            die(f"repository '{args.arg1}' is not registered")
        key, entry = matched
        alias = args.arg2.strip()
        cur_aliases = [str(a) for a in entry.get("aliases", []) if isinstance(a, str)]
        if args.remove_alias:
            cur_aliases = [a for a in cur_aliases if a.lower() != alias.lower()]
            if cur_aliases:
                entry["aliases"] = cur_aliases
            else:
                entry.pop("aliases", None)
            save_repos(entries, mode, meta)
            print(f"cjig: removed alias '{alias}' from '{key}'")
            return 0
        other_entries = {k: v for k, v in entries.items() if k != key}
        collision = resolve_repo_query(alias, other_entries, strict_near_miss=True)
        if collision is not None:
            die(f"alias '{alias}' collides with registered repo '{collision[0]}'")
        if not any(a.lower() == alias.lower() for a in cur_aliases):
            cur_aliases.append(alias)
        entry["aliases"] = cur_aliases
        save_repos(entries, mode, meta)
        print(f"cjig: added alias '{alias}' -> '{key}'")
        return 0

    die(f"unknown repos subcommand '{action}'")
    return 2


def _strip_inline_yaml_comment(val: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(val):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or val[idx - 1].isspace():
                return val[:idx].rstrip()
    return val.strip()


def _unquote_yaml_scalar(val: str) -> str:
    s = _strip_inline_yaml_comment(val)
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _parse_after_value(raw: str | list[str]) -> list[str]:
    if isinstance(raw, list):
        tokens = [str(x).strip() for x in raw]
    else:
        s = _strip_inline_yaml_comment(raw)
        if s.startswith("[") and s.endswith("]"):
            s = s[1:-1]
        tokens = [_unquote_yaml_scalar(tok) for tok in s.split(",")]
    out: list[str] = []
    for tok in tokens:
        clean = tok.strip()
        if not clean:
            continue
        norm = clean if clean.endswith(".md") else f"{clean}.md"
        if norm not in out:
            out.append(norm)
    return out


def _is_safe_relative_dest(dest: str) -> bool:
    if not dest or dest.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", dest):
        return False
    if any(ch.isspace() for ch in dest) or any(ch in dest for ch in "*?:;<>|\"'\\"):
        return False
    parts = dest.rstrip("/").split("/")
    if not parts or any(p in {"", ".", ".."} for p in parts):
        return False
    return True


def read_staged(path: Path) -> dict[str, Any]:
    """Parse and validate a staged Markdown file's YAML header and body."""
    if not path.is_file():
        raise CjigError(f"staged file not found: {path}")
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        raise CjigError(f"{path.name}: missing opening '---' YAML frontmatter")

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise CjigError(f"{path.name}: missing closing '---' YAML frontmatter")

    headers: dict[str, Any] = {}
    cur_list_key: str | None = None
    for ln in lines[1:end_idx]:
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if cur_list_key and re.match(r"^\s*-\s+", ln):
            item_val = _unquote_yaml_scalar(re.sub(r"^\s*-\s+", "", ln))
            headers.setdefault(cur_list_key, []).append(item_val)
            continue
        cur_list_key = None
        if ":" not in ln:
            raise CjigError(f"{path.name}: malformed YAML header line '{ln}'")
        key, val_part = ln.split(":", 1)
        k = key.strip()
        v = _strip_inline_yaml_comment(val_part)
        if not k:
            raise CjigError(f"{path.name}: empty header key")
        if v == "":
            headers[k] = []
            cur_list_key = k
        else:
            headers[k] = _unquote_yaml_scalar(v)

    for req in HEADER_KEYS:
        val = headers.get(req)
        if val is None or (isinstance(val, str) and not val.strip()) or val == []:
            if req == "from":
                raise CjigError(f"{path.name}: no from: a report names the repo it came from")
            raise CjigError(f"{path.name}: missing required header '{req}'")

    if str(headers["staged"]).lower() != "true":
        raise CjigError(f"{path.name}: 'staged' must be 'true' (got '{headers['staged']}')")
    if str(headers["status"]).lower() != "staged":
        raise CjigError(f"{path.name}: 'status' must be 'staged' (got '{headers['status']}')")

    kind = str(headers["kind"]).strip()
    if kind not in KINDS:
        raise CjigError(f"{path.name}: unknown kind '{kind}' (expected one of {', '.join(KINDS)})")

    change = str(headers["change"]).strip()
    if change not in VALID_CHANGES:
        raise CjigError(f"{path.name}: invalid change '{change}'")

    if kind == "feedback":
        frm = headers.get("from")
        if not frm or not str(frm).strip():
            raise CjigError(f"{path.name}: no from: a report names the repo it came from")

    dest = str(headers["destination"]).strip()
    if kind not in PROSE_DEST_KINDS and not _is_safe_relative_dest(dest):
        raise CjigError(
            f"{path.name}: destination '{dest}' must be a safe repo-relative path for kind '{kind}'"
        )

    after_list = _parse_after_value(headers["after"]) if "after" in headers else []
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    if not body.strip():
        raise CjigError(f"{path.name}: staged body is empty")

    return {
        "path": path,
        "name": path.name,
        "headers": headers,
        "target": str(headers["target"]).strip(),
        "kind": kind,
        "change": change,
        "destination": dest,
        "source": str(headers["source"]).strip(),
        "from": str(headers.get("from", "") or "").strip(),
        "cjig_version": str(headers.get("cjig_version", "") or "").strip(),
        "jig_version": str(headers.get("jig_version", "") or "").strip(),
        "after": after_list,
        "body": body,
    }


def target_staging_dir(checkout: Path) -> Path:
    """Detect existing staging directory in order: .cjig/staging, .jig/project/staging, .jig/staging."""
    if (checkout / ".cjig").is_dir():
        d = checkout / ".cjig" / "staging"
        d.mkdir(parents=True, exist_ok=True)
        gi = d / ".gitignore"
        if not gi.exists():
            gi.write_text("*\n", encoding="utf-8")
        return d
    if (checkout / ".jig" / "project").is_dir():
        d = checkout / ".jig" / "project" / "staging"
        d.mkdir(parents=True, exist_ok=True)
        return d
    if (checkout / ".jig").is_dir():
        d = checkout / ".jig" / "staging"
        d.mkdir(parents=True, exist_ok=True)
        return d
    raise CjigError(f"target checkout '{checkout}' has neither .cjig/ nor .jig/ directory")


def map_incoming_destination(dest: str, *, target_is_cjig: bool = True) -> str:
    """Map original jig relative paths onto carbon-jig paths when resolving in a .cjig repo."""
    if not target_is_cjig:
        return dest
    clean = dest.strip()
    exact_map = {
        ".jig/project/roadmap.json": ".cjig/roadmap.json",
        ".jig/roadmap.json": ".cjig/roadmap.json",
        ".jig/roadmap.md": ".cjig/roadmap.json",
        ".jig/process/config.json": ".cjig/config.json",
        ".jig/config.json": ".cjig/config.json",
        ".jig/product/decisions": ".cjig/decisions",
        ".jig/decisions": ".cjig/decisions",
        ".jig/project/specs": ".cjig/specs",
        ".jig/specs": ".cjig/specs",
    }
    if clean in exact_map:
        return exact_map[clean]
    prefix_map = (
        (".jig/project/specs/", ".cjig/specs/"),
        (".jig/specs/", ".cjig/specs/"),
        (".jig/product/decisions/", ".cjig/decisions/"),
        (".jig/decisions/", ".cjig/decisions/"),
        (".jig/process/workarounds/", ".cjig/workarounds/"),
        (".jig/workarounds/", ".cjig/workarounds/"),
        (".jig/product/ideas/", ".cjig/ideas/"),
        (".jig/ideas/", ".cjig/ideas/"),
    )
    for old_pfx, new_pfx in prefix_map:
        if clean.startswith(old_pfx):
            return new_pfx + clean[len(old_pfx) :]
    return clean


def collect_inbound_staged(main_top: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Collect staged files from local staging folders + matching ~/.config/jig/feedback/*.md."""
    items: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_names: set[str] = set()

    local_dirs = [
        main_top / ".cjig" / "staging",
        main_top / ".jig" / "project" / "staging",
        main_top / ".jig" / "staging",
    ]
    for sdir in local_dirs:
        if not sdir.is_dir():
            continue
        for fp in sorted(sdir.glob("*.md")):
            if fp.name in seen_names:
                continue
            try:
                rec = read_staged(fp)
                rec["origin"] = "local"
                items.append(rec)
                seen_names.add(fp.name)
            except CjigError as exc:
                errors.append(str(exc))

    fb = feedback_dir()
    if fb.is_dir():
        for fp in sorted(fb.glob("*.md")):
            if fp.name in seen_names:
                continue
            try:
                rec = read_staged(fp)
                if names_this_repo(rec["target"], main_top):
                    rec["origin"] = "feedback"
                    items.append(rec)
                    seen_names.add(fp.name)
            except CjigError:
                continue

    return items, errors


def batch_order(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[list[str]], list[str]]:
    """Order staged items topologically by 'after', surfacing cycles and cycle-blocked files."""
    by_name = {it["name"]: it for it in items}
    present = set(by_name)
    deps: dict[str, set[str]] = {
        name: {d for d in it.get("after", []) if d in present}
        for name, it in by_name.items()
    }
    ready = sorted([n for n, ds in deps.items() if not ds])
    ordered: list[dict[str, Any]] = []
    resolved_set: set[str] = set()

    while ready:
        cur = ready.pop(0)
        ordered.append(by_name[cur])
        resolved_set.add(cur)
        for other, ds in deps.items():
            if other not in resolved_set and other not in ready and cur in ds:
                if ds.issubset(resolved_set):
                    ready.append(other)
                    ready.sort()

    remaining = sorted(present - resolved_set)
    if not remaining:
        return ordered, [], []

    # Tarjan SCC on remaining subgraph to separate cycle members from cycle-blocked nodes
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)
        for nxt in sorted(deps[node] & set(remaining)):
            if nxt not in indices:
                strongconnect(nxt)
                lowlink[node] = min(lowlink[node], lowlink[nxt])
            elif nxt in on_stack:
                lowlink[node] = min(lowlink[node], indices[nxt])
        if lowlink[node] == indices[node]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == node:
                    break
            sccs.append(sorted(comp))

    for n in remaining:
        if n not in indices:
            strongconnect(n)

    cycles: list[list[str]] = []
    cycle_members: set[str] = set()
    for comp in sccs:
        if len(comp) > 1 or (len(comp) == 1 and comp[0] in deps[comp[0]]):
            cycles.append(comp)
            cycle_members.update(comp)
    cycle_blocked = sorted(set(remaining) - cycle_members)
    return ordered, cycles, cycle_blocked


def load_triage(main_top: Path, common: Path | None = None) -> dict[str, dict[str, Any]]:
    tp = state_dir(main_top, create=False) / "triage.json"
    if not tp.is_file() and common is not None:
        legacy_tp = common / "cjig" / "triage.json"
        if legacy_tp.is_file():
            tp = legacy_tp
    if not tp.is_file():
        return {}
    try:
        doc = json.loads(tp.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except json.JSONDecodeError:
        return {}


def save_triage(main_top: Path, data: dict[str, dict[str, Any]]) -> None:
    write_json(state_dir(main_top, create=True) / "triage.json", data)


def extract_spec_headers(spec_text: str) -> dict[str, Any]:
    """Extract Scope:, After:, Source: lines, and Kept separate from lines from a spec."""
    scope = ""
    after: list[str] = []
    sources: list[str] = []
    kept_separate: list[str] = []
    in_source_block = False

    for ln in spec_text.splitlines():
        s = ln.strip()
        if s.startswith("## "):
            break
        if in_source_block:
            if s.startswith("- "):
                sources.append(s[2:].strip())
                continue
            in_source_block = False
        if m := re.match(r"^Scope:\s*(.+)$", s):
            scope = m.group(1).strip()
        elif m := re.match(r"^After:\s*(.+)$", s):
            after.extend([tok.strip() for tok in m.group(1).split(",") if tok.strip()])
        elif re.match(r"^Source:\s*$", s):
            in_source_block = True
        elif m := re.match(r"^Source:\s*(.+)$", s):
            sources.append(m.group(1).strip())
        elif m := re.match(r"^Kept separate from\s+([^:]+):\s*(.+)$", s):
            kept_separate.append(m.group(1).strip())

    return {
        "scope": scope,
        "after": after,
        "sources": sources,
        "kept_separate": kept_separate,
    }


def extract_spec_touches(spec_text: str) -> list[str]:
    touches: list[str] = []
    in_touches = False
    for ln in spec_text.splitlines():
        s = ln.strip()
        if s.startswith("## "):
            in_touches = s.lower() == "## touches"
            continue
        if in_touches and s.startswith("-"):
            backticked = re.findall(r"`([^`]+)`", s)
            if backticked:
                touches.extend([b.strip() for b in backticked if b.strip()])
            else:
                raw = s.lstrip("-").strip()
                if raw:
                    touches.append(raw)
    return touches


def _spec_ref_matches(ref: str, spec_stem: str) -> bool:
    clean = ref.strip().strip("`")
    return clean in {
        spec_stem,
        f"{spec_stem}.md",
        f".cjig/specs/{spec_stem}.md",
    }


def _touches_overlap(a_list: list[str], b_list: list[str]) -> bool:
    for a in a_list:
        ap = a.rstrip("/")
        for b in b_list:
            bp = b.rstrip("/")
            if ap == bp or ap.startswith(bp + "/") or bp.startswith(ap + "/"):
                return True
    return False


def _verify_provenance_and_overlap(main_top: Path, item: dict[str, Any]) -> None:
    """Verify Source: <source> (staged as <name>) is carried in .cjig/specs/ or .cjig/handoffs/."""
    mark = f"{item['source']} (staged as {item['name']})"
    alt_mark = f"(staged as {item['name']})"
    carrying_specs: list[Path] = []

    specs_dir = main_top / ".cjig" / "specs"
    if specs_dir.is_dir():
        for sp in sorted(specs_dir.glob("*.md")):
            txt = sp.read_text(encoding="utf-8", errors="ignore")
            hdrs = extract_spec_headers(txt)
            for src_line in hdrs["sources"]:
                if src_line == mark or src_line.startswith(mark + ":"):
                    carrying_specs.append(sp)
                    break
            else:
                for ln in txt.splitlines():
                    s = ln.strip()
                    if s == f"Source: {mark}" or s.startswith(f"Source: {mark}:"):
                        carrying_specs.append(sp)
                        break

    carried_in_handoff = False
    handoffs_dir = main_top / ".cjig" / "handoffs"
    if handoffs_dir.is_dir():
        for hp in sorted(handoffs_dir.glob("*.md")):
            htxt = hp.read_text(encoding="utf-8", errors="ignore")
            if "- **Partial:** yes" in htxt:
                continue
            if mark in htxt or (alt_mark in htxt and item["source"] in htxt):
                carried_in_handoff = True
                break

    if not carrying_specs and not carried_in_handoff:
        raise CjigError(
            f"cannot resolve '{item['name']}': no spec in .cjig/specs/ (or completed handoff note) carries "
            f"'Source: {mark}'"
        )

    # Check Touches overlap across waiting specs
    if carrying_specs and specs_dir.is_dir():
        all_specs = sorted(specs_dir.glob("*.md"))
        for csp in carrying_specs:
            ctxt = csp.read_text(encoding="utf-8", errors="ignore")
            chdrs = extract_spec_headers(ctxt)
            ctouches = extract_spec_touches(ctxt)
            if not ctouches:
                continue
            for osp in all_specs:
                if osp == csp:
                    continue
                otxt = osp.read_text(encoding="utf-8", errors="ignore")
                ohdrs = extract_spec_headers(otxt)
                otouches = extract_spec_touches(otxt)
                if _touches_overlap(ctouches, otouches):
                    answered = any(_spec_ref_matches(r, osp.stem) for r in chdrs["kept_separate"]) or any(
                        _spec_ref_matches(r, csp.stem) for r in ohdrs["kept_separate"]
                    )
                    if not answered:
                        raise CjigError(
                            f"spec '{csp.name}' overlaps Touches with waiting spec '{osp.name}'; "
                            f"consolidate or add 'Kept separate from .cjig/specs/{osp.name}: <reason>'"
                        )


def _locate_staged_by_arg(main_top: Path, arg: str) -> dict[str, Any]:
    cand_path = Path(arg)
    if cand_path.is_file():
        rec = read_staged(cand_path.resolve())
        rec["origin"] = "feedback" if cand_path.resolve().parent == feedback_dir().resolve() else "local"
        return rec
    want = arg if arg.endswith(".md") else f"{arg}.md"
    items, errs = collect_inbound_staged(main_top)
    for it in items:
        if it["name"] == want:
            return it
    for e in errs:
        if e.startswith(f"{want}:"):
            raise CjigError(e)
    raise CjigError(f"staged file not found: {arg}")


def resolve_staged_dep_to_spec_stem(main_top: Path, dep_name: str) -> str:
    """Resolve an upstream staged filename (e.g. 01-core-a.md) to its landed spec stem (e.g. core-a)."""
    want_mark = f"(staged as {dep_name})"
    specs_dir = main_top / ".cjig" / "specs"
    if specs_dir.is_dir():
        for sp in sorted(specs_dir.glob("*.md")):
            if want_mark in sp.read_text(encoding="utf-8", errors="ignore"):
                return sp.stem
    handoffs_dir = main_top / ".cjig" / "handoffs"
    if handoffs_dir.is_dir():
        for hp in sorted(handoffs_dir.glob("*.md")):
            htxt = hp.read_text(encoding="utf-8", errors="ignore")
            if want_mark in htxt:
                if m := re.search(r"^-\s+\*\*Spec:\*\*\s*(\S+)\s*$", htxt, re.M):
                    return Path(m.group(1).strip()).stem
    return dep_name[:-3] if dep_name.endswith(".md") else dep_name


def _map_outgoing_destination_for_jig(dest: str, dst_staging_dir: Path) -> str:
    clean = dest.strip()
    posix_dir = dst_staging_dir.as_posix()
    if "/.jig/project/staging" in posix_dir:
        exact = {
            ".cjig/roadmap.json": ".jig/project/roadmap.json",
            ".cjig/config.json": ".jig/process/config.json",
            ".cjig/decisions": ".jig/product/decisions",
            ".cjig/specs": ".jig/project/specs",
        }
        if clean in exact:
            return exact[clean]
        prefixes = (
            (".cjig/specs/", ".jig/project/specs/"),
            (".cjig/decisions/", ".jig/product/decisions/"),
            (".cjig/workarounds/", ".jig/process/workarounds/"),
            (".cjig/ideas/", ".jig/product/ideas/"),
        )
        for old_p, new_p in prefixes:
            if clean.startswith(old_p):
                return new_p + clean[len(old_p) :]
    elif "/.jig/staging" in posix_dir:
        if clean.startswith(".cjig/"):
            return ".jig/" + clean[len(".cjig/") :]
    return clean


def _rewrite_frontmatter_destination(raw_text: str, new_dest: str) -> str:
    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return raw_text
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            break
        if re.match(r"^destination:\s*", lines[idx]):
            lines[idx] = f"destination: {new_dest}"
            break
    return "\n".join(lines).rstrip() + "\n"


def _inject_spec_provenance(body: str, item: dict[str, Any], *, after_stems: list[str] | None = None) -> str:
    mark = f"{item['source']} (staged as {item['name']})"
    resolved_after = (
        after_stems
        if after_stems is not None
        else [a[:-3] if a.endswith(".md") else a for a in item.get("after", [])]
    )
    lines = body.splitlines()
    has_mark = f"(staged as {item['name']})" in body
    has_after = bool(re.search(r"^After:\s*\S+", body, re.M))

    insert_at = 1 if lines and lines[0].startswith("# ") else 0
    while insert_at < len(lines) and (
        not lines[insert_at].strip()
        or lines[insert_at].startswith(("Scope:", "After:", "Kept separate from "))
    ):
        insert_at += 1

    additions: list[str] = []
    if resolved_after and not has_after:
        additions.append(f"After: {', '.join(resolved_after)}")
    if not has_mark:
        additions.append(f"Source: {mark}")
    if not additions:
        return body if body.endswith("\n") else body + "\n"

    prefix = lines[:insert_at]
    suffix = lines[insert_at:]
    if prefix and prefix[-1].strip() != "" and not prefix[-1].startswith(("Scope:", "After:", "Kept separate from ")):
        prefix.append("")
    merged = [*prefix, *additions, *( [""] if suffix and suffix[0].strip() != "" else [] ), *suffix]
    return "\n".join(merged).rstrip() + "\n"


def _unlink_staged_file(main_top: Path, fp: Path) -> None:
    try:
        rel = fp.resolve().relative_to(main_top.resolve()).as_posix()
        is_tracked = run_git(main_top, "ls-files", "--error-unmatch", rel).returncode == 0
        if is_tracked:
            run_git(main_top, "rm", "-f", "--quiet", rel, check=False)
            return
    except ValueError:
        pass
    fp.unlink(missing_ok=True)


def _collision_free_path(directory: Path, stem: str, suffix: str = ".md", extra_dir: Path | None = None) -> Path:
    cand = directory / f"{stem}{suffix}"
    alt = (extra_dir / f"{stem}{suffix}") if extra_dir else None
    idx = 2
    while cand.exists() or (alt is not None and alt.exists()):
        cand = directory / f"{stem}-{idx}{suffix}"
        alt = (extra_dir / f"{stem}-{idx}{suffix}") if extra_dir else None
        idx += 1
    return cand


def cmd_staging(
    args: argparse.Namespace,
    *,
    on_spec_resolved: Callable[..., None] | None = None,
    is_staged_held: Callable[[Path, str], bool] | None = None,
) -> int:
    action = args.staging_cmd or ("conclude" if args.conclude else "list")

    # `cjig staging check <file>...` works standalone outside any git repository!
    if action == "check":
        if not args.files:
            die("usage: cjig staging check <file>...")
        parsed: list[dict[str, Any]] = []
        for raw_f in args.files:
            rec = read_staged(Path(raw_f))
            parsed.append(rec)
        _, cycles, _ = batch_order(parsed)
        if cycles:
            ring_desc = "; ".join(" -> ".join([*c, c[0]]) for c in cycles)
            die(f"staged 'after' dependency cycle: {ring_desc}")
        for rec in parsed:
            print(f"ok: {rec['name']} (kind={rec['kind']}, target={rec['target']})")
        return 0

    _, main_top, common = find_git_roots()
    triage = load_triage(main_top, common)

    if action == "conclude" or args.conclude:
        target_arg = args.conclude or (args.files[0] if args.files else "")
        if not target_arg or not args.about:
            die("usage: cjig staging --conclude <file> --about '<what is missing>'")
        item = _locate_staged_by_arg(main_top, target_arg)
        triage[item["name"]] = {
            "call": "concluded",
            "about": args.about.strip(),
            "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        save_triage(main_top, triage)
        print(f"cjig: marked '{item['name']}' concluded ({args.about.strip()})")
        return 0

    if action == "list":
        items, errs = collect_inbound_staged(main_top)
        ordered, cycles, blocked = batch_order(items)
        if not items and not errs:
            print("No staged files.")
            return 0
        for it in ordered:
            loc_tag = " [~/.config/jig/feedback]" if it.get("origin") == "feedback" else ""
            after_tag = f" (after: {', '.join(it['after'])})" if it.get("after") else ""
            tri = triage.get(it["name"])
            tri_tag = f" [concluded: {tri.get('about', '')}]" if tri and tri.get("call") == "concluded" else ""
            frm_tag = f" from={it['from']}" if it.get("from") else ""
            print(f"  - {it['name']}: kind={it['kind']}{frm_tag} -> {it['destination']}{after_tag}{loc_tag}{tri_tag}")
        for cyc in cycles:
            print(f"  ! cycle: {' -> '.join([*cyc, cyc[0]])}", file=sys.stderr)
        for blk in blocked:
            print(f"  ! blocked by cycle: {blk}", file=sys.stderr)
        for err in errs:
            print(f"  ! invalid: {err}", file=sys.stderr)
        return 2 if (errs or cycles) else 0

    if action == "drop":
        if not args.files:
            die("usage: cjig staging drop <file> [--reason '...']")
        item = _locate_staged_by_arg(main_top, args.files[0])
        if is_staged_held and is_staged_held(main_top, item["name"]):
            die(f"cannot drop '{item['name']}': held in .cjig/roadmap.json (run 'cjig roadmap unhold staged:{item['name']}' first)")
        _unlink_staged_file(main_top, item["path"])
        if item["name"] in triage:
            triage.pop(item["name"], None)
            save_triage(main_top, triage)
        reason_sfx = f" — {args.reason}" if args.reason else ""
        print(f"cjig: dropped '{item['name']}'{reason_sfx}")
        return 0

    if action == "resolve":
        if not args.files:
            die("usage: cjig staging resolve <file>")
        item = _locate_staged_by_arg(main_top, args.files[0])
        all_items, _ = collect_inbound_staged(main_top)
        _, cycles, blocked = batch_order(all_items)
        cycle_names = {n for c in cycles for n in c} | set(blocked)
        if item["name"] in cycle_names:
            die(f"cannot resolve '{item['name']}': part of or blocked by an 'after' dependency cycle")

        present_names = {it["name"] for it in all_items}
        unresolved_deps = [d for d in item.get("after", []) if d in present_names]
        if unresolved_deps:
            die(f"cannot resolve '{item['name']}': upstream staged file(s) still unresolved: {', '.join(unresolved_deps)}")

        # Outbound forwarding when target names another repository
        if not names_this_repo(item["target"], main_top):
            t_checkout = repo_path(item["target"], strict_near_miss=True)
            if t_checkout is not None:
                if not t_checkout.is_dir():
                    die(f"registered path for '{item['target']}' does not exist: {t_checkout}")
                dst_dir = target_staging_dir(t_checkout)
                dst_fp = dst_dir / item["name"]
                if dst_fp.exists():
                    die(f"destination already has '{item['name']}': {dst_fp}")
                raw_src = item["path"].read_text(encoding="utf-8")
                if item["kind"] not in PROSE_DEST_KINDS:
                    out_dest = _map_outgoing_destination_for_jig(item["destination"], dst_dir)
                    if out_dest != item["destination"]:
                        raw_src = _rewrite_frontmatter_destination(raw_src, out_dest)
                dst_fp.write_text(raw_src, encoding="utf-8")
                _unlink_staged_file(main_top, item["path"])
                print(f"cjig: forwarded '{item['name']}' -> {dst_fp}")
                return 0
            if item["kind"] == "feedback":
                fb = feedback_dir()
                fb.mkdir(parents=True, exist_ok=True)
                dst_fp = _collision_free_path(fb, item["path"].stem)
                shutil.copy2(item["path"], dst_fp)
                _unlink_staged_file(main_top, item["path"])
                print(f"cjig: '{item['target']}' not registered; parked feedback at {dst_fp}")
                return 0
            die(
                f"target repository '{item['target']}' is not registered in {repos_file()} "
                f"(run: cjig repos add {item['target']} <path>)"
            )

        # Inbound resolution in this repository
        if item["kind"] in PROSE_DEST_KINDS:
            _verify_provenance_and_overlap(main_top, item)
            _unlink_staged_file(main_top, item["path"])
            if item["name"] in triage:
                triage.pop(item["name"], None)
                save_triage(main_top, triage)
            print(f"cjig: resolved {item['kind']} '{item['name']}'")
            return 0

        target_is_cjig = (main_top / ".cjig").is_dir()
        mapped_dest = map_incoming_destination(item["destination"], target_is_cjig=target_is_cjig)
        if not _is_safe_relative_dest(mapped_dest):
            die(f"mapped destination '{mapped_dest}' is not a safe relative path")

        dst_path = main_top / mapped_dest
        if dst_path.is_dir() or mapped_dest.endswith("/"):
            dst_path = dst_path / item["name"]
        if item["change"] == "new" and dst_path.exists() and not args.force:
            die(f"destination already exists: {dst_path.relative_to(main_top)} (pass --force or use change: update)")

        after_stems = [resolve_staged_dep_to_spec_stem(main_top, a) for a in item.get("after", [])]
        if item["kind"] == "spec" and on_spec_resolved is not None:
            on_spec_resolved(main_top, item["name"], dst_path.stem, after_stems, dry_run=True)

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        body_out = item["body"] if item["body"].endswith("\n") else item["body"] + "\n"
        if item["kind"] == "spec":
            body_out = _inject_spec_provenance(body_out, item, after_stems=after_stems)

        if item["change"] == "append" and dst_path.is_file():
            existing_txt = dst_path.read_text(encoding="utf-8")
            sep = "" if existing_txt.endswith("\n") else "\n"
            dst_path.write_text(existing_txt + sep + "\n" + body_out, encoding="utf-8")
        else:
            dst_path.write_text(body_out, encoding="utf-8")

        was_tracked = False
        try:
            rel_st = item["path"].resolve().relative_to(main_top.resolve()).as_posix()
            was_tracked = run_git(main_top, "ls-files", "--error-unmatch", rel_st).returncode == 0
        except ValueError:
            pass

        _unlink_staged_file(main_top, item["path"])
        if item["name"] in triage:
            triage.pop(item["name"], None)
            save_triage(main_top, triage)

        if item["kind"] == "spec" and on_spec_resolved is not None:
            on_spec_resolved(main_top, item["name"], dst_path.stem, after_stems, dry_run=False)

        if was_tracked:
            run_git(main_top, "add", str(dst_path.relative_to(main_top)), check=False)

        print(f"cjig: resolved '{item['name']}' -> {dst_path.relative_to(main_top)}")
        return 0

    die(f"unknown staging action '{action}'")
    return 2


def _compute_cjig_version(repo_top: Path | None) -> str:
    if repo_top is not None:
        cjig_fp = repo_top / ".cjig" / "cjig.py"
        if cjig_fp.is_file():
            p = run_git(repo_top, "hash-object", str(cjig_fp))
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.strip()[:12]
            return hashlib.sha256(cjig_fp.read_bytes()).hexdigest()[:12]
    self_fp = Path(__file__).resolve()
    return hashlib.sha256(self_fp.read_bytes()).hexdigest()[:12]


def cmd_feedback(args: argparse.Namespace) -> int:
    if args.body_file == "-":
        body = sys.stdin.read()
    else:
        bf = Path(args.body_file).expanduser()
        if not bf.is_file():
            die(f"body file not found: {bf}")
        body = bf.read_text(encoding="utf-8")
    if not body.strip():
        die("feedback body cannot be empty")

    repo_top: Path | None = None
    from_repo = args.from_repo or ""
    try:
        _, main_top, _ = find_git_roots()
        repo_top = main_top
        if not from_repo:
            meta = inspect_checkout_meta(main_top)
            from_repo = meta["board_name"] or main_top.name
    except CjigError:
        if not from_repo:
            from_repo = Path.cwd().name

    safe_slug = re.sub(r"[^a-z0-9-]+", "-", args.slug.strip().lower()).strip("-")
    safe_from = re.sub(r"[^a-z0-9-]+", "-", from_repo.strip().lower()).strip("-") or "repo"
    if not safe_slug:
        die("invalid --slug")

    target = args.target.strip() or "carbon-jig"
    cjig_ver = _compute_cjig_version(repo_top)
    date_str = dt.date.today().isoformat()
    stem = f"feedback-{safe_from}-{date_str}-{safe_slug}"

    target_checkout = repo_path(target, strict_near_miss=True)
    fb = feedback_dir()
    if target_checkout is not None and target_checkout.is_dir():
        dest_dir = target_staging_dir(target_checkout)
        out_path = _collision_free_path(dest_dir, stem, extra_dir=fb)
    else:
        fb.mkdir(parents=True, exist_ok=True)
        out_path = _collision_free_path(fb, stem)

    source_clean = args.source.strip().replace('"', '\\"')
    frontmatter = "\n".join([
        "---",
        "staged: true",
        f"target: {target}",
        "kind: feedback",
        "change: new",
        f"destination: a fix in {target}",
        f'source: "{source_clean}"',
        f"from: {from_repo}",
        f"cjig_version: {cjig_ver}",
        "status: staged",
        "---",
        "",
    ])
    assembled = frontmatter + body.lstrip("\n").rstrip() + "\n"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(assembled, encoding="utf-8")
    try:
        read_staged(out_path)
    except CjigError:
        out_path.unlink(missing_ok=True)
        raise

    print(str(out_path))
    return 0
