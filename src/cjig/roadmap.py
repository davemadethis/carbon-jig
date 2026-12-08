"""Roadmap validation, unphased scopes, intra-scope entry DAGs, ASCII views, and R8 dependencies."""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path
from typing import Any, Callable

from .core import CjigError, die, find_git_roots, git_show_text, load_board, loads_strict_json, run_git, state_dir, write_json
from .repos_staging import collect_inbound_staged, extract_spec_headers, feedback_dir, read_staged

TOP_ROADMAP_KEYS = {"products", "phases", "no_phase"}
PHASE_KEYS = {"product", "name", "note", "exit", "after", "needed_by", "scopes"}
EXIT_KEYS = {"text", "done"}
SCOPE_KEYS = {"id", "text", "labels", "touches", "after", "needed_by", "holds"}
ENTRY_OBJ_KEYS = {"entry", "after", "note"}
GREEK_PROTOTYPE_WORDS = {"alpha", "beta", "gamma", "delta", "epsilon", "α", "β", "γ", "δ"}


def phase_type_info(name: str) -> tuple[int, str]:
    """Return (order_rank, type_label): Prototype (0) <= Pilot (1) <= Production (2)."""
    tokens = [t for t in re.split(r"[\s_-]+", name.strip().lower()) if t]
    first = tokens[0] if tokens else ""
    if first in GREEK_PROTOTYPE_WORDS:
        return 0, "Prototype"
    if first == "pilot":
        return 1, "Pilot"
    return 2, "Production"


def normalize_entry_item(raw: Any, label: str = "holds") -> dict[str, Any]:
    if isinstance(raw, str):
        entry = raw.strip()
        after: list[str] = []
        note = ""
    elif isinstance(raw, dict):
        extra = set(raw) - ENTRY_OBJ_KEYS
        if extra:
            raise CjigError(f"{label}: unknown entry key(s): {', '.join(sorted(extra))}")
        if not isinstance(raw.get("entry"), str) or not raw["entry"].strip():
            raise CjigError(f"{label}: entry object requires non-empty string 'entry'")
        entry = raw["entry"].strip()
        raw_after = raw.get("after", [])
        if not isinstance(raw_after, list) or not all(isinstance(x, str) and x.strip() for x in raw_after):
            raise CjigError(f"{label}: entry '{entry}' 'after' must be a list of non-empty strings")
        after = [x.strip() for x in raw_after]
        note = str(raw.get("note", "") or "")
    else:
        raise CjigError(f"{label}: held entry must be a string or {{'entry', 'after'}} object")

    if entry.startswith("staged:"):
        fname = entry[len("staged:") :].strip()
        if not fname or "/" in fname or not fname.endswith(".md"):
            raise CjigError(f"{label}: invalid staged entry '{entry}' (expected 'staged:<file>.md')")
        entry = f"staged:{fname}"
    elif entry.startswith("spec:"):
        stem = entry[len("spec:") :].strip()
        if stem.endswith(".md"):
            stem = stem[:-3]
        if not stem or "/" in stem:
            raise CjigError(f"{label}: invalid spec entry '{entry}' (expected 'spec:<name>')")
        entry = f"spec:{stem}"
    else:
        raise CjigError(f"{label}: entry '{entry}' must start with 'staged:' or 'spec:'")

    return {"entry": entry, "after": after, "note": note}


def serialize_entry_item(norm: dict[str, Any]) -> Any:
    if not norm.get("after") and not norm.get("note"):
        return norm["entry"]
    out: dict[str, Any] = {"entry": norm["entry"]}
    if norm.get("after"):
        out["after"] = list(norm["after"])
    if norm.get("note"):
        out["note"] = norm["note"]
    return out


def _validate_scope_obj(
    sc: Any,
    holder_prefix: str,
    doc_exists_fn: Callable[[str], bool] | None,
) -> dict[str, Any]:
    if not isinstance(sc, dict):
        raise CjigError(f"roadmap.json ({holder_prefix}): scope must be an object")
    extra = set(sc) - SCOPE_KEYS
    if extra:
        raise CjigError(f"roadmap.json ({holder_prefix}): unknown scope field(s): {', '.join(sorted(extra))}")
    sid = sc.get("id")
    if not isinstance(sid, str) or not sid.strip() or "/" in sid or any(c.isspace() for c in sid):
        raise CjigError(f"roadmap.json ({holder_prefix}): scope requires clean non-empty 'id' without '/' or spaces")
    sid = sid.strip()
    full_id = f"{holder_prefix}/{sid}"

    if "text" in sc and not isinstance(sc["text"], str):
        raise CjigError(f"roadmap.json ({full_id}): 'text' must be a string")
    for list_key in ("labels", "touches", "after", "needed_by"):
        if list_key in sc:
            val = sc[list_key]
            if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
                raise CjigError(f"roadmap.json ({full_id}): '{list_key}' must be a list of non-empty strings")
    if "holds" not in sc or not isinstance(sc["holds"], list):
        raise CjigError(f"roadmap.json ({full_id}): scope requires list 'holds'")

    for tp in sc.get("touches", []):
        clean_tp = tp.strip()
        if not clean_tp.startswith("docs/"):
            raise CjigError(f"roadmap.json ({full_id}): touches path '{clean_tp}' must live under docs/")
        if doc_exists_fn is not None and not doc_exists_fn(clean_tp):
            raise CjigError(f"roadmap.json ({full_id}): touches nonexistent docs page '{clean_tp}'")

    norm_holds = [normalize_entry_item(h, full_id) for h in sc["holds"]]
    return {
        "id": sid,
        "full_id": full_id,
        "phase": holder_prefix,
        "text": sc.get("text", ""),
        "labels": list(sc.get("labels", [])),
        "touches": [t.strip() for t in sc.get("touches", [])],
        "after": [a.strip() for a in sc.get("after", [])],
        "needed_by": [n.strip() for n in sc.get("needed_by", [])],
        "holds": norm_holds,
    }


def validate_roadmap_doc(
    doc: Any,
    *,
    doc_exists_fn: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Validate .cjig/roadmap.json shape, phase types, touches, after refs, self-waits, and cycles."""
    if not isinstance(doc, dict):
        raise CjigError("roadmap.json: top-level value must be a JSON object")
    extra_top = set(doc) - TOP_ROADMAP_KEYS
    if extra_top:
        raise CjigError(f"roadmap.json: unknown top-level field(s): {', '.join(sorted(extra_top))}")
    if "phases" not in doc or not isinstance(doc["phases"], list):
        raise CjigError("roadmap.json: missing list 'phases'")
    if "no_phase" not in doc or not isinstance(doc["no_phase"], list):
        raise CjigError("roadmap.json: missing list 'no_phase'")
    if "products" in doc and (not isinstance(doc["products"], list) or not all(isinstance(p, str) and p.strip() for p in doc["products"])):
        raise CjigError("roadmap.json: 'products' must be a list of non-empty strings")

    phases_norm: list[dict[str, Any]] = []
    seen_phases: set[tuple[str, str]] = set()
    last_rank_by_product: dict[str, tuple[int, str, str]] = {}
    all_scopes: dict[str, dict[str, Any]] = {}
    short_scope_map: dict[str, list[str]] = {}
    held_owner: dict[str, str] = {}
    all_entries: dict[str, dict[str, Any]] = {}
    stem_to_entry: dict[str, str] = {}

    def register_entry(ent: dict[str, Any], holder_id: str) -> None:
        key = ent["entry"]
        if key in held_owner:
            raise CjigError(
                f"roadmap.json: entry '{key}' held in both '{held_owner[key]}' and '{holder_id}'"
            )
        held_owner[key] = holder_id
        all_entries[key] = {**ent, "holder": holder_id}
        stem = key.split(":", 1)[1]
        if stem.endswith(".md"):
            stem = stem[:-3]
        stem_to_entry.setdefault(stem, key)

    for ph in doc["phases"]:
        if not isinstance(ph, dict):
            raise CjigError("roadmap.json: each phase must be an object")
        extra_ph = set(ph) - PHASE_KEYS
        if extra_ph:
            raise CjigError(f"roadmap.json: unknown phase field(s): {', '.join(sorted(extra_ph))}")
        pname = ph.get("name")
        if not isinstance(pname, str) or not pname.strip() or "/" in pname:
            raise CjigError("roadmap.json: each phase requires a non-empty 'name' without '/'")
        pname = pname.strip()
        if pname.lower() == "no phase":
            raise CjigError("roadmap.json: 'No phase' is reserved")
        prod = str(ph.get("product", "") or "").strip()
        if (prod, pname.lower()) in seen_phases:
            raise CjigError(f"roadmap.json: duplicate phase name '{pname}'")
        seen_phases.add((prod, pname.lower()))

        rank, ptype = phase_type_info(pname)
        if prod in last_rank_by_product:
            prev_rank, prev_type, prev_name = last_rank_by_product[prod]
            if rank < prev_rank:
                raise CjigError(
                    f"roadmap.json: phase '{pname}' ({ptype}) cannot follow '{prev_name}' ({prev_type}); "
                    f"phase order is Prototype -> Pilot -> Production"
                )
        last_rank_by_product[prod] = (rank, ptype, pname)

        if "note" in ph and not isinstance(ph["note"], str):
            raise CjigError(f"roadmap.json ({pname}): 'note' must be a string")
        for lk in ("after", "needed_by"):
            if lk in ph and (not isinstance(ph[lk], list) or not all(isinstance(x, str) and x.strip() for x in ph[lk])):
                raise CjigError(f"roadmap.json ({pname}): '{lk}' must be a list of non-empty strings")

        exits_norm: list[dict[str, Any]] = []
        if "exit" in ph:
            if not isinstance(ph["exit"], list):
                raise CjigError(f"roadmap.json ({pname}): 'exit' must be a list")
            for ex in ph["exit"]:
                if not isinstance(ex, dict) or set(ex) != EXIT_KEYS or not isinstance(ex.get("text"), str) or not ex["text"].strip() or not isinstance(ex.get("done"), bool):
                    raise CjigError(f"roadmap.json ({pname}): each exit item must be {{'text': non-empty str, 'done': bool}}")
                exits_norm.append({"text": ex["text"].strip(), "done": ex["done"]})

        if "scopes" not in ph or not isinstance(ph["scopes"], list):
            raise CjigError(f"roadmap.json ({pname}): phase requires list 'scopes'")
        seen_sids: set[str] = set()
        sc_list: list[dict[str, Any]] = []
        for sc in ph["scopes"]:
            sc_norm = _validate_scope_obj(sc, pname, doc_exists_fn)
            if sc_norm["id"].lower() in seen_sids:
                raise CjigError(f"roadmap.json ({pname}): duplicate scope id '{sc_norm['id']}'")
            seen_sids.add(sc_norm["id"].lower())
            all_scopes[sc_norm["full_id"]] = sc_norm
            short_scope_map.setdefault(sc_norm["id"], []).append(sc_norm["full_id"])
            for ent in sc_norm["holds"]:
                register_entry(ent, sc_norm["full_id"])
            sc_list.append(sc_norm)

        phases_norm.append({
            "product": prod,
            "name": pname,
            "type": ptype,
            "note": ph.get("note", ""),
            "exit": exits_norm,
            "after": [a.strip() for a in ph.get("after", [])],
            "needed_by": [n.strip() for n in ph.get("needed_by", [])],
            "scopes": sc_list,
        })

    no_phase_scopes: list[dict[str, Any]] = []
    no_phase_entries: list[dict[str, Any]] = []
    seen_unphased_sids: set[str] = set()
    for item in doc["no_phase"]:
        if isinstance(item, dict) and "id" in item:
            sc_norm = _validate_scope_obj(item, "No phase", doc_exists_fn)
            if sc_norm["id"].lower() in seen_unphased_sids:
                raise CjigError(f"roadmap.json (No phase): duplicate unphased scope id '{sc_norm['id']}'")
            seen_unphased_sids.add(sc_norm["id"].lower())
            all_scopes[sc_norm["full_id"]] = sc_norm
            short_scope_map.setdefault(sc_norm["id"], []).append(sc_norm["full_id"])
            for ent in sc_norm["holds"]:
                register_entry(ent, sc_norm["full_id"])
            no_phase_scopes.append(sc_norm)
        else:
            ent = normalize_entry_item(item, "No phase")
            register_entry(ent, "No phase")
            no_phase_entries.append(ent)

    phase_by_name = {p["name"]: p for p in phases_norm}

    def resolve_ref(raw_ref: str, self_node: str, self_phase: str = "", self_scope: str = "") -> str:
        r = raw_ref.strip()
        if r in phase_by_name:
            target = f"phase:{r}"
        elif r in all_scopes:
            target = f"scope:{r}"
        elif r in short_scope_map and len(short_scope_map[r]) == 1:
            target = f"scope:{short_scope_map[r][0]}"
        elif r in short_scope_map and len(short_scope_map[r]) > 1:
            raise CjigError(f"roadmap.json: ambiguous scope reference '{r}' (matches {', '.join(short_scope_map[r])})")
        elif r in all_entries:
            target = f"entry:{r}"
        elif r in stem_to_entry:
            target = f"entry:{stem_to_entry[r]}"
        elif r.endswith(".md") and f"staged:{r}" in all_entries:
            target = f"entry:staged:{r}"
        elif "/" in r:
            # Handle <phase>/<scope>/<entry> or No phase/<entry>
            parts = r.split("/")
            if len(parts) == 3:
                sc_cand = f"{parts[0]}/{parts[1]}"
                ent_part = parts[2]
                if sc_cand in all_scopes:
                    if ent_part in all_entries:
                        target = f"entry:{ent_part}"
                    elif ent_part in stem_to_entry:
                        target = f"entry:{stem_to_entry[ent_part]}"
                    else:
                        raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")
                else:
                    raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")
            elif len(parts) == 2 and parts[0] == "No phase":
                ent_part = parts[1]
                if ent_part in all_entries:
                    target = f"entry:{ent_part}"
                elif ent_part in stem_to_entry:
                    target = f"entry:{stem_to_entry[ent_part]}"
                else:
                    raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")
            else:
                raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")
        else:
            raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")

        if target == self_node:
            raise CjigError(f"roadmap.json: self-wait on '{raw_ref}'")
        if self_phase and target == f"phase:{self_phase}":
            raise CjigError(f"roadmap.json: '{self_node.split(':', 1)[1]}' cannot wait on its own containing phase '{self_phase}'")
        if self_scope and target == f"scope:{self_scope}":
            raise CjigError(f"roadmap.json: '{self_node.split(':', 1)[1]}' cannot wait on its own containing scope '{self_scope}'")
        if self_node.startswith("scope:"):
            sc_id = self_node.split(":", 1)[1]
            held_keys = {e["entry"] for e in all_scopes[sc_id]["holds"]}
            if target.startswith("entry:") and target.split(":", 1)[1] in held_keys:
                raise CjigError(f"roadmap.json: scope '{sc_id}' cannot wait on its own held entry '{raw_ref}'")
        if self_node.startswith("phase:"):
            ph_name = self_node.split(":", 1)[1]
            if target.startswith("scope:") and all_scopes[target.split(":", 1)[1]]["phase"] == ph_name:
                raise CjigError(f"roadmap.json: phase '{ph_name}' cannot wait on its own scope '{raw_ref}'")
        return target

    # Build unified dependency graph to detect any direct or transitive cycles (including containment)
    graph: dict[str, set[str]] = {}
    labels: dict[str, str] = {}

    for ph in phases_norm:
        pnode = f"phase:{ph['name']}"
        labels[pnode] = ph["name"]
        graph.setdefault(pnode, set())
        for sc in ph["scopes"]:
            graph[pnode].add(f"scope:{sc['full_id']}")
        for a in ph["after"]:
            t = resolve_ref(a, pnode)
            graph[pnode].add(t)

    for full_id, sc in all_scopes.items():
        snode = f"scope:{full_id}"
        labels[snode] = full_id
        graph.setdefault(snode, set())
        for ent in sc["holds"]:
            graph[snode].add(f"entry:{ent['entry']}")
        if sc["phase"] != "No phase":
            # Inherit phase waits for cycle detection across phases/scopes
            for pa in phase_by_name[sc["phase"]]["after"]:
                graph[snode].add(resolve_ref(pa, f"phase:{sc['phase']}"))
        for a in sc["after"]:
            t = resolve_ref(a, snode, self_phase=(sc["phase"] if sc["phase"] != "No phase" else ""))
            graph[snode].add(t)

    for ekey, ent in all_entries.items():
        enode = f"entry:{ekey}"
        labels[enode] = ekey
        graph.setdefault(enode, set())
        holder = ent["holder"]
        holder_phase = ""
        holder_scope = ""
        if holder != "No phase":
            holder_scope = holder
            sc_obj = all_scopes[holder]
            if sc_obj["phase"] != "No phase":
                holder_phase = sc_obj["phase"]
            for sa in sc_obj["after"]:
                graph[enode].add(resolve_ref(sa, f"scope:{holder}", self_phase=holder_phase))
        for a in ent["after"]:
            t = resolve_ref(a, enode, self_phase=holder_phase, self_scope=holder_scope)
            graph[enode].add(t)

    # DFS cycle finder reporting the exact ring members
    state_map: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    trail: list[str] = []

    def dfs(u: str) -> None:
        state_map[u] = 1
        trail.append(u)
        for v in sorted(graph.get(u, ())):
            st = state_map.get(v, 0)
            if st == 1:
                idx = trail.index(v)
                ring = [labels.get(x, x) for x in trail[idx:]] + [labels.get(v, v)]
                raise CjigError(f"roadmap.json: dependency cycle (ring): {' -> '.join(ring)}")
            if st == 0:
                dfs(v)
        trail.pop()
        state_map[u] = 2

    for node in sorted(graph):
        if state_map.get(node, 0) == 0:
            dfs(node)

    return {
        "products": list(doc.get("products", [])),
        "phases": phases_norm,
        "no_phase_scopes": no_phase_scopes,
        "no_phase_entries": no_phase_entries,
        "all_scopes": all_scopes,
        "all_entries": all_entries,
        "stem_to_entry": stem_to_entry,
        "short_scope_map": short_scope_map,
    }


def load_roadmap_from_disk(main_top: Path, *, validate_docs: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    rm_fp = main_top / ".cjig" / "roadmap.json"
    if not rm_fp.is_file():
        raw_doc: dict[str, Any] = {"products": [], "phases": [], "no_phase": []}
    else:
        raw_doc = loads_strict_json(rm_fp.read_text(encoding="utf-8"), ".cjig/roadmap.json")
    doc_fn = (lambda rel: (main_top / rel).is_file()) if validate_docs else None
    parsed = validate_roadmap_doc(raw_doc, doc_exists_fn=doc_fn)
    return raw_doc, parsed


def _completed_spec_stems(main_top: Path) -> set[str]:
    done: set[str] = set()
    hdir = main_top / ".cjig" / "handoffs"
    if not hdir.is_dir():
        return done
    for hp in sorted(hdir.glob("*.md")):
        txt = hp.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"^-\s+\*\*Partial:\*\*\s*yes\s*$", txt, re.M):
            continue
        m = re.search(r"^-\s+\*\*Spec:\*\*\s*(\S+)\s*$", txt, re.M)
        if m:
            sp_rel = m.group(1).strip()
            stem = Path(sp_rel).stem
            if not (main_top / sp_rel).is_file():
                done.add(stem)
        if m_name := re.match(r"^(.+)-\d{4}-\d{2}-\d{2}\.md$", hp.name):
            job_stem = m_name.group(1)
            if not (main_top / ".cjig" / "specs" / f"{job_stem}.md").is_file():
                done.add(job_stem)
    return done


def _under_way_spec_stems(jobs: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for jname, jcfg in jobs.items():
        if isinstance(jcfg, dict):
            sp = str(jcfg.get("spec", "") or "").strip()
            if sp:
                out.add(Path(sp).stem)
            out.add(jname)
    return out


def derive_roadmap_view(main_top: Path, jobs: dict[str, Any], parsed: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute derived states (waiting/under way/done, open/taken/done + blocked, current/next/done/empty)."""
    if parsed is None:
        _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)

    done_specs = _completed_spec_stems(main_top)
    active_specs = _under_way_spec_stems(jobs)

    entry_states: dict[str, str] = {}
    for ekey in parsed["all_entries"]:
        if ekey.startswith("staged:"):
            entry_states[ekey] = "waiting"
        else:
            stem = ekey.split(":", 1)[1]
            if stem in active_specs:
                entry_states[ekey] = "under way"
            elif stem in done_specs and not (main_top / ".cjig" / "specs" / f"{stem}.md").is_file():
                entry_states[ekey] = "done"
            else:
                entry_states[ekey] = "waiting"

    scope_states: dict[str, str] = {}
    for full_id, sc in parsed["all_scopes"].items():
        holds = sc["holds"]
        if not holds:
            scope_states[full_id] = "open"
        else:
            sts = [entry_states[h["entry"]] for h in holds]
            if all(s == "done" for s in sts):
                scope_states[full_id] = "done"
            elif any(s in {"under way", "done"} for s in sts):
                scope_states[full_id] = "taken"
            else:
                scope_states[full_id] = "open"

    phase_raw_done: dict[str, bool] = {}
    for ph in parsed["phases"]:
        empty = not ph["scopes"] and not ph["exit"]
        if empty:
            phase_raw_done[ph["name"]] = False
        else:
            scopes_done = all(scope_states[s["full_id"]] == "done" for s in ph["scopes"])
            exits_done = all(ex["done"] for ex in ph["exit"])
            phase_raw_done[ph["name"]] = scopes_done and exits_done

    def ref_is_done(raw_ref: str) -> bool:
        r = raw_ref.strip()
        if r in phase_raw_done:
            return phase_raw_done[r]
        if r in scope_states:
            return scope_states[r] == "done"
        if r in parsed["short_scope_map"] and len(parsed["short_scope_map"][r]) == 1:
            return scope_states[parsed["short_scope_map"][r][0]] == "done"
        if r in entry_states:
            return entry_states[r] == "done"
        if r in parsed["stem_to_entry"]:
            return entry_states[parsed["stem_to_entry"][r]] == "done"
        if r.endswith(".md") and f"staged:{r}" in entry_states:
            return entry_states[f"staged:{r}"] == "done"
        if "/" in r:
            parts = r.split("/")
            tail = parts[-1]
            if tail in entry_states:
                return entry_states[tail] == "done"
            if tail in parsed["stem_to_entry"]:
                return entry_states[parsed["stem_to_entry"][tail]] == "done"
        return r in done_specs and not (main_top / ".cjig" / "specs" / f"{r}.md").is_file()

    phase_views: list[dict[str, Any]] = []
    assigned_current = False
    phase_blocked_map: dict[str, bool] = {}
    for ph in parsed["phases"]:
        pname = ph["name"]
        empty = not ph["scopes"] and not ph["exit"]
        p_blocked = any(not ref_is_done(a) for a in ph["after"])
        phase_blocked_map[pname] = p_blocked
        if empty:
            pstate = "empty"
        elif phase_raw_done[pname]:
            pstate = "done"
        elif not p_blocked and not assigned_current:
            pstate = "current"
            assigned_current = True
        else:
            pstate = "next"
        phase_views.append({**ph, "state": pstate, "blocked": p_blocked})

    def build_scope_view(sc: dict[str, Any], phase_blocked: bool) -> dict[str, Any]:
        s_blocked = phase_blocked or any(not ref_is_done(a) for a in sc["after"])
        holds_view: list[dict[str, Any]] = []
        for h in sc["holds"]:
            ekey = h["entry"]
            e_blocked = s_blocked or any(not ref_is_done(a) for a in h["after"])
            holds_view.append({
                "entry": ekey,
                "state": entry_states[ekey],
                "blocked": e_blocked,
                "after": list(h["after"]),
                "note": h.get("note", ""),
            })
        return {
            **sc,
            "state": scope_states[sc["full_id"]],
            "blocked": s_blocked,
            "holds": holds_view,
        }

    out_phases: list[dict[str, Any]] = []
    for pv in phase_views:
        sc_views = [build_scope_view(sc, pv["blocked"]) for sc in pv["scopes"]]
        out_phases.append({**pv, "scopes": sc_views})

    out_unphased_scopes = [build_scope_view(sc, False) for sc in parsed["no_phase_scopes"]]
    out_loose_entries = [
        {
            "entry": e["entry"],
            "state": entry_states[e["entry"]],
            "blocked": any(not ref_is_done(a) for a in e["after"]),
            "after": list(e["after"]),
            "note": e.get("note", ""),
        }
        for e in parsed["no_phase_entries"]
    ]

    return {
        "products": parsed["products"],
        "phases": out_phases,
        "no_phase": {
            "scopes": out_unphased_scopes,
            "entries": out_loose_entries,
        },
    }


def is_staged_held_in_roadmap(main_top: Path, staged_name: str) -> bool:
    try:
        _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
    except CjigError:
        return False
    return f"staged:{staged_name}" in parsed["all_entries"]


def update_spec_scope_header(spec_path: Path, new_scope: str) -> None:
    if not spec_path.is_file():
        return
    txt = spec_path.read_text(encoding="utf-8")
    lines = txt.splitlines()
    for idx, ln in enumerate(lines):
        if ln.startswith("## "):
            break
        if re.match(r"^Scope:\s*", ln):
            lines[idx] = f"Scope: {new_scope}"
            spec_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
            return
    insert_at = 1 if lines and lines[0].startswith("# ") else 0
    prefix = lines[:insert_at]
    suffix = lines[insert_at:]
    merged = [*prefix, "", f"Scope: {new_scope}", *( [""] if suffix and suffix[0].strip() != "" else [] ), *suffix]
    spec_path.write_text("\n".join(merged).rstrip() + "\n", encoding="utf-8")


def rewrite_held_staged_to_spec(
    main_top: Path,
    staged_name: str,
    spec_stem: str,
    after_stems: list[str],
    *,
    dry_run: bool = False,
) -> None:
    """When `cjig staging resolve` turns a held staged:<file> into .cjig/specs/<stem>.md, update roadmap.json."""
    rm_fp = main_top / ".cjig" / "roadmap.json"
    if not rm_fp.is_file():
        return
    raw_doc, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
    old_key = f"staged:{staged_name}"
    old_file_stem = staged_name[:-3] if staged_name.endswith(".md") else staged_name
    new_key = f"spec:{spec_stem}"
    if old_key not in parsed["all_entries"]:
        return

    holder_scope = parsed["all_entries"][old_key]["holder"]
    old_aliases = {
        old_key,
        staged_name,
        old_file_stem,
        f"{holder_scope}/{old_key}",
        f"{holder_scope}/{staged_name}",
        f"{holder_scope}/{old_file_stem}",
    }

    def rewrite_after_list(alist: list[str]) -> list[str]:
        out: list[str] = []
        for a in alist:
            mapped = new_key if a in old_aliases else a
            if mapped not in out:
                out.append(mapped)
        return out

    def merge_resolved_after(existing_after: list[str]) -> list[str]:
        merged: list[str] = []
        for a in existing_after:
            if a not in merged:
                merged.append(a)
        for st in after_stems:
            cand = parsed["stem_to_entry"].get(st, st)
            already = any(
                x in {st, f"spec:{st}", f"staged:{st}.md", cand}
                or x.endswith(f"/{st}")
                or x.endswith(f"/spec:{st}")
                for x in merged
            )
            if not already:
                merged.append(cand)
        return merged

    def rewrite_holds_list(hlist: list[Any]) -> list[Any]:
        new_h: list[Any] = []
        for item in hlist:
            norm = normalize_entry_item(item)
            if norm["entry"] == old_key:
                norm["entry"] = new_key
                norm["after"] = merge_resolved_after(norm["after"])
            else:
                norm["after"] = rewrite_after_list(norm["after"])
            new_h.append(serialize_entry_item(norm))
        return new_h

    for ph in raw_doc.get("phases", []):
        ph["after"] = rewrite_after_list(ph.get("after", []))
        for sc in ph.get("scopes", []):
            sc["after"] = rewrite_after_list(sc.get("after", []))
            sc["holds"] = rewrite_holds_list(sc.get("holds", []))

    new_np: list[Any] = []
    for item in raw_doc.get("no_phase", []):
        if isinstance(item, dict) and "id" in item:
            item["after"] = rewrite_after_list(item.get("after", []))
            item["holds"] = rewrite_holds_list(item.get("holds", []))
            new_np.append(item)
        else:
            norm = normalize_entry_item(item)
            if norm["entry"] == old_key:
                norm["entry"] = new_key
                norm["after"] = merge_resolved_after(norm["after"])
            else:
                norm["after"] = rewrite_after_list(norm["after"])
            new_np.append(serialize_entry_item(norm))
    raw_doc["no_phase"] = new_np

    validate_roadmap_doc(raw_doc)
    if dry_run:
        return
    write_json(rm_fp, raw_doc)
    spec_fp = main_top / ".cjig" / "specs" / f"{spec_stem}.md"
    update_spec_scope_header(spec_fp, holder_scope)


def unsatisfied_dependencies(
    main_top: Path,
    jobs: dict[str, Any],
    spec_rel: str,
    explicit_after: list[str] | None = None,
) -> list[str]:
    """Check R8 across open jobs, unopened waiting specs, staged files, and roadmap scopes/phases."""
    reasons: list[str] = []
    spec_stem = Path(spec_rel).stem if spec_rel else ""
    deps: list[str] = list(explicit_after or [])

    if spec_rel and (main_top / spec_rel).is_file():
        hdrs = extract_spec_headers((main_top / spec_rel).read_text(encoding="utf-8", errors="ignore"))
        for a in hdrs["after"]:
            if a not in deps:
                deps.append(a)

    parsed: dict[str, Any] | None = None
    view: dict[str, Any] | None = None
    if (main_top / ".cjig" / "roadmap.json").is_file():
        try:
            _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
            view = derive_roadmap_view(main_top, jobs, parsed)
        except CjigError as exc:
            reasons.append(str(exc))
            return reasons

    if parsed is not None and spec_stem:
        ekey = f"spec:{spec_stem}"
        if ekey in parsed["all_entries"]:
            ent = parsed["all_entries"][ekey]
            for a in ent["after"]:
                if a not in deps:
                    deps.append(a)
            holder = ent["holder"]
            if holder != "No phase" and holder in parsed["all_scopes"]:
                sc = parsed["all_scopes"][holder]
                for sa in sc["after"]:
                    if sa not in deps:
                        deps.append(sa)
                if sc["phase"] != "No phase":
                    for ph in parsed["phases"]:
                        if ph["name"] == sc["phase"]:
                            for pa in ph["after"]:
                                if pa not in deps:
                                    deps.append(pa)

    done_specs = _completed_spec_stems(main_top)
    inbound_staged, _ = collect_inbound_staged(main_top)
    staged_names = {it["name"] for it in inbound_staged}

    phase_state_map = {p["name"]: p["state"] for p in (view["phases"] if view else [])}
    scope_state_map: dict[str, str] = {}
    if view is not None:
        for p in view["phases"]:
            for s in p["scopes"]:
                scope_state_map[s["full_id"]] = s["state"]
        for s in view["no_phase"]["scopes"]:
            scope_state_map[s["full_id"]] = s["state"]

    for raw_dep in deps:
        dep = raw_dep.strip()
        if not dep:
            continue
        if dep in jobs:
            reasons.append(f"upstream job '{dep}' is still open")
            continue
        if dep in phase_state_map:
            if phase_state_map[dep] != "done":
                reasons.append(f"upstream phase '{dep}' is '{phase_state_map[dep]}', not 'done'")
            continue
        if dep in scope_state_map:
            if scope_state_map[dep] != "done":
                reasons.append(f"upstream scope '{dep}' is '{scope_state_map[dep]}', not 'done'")
            continue
        if parsed and dep in parsed["short_scope_map"] and len(parsed["short_scope_map"][dep]) == 1:
            fid = parsed["short_scope_map"][dep][0]
            if scope_state_map.get(fid) != "done":
                reasons.append(f"upstream scope '{fid}' is '{scope_state_map.get(fid)}', not 'done'")
            continue

        # Normalize scope-qualified entry refs (<phase>/<scope>/<entry>, No phase/<scope>/<entry>, No phase/<entry>)
        if "/" in dep and not dep.startswith(("staged:", "spec:")):
            parts = dep.split("/")
            if len(parts) == 3 and (not parsed or f"{parts[0]}/{parts[1]}" in scope_state_map):
                dep = parts[2]
            elif len(parts) == 2 and parts[0] == "No phase":
                dep = parts[1]

        if dep.startswith("staged:"):
            sname = dep[len("staged:") :]
            reasons.append(f"upstream staged entry 'staged:{sname}' has not been resolved and merged")
            continue

        clean_stem = dep[len("spec:") :] if dep.startswith("spec:") else dep
        if clean_stem.endswith(".md"):
            clean_stem = clean_stem[:-3]

        if parsed and clean_stem in parsed["stem_to_entry"]:
            mapped = parsed["stem_to_entry"][clean_stem]
            if mapped.startswith("staged:"):
                reasons.append(f"upstream staged dependency '{mapped}' is not yet resolved and merged")
                continue
            clean_stem = mapped.split(":", 1)[1]

        if f"{clean_stem}.md" in staged_names:
            reasons.append(f"upstream staged file '{clean_stem}.md' is still in staging")
            continue
        if clean_stem in jobs:
            reasons.append(f"upstream job '{clean_stem}' is still open")
            continue
        if (main_top / ".cjig" / "specs" / f"{clean_stem}.md").is_file():
            reasons.append(f"upstream spec '{clean_stem}' is waiting on trunk (not yet opened and merged)")
            continue
        hdir = main_top / ".cjig" / "handoffs"
        if hdir.is_dir():
            partial_notes = list(hdir.glob(f"{clean_stem.replace('/', '-')}-*.md"))
            if partial_notes and clean_stem not in done_specs:
                reasons.append(f"upstream '{clean_stem}' has only a partial handoff on trunk")
                continue
        if clean_stem not in done_specs:
            reasons.append(f"upstream dependency '{raw_dep}' is not complete on trunk")

    return reasons


def retarget_roadmap_touches_on_rename(main_top: Path, trunk: str, branch: str) -> list[str]:
    """Update scope 'touches' entries in .cjig/roadmap.json when docs/ pages are renamed in a merged job."""
    rm_fp = main_top / ".cjig" / "roadmap.json"
    if not rm_fp.is_file():
        return []
    diff_p = run_git(main_top, "diff", "-M", "--name-status", f"{trunk}...{branch}")
    renames: dict[str, str] = {}
    for ln in diff_p.stdout.splitlines():
        parts = ln.split("\t")
        if len(parts) >= 3 and parts[0].startswith("R") and parts[1].startswith("docs/") and parts[2].startswith("docs/"):
            renames[parts[1].strip()] = parts[2].strip()
    if not renames:
        return []

    raw_doc = json.loads(rm_fp.read_text(encoding="utf-8"))
    updated: list[str] = []
    all_scope_lists = [*(ph.get("scopes", []) for ph in raw_doc.get("phases", [])), [x for x in raw_doc.get("no_phase", []) if isinstance(x, dict) and "id" in x]]
    for sc_list in all_scope_lists:
        for sc in sc_list:
            touches = sc.get("touches", [])
            new_t = [renames.get(t, t) for t in touches]
            if new_t != touches:
                sc["touches"] = new_t
                updated.append(sc.get("id", "scope"))
    if updated:
        write_json(rm_fp, raw_doc)
    return updated


def check_roadmap_commit_rules(
    top: Path,
    main_top: Path,
    trunk: str,
    in_main_checkout: bool,
    merging: bool,
    changes: list[tuple[str, str]],
    staged_file_text_fn: Callable[[Path, str], str],
) -> list[str]:
    """Enforce roadmap schema, duplicate keys, touches, Scope<->holds sync, dropped scopes, STAGED_CITE, and held staging."""
    errors: list[str] = []
    changed_paths = {rel for _, rel in changes}
    deleted_paths = {rel for st, rel in changes if st == "D"}
    added_or_mod = {rel for st, rel in changes if st != "D"}

    # 1. STAGED_CITE: forbid committed docs/ or .cjig/specs/ citing transient .cjig/staging/<file>.md
    against = trunk if merging else "HEAD"
    for st, rel in changes:
        if st == "D":
            continue
        if (rel.startswith("docs/") or rel.startswith(".cjig/specs/")) and rel.endswith(".md"):
            new_txt = staged_file_text_fn(top, rel)
            old_txt = (git_show_text(top, f"{against}:{rel}") or "") if st != "A" else ""
            old_lines = set(old_txt.splitlines())
            in_fence = False
            for lineno, ln in enumerate(new_txt.splitlines(), 1):
                if ln.strip().startswith("```"):
                    in_fence = not in_fence
                    continue
                if in_fence or ln in old_lines:
                    continue
                if m := re.search(r"\.cjig/staging/[A-Za-z0-9_.-]+\.md\b", ln):
                    errors.append(
                        f"STAGED_CITE: {rel}:{lineno} cites transient staging path '{m.group(0)}' (resolve to .cjig/specs/ or docs/ first)"
                    )

    if not in_main_checkout:
        return errors

    roadmap_relevant = bool(
        changed_paths & {".cjig/roadmap.json"}
        or any(r.startswith((".cjig/specs/", ".cjig/staging/", ".cjig/handoffs/", "docs/")) for r in changed_paths)
    )
    if not roadmap_relevant:
        return errors

    def staged_or_disk_exists(rel: str) -> bool:
        if rel in deleted_paths:
            return False
        if rel in added_or_mod:
            return True
        return (top / rel).is_file()

    def read_staged_or_disk(rel: str) -> str:
        if rel in added_or_mod:
            return staged_file_text_fn(top, rel)
        fp = top / rel
        return fp.read_text(encoding="utf-8", errors="replace") if fp.is_file() else ""

    # 2. Parse & validate .cjig/roadmap.json strictly (rejecting duplicate JSON keys!)
    parsed: dict[str, Any] | None = None
    if staged_or_disk_exists(".cjig/roadmap.json"):
        raw_rm = read_staged_or_disk(".cjig/roadmap.json")
        try:
            rm_doc = loads_strict_json(raw_rm, ".cjig/roadmap.json")
            parsed = validate_roadmap_doc(rm_doc, doc_exists_fn=staged_or_disk_exists)
        except CjigError as exc:
            errors.append(str(exc))
            return errors

    if parsed is None:
        return errors

    # 3. Unheld tracked .cjig/staging/ files check
    ls_stg = run_git(top, "ls-files", "--cached", ".cjig/staging")
    tracked_staging = {ln.strip() for ln in ls_stg.stdout.splitlines() if ln.strip()}
    for st, rel in changes:
        if rel.startswith(".cjig/staging/"):
            if st == "D":
                tracked_staging.discard(rel)
            else:
                tracked_staging.add(rel)
    for rel in sorted(tracked_staging):
        fname = Path(rel).name
        if fname == ".gitignore":
            continue
        if f"staged:{fname}" not in parsed["all_entries"]:
            errors.append(
                f"unheld staging file '{rel}' is tracked in git without being held in .cjig/roadmap.json "
                f"(run 'cjig roadmap hold <scope> staged:{fname}' or 'cjig staging resolve {fname}')"
            )

    # 4. Collect live .cjig/specs/*.md and .cjig/handoffs/*.md (reflecting staged index)
    live_specs: dict[str, str] = {}
    specs_dir = top / ".cjig" / "specs"
    if specs_dir.is_dir():
        for sp in sorted(specs_dir.glob("*.md")):
            rel = sp.relative_to(top).as_posix()
            if rel not in deleted_paths:
                live_specs[sp.stem] = read_staged_or_disk(rel)
    for rel in sorted(added_or_mod):
        if rel.startswith(".cjig/specs/") and rel.endswith(".md"):
            live_specs[Path(rel).stem] = read_staged_or_disk(rel)

    live_handoffs: dict[str, str] = {}
    handoffs_dir = top / ".cjig" / "handoffs"
    if handoffs_dir.is_dir():
        for hp in sorted(handoffs_dir.glob("*.md")):
            rel = hp.relative_to(top).as_posix()
            if rel not in deleted_paths:
                live_handoffs[rel] = read_staged_or_disk(rel)
    for rel in sorted(added_or_mod):
        if rel.startswith(".cjig/handoffs/") and rel.endswith(".md"):
            live_handoffs[rel] = read_staged_or_disk(rel)

    done_stems: set[str] = set()
    for rel, htxt in live_handoffs.items():
        if re.search(r"^-\s+\*\*Partial:\*\*\s*yes\s*$", htxt, re.M):
            continue
        if m := re.search(r"^-\s+\*\*Spec:\*\*\s*(\S+)\s*$", htxt, re.M):
            st_stem = Path(m.group(1).strip()).stem
            if st_stem not in live_specs:
                done_stems.add(st_stem)
        if m_n := re.match(r"^(.+)-\d{4}-\d{2}-\d{2}\.md$", Path(rel).name):
            if m_n.group(1) not in live_specs:
                done_stems.add(m_n.group(1))

    # 5. Two-way Scope: <-> holds invariant
    for ekey, ent in parsed["all_entries"].items():
        holder = ent["holder"]
        if not ekey.startswith("spec:"):
            continue
        stem = ekey.split(":", 1)[1]
        if stem in done_stems and stem not in live_specs:
            continue
        if stem not in live_specs:
            errors.append(
                f"Scope/holds mismatch: roadmap scope '{holder}' holds '{ekey}', but '.cjig/specs/{stem}.md' does not exist"
            )
            continue
        hdrs = extract_spec_headers(live_specs[stem])
        spec_scope = hdrs["scope"] or "No phase"
        if spec_scope != holder:
            errors.append(
                f"Scope/holds mismatch: '.cjig/specs/{stem}.md' has 'Scope: {spec_scope}' while roadmap holds '{ekey}' under '{holder}'"
            )

    for stem, stxt in sorted(live_specs.items()):
        hdrs = extract_spec_headers(stxt)
        spec_scope = hdrs["scope"]
        if not spec_scope or spec_scope == "No phase":
            continue
        ekey = f"spec:{stem}"
        if spec_scope not in parsed["all_scopes"]:
            errors.append(
                f"Scope/holds mismatch: '.cjig/specs/{stem}.md' cites nonexistent roadmap scope '{spec_scope}'"
            )
        elif parsed["all_entries"].get(ekey, {}).get("holder") != spec_scope:
            errors.append(
                f"Scope/holds mismatch: '.cjig/specs/{stem}.md' cites 'Scope: {spec_scope}', which does not hold '{ekey}' in .cjig/roadmap.json"
            )

    # 6. Dropped/renamed scope protection across specs/ and handoffs/
    if ".cjig/roadmap.json" in changed_paths:
        old_rm_txt = git_show_text(main_top, f"{trunk}:.cjig/roadmap.json")
        if old_rm_txt:
            try:
                old_parsed = validate_roadmap_doc(json.loads(old_rm_txt))
                dropped_scopes = set(old_parsed["all_scopes"]) - set(parsed["all_scopes"])
                for dropped in sorted(dropped_scopes):
                    for stem, stxt in sorted(live_specs.items()):
                        if extract_spec_headers(stxt)["scope"] == dropped:
                            errors.append(
                                f"dropped scope '{dropped}' is still cited by '.cjig/specs/{stem}.md'; re-point it in the same commit"
                            )
                    for rel, htxt in sorted(live_handoffs.items()):
                        if re.search(rf"^-\s+\*\*Scope:\*\*\s*{re.escape(dropped)}\s*$", htxt, re.M):
                            errors.append(
                                f"dropped scope '{dropped}' is still cited by handoff note '{rel}'; re-point it in the same commit"
                            )
            except Exception:
                pass

    return errors


def _entry_topo_layers(holds: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not holds:
        return []
    by_key = {h["entry"]: h for h in holds}
    stem_map: dict[str, str] = {}
    for k in by_key:
        st = k.split(":", 1)[1]
        if st.endswith(".md"):
            st = st[:-3]
        stem_map[st] = k

    local_deps: dict[str, set[str]] = {}
    for k, h in by_key.items():
        ds: set[str] = set()
        for a in h.get("after", []):
            if a in by_key:
                ds.add(a)
            elif a in stem_map:
                ds.add(stem_map[a])
            elif a.endswith(".md") and a[:-3] in stem_map:
                ds.add(stem_map[a[:-3]])
        local_deps[k] = ds

    depth: dict[str, int] = {}

    def get_depth(k: str, seen: set[str]) -> int:
        if k in depth:
            return depth[k]
        if k in seen or not local_deps[k]:
            depth[k] = 0
            return 0
        d = 1 + max(get_depth(dep, seen | {k}) for dep in local_deps[k])
        depth[k] = d
        return d

    for k in by_key:
        get_depth(k, set())

    max_d = max(depth.values(), default=0)
    layers: list[list[dict[str, Any]]] = [[] for _ in range(max_d + 1)]
    for h in holds:
        layers[depth[h["entry"]]].append(h)
    return layers


def render_roadmap_summary(
    view: dict[str, Any],
    *,
    phase_filter: str | None = None,
    type_filter: str | None = None,
    state_filter: str | None = None,
    label_filter: str | None = None,
) -> str:
    lines: list[str] = []
    for ph in view["phases"]:
        if phase_filter and ph["name"].lower() != phase_filter.lower():
            continue
        if type_filter and ph["type"].lower() != type_filter.lower():
            continue
        blk_tag = ", blocked" if ph["blocked"] else ""
        after_tag = f" (after: {', '.join(ph['after'])})" if ph["after"] else ""
        lines.append(f"Phase: {ph['name']} [{ph['type']} | {ph['state']}{blk_tag}]{after_tag}")
        for sc in ph["scopes"]:
            if state_filter and sc["state"].lower() != state_filter.lower():
                continue
            if label_filter and label_filter not in sc.get("labels", []):
                continue
            s_blk = ", blocked" if sc["blocked"] else ""
            s_after = f" after=[{', '.join(sc['after'])}]" if sc["after"] else ""
            lines.append(f"  Scope {sc['full_id']} [{sc['state']}{s_blk}]{s_after}: {sc.get('text', '')}".rstrip(": "))
            for h in sc["holds"]:
                h_blk = ", blocked" if h["blocked"] else ""
                h_after = f" <- after [{', '.join(h['after'])}]" if h["after"] else ""
                lines.append(f"    - {h['entry']} ({h['state']}{h_blk}){h_after}")
        for ex in ph["exit"]:
            mark = "x" if ex["done"] else " "
            lines.append(f"  Exit [{mark}]: {ex['text']}")

    np_scopes = view["no_phase"]["scopes"]
    np_entries = view["no_phase"]["entries"]
    if not phase_filter and not type_filter and (np_scopes or np_entries):
        lines.append("No phase:")
        for sc in np_scopes:
            if state_filter and sc["state"].lower() != state_filter.lower():
                continue
            if label_filter and label_filter not in sc.get("labels", []):
                continue
            s_blk = ", blocked" if sc["blocked"] else ""
            lines.append(f"  Scope {sc['full_id']} [{sc['state']}{s_blk}]: {sc.get('text', '')}".rstrip(": "))
            for h in sc["holds"]:
                h_blk = ", blocked" if h["blocked"] else ""
                h_after = f" <- after [{', '.join(h['after'])}]" if h["after"] else ""
                lines.append(f"    - {h['entry']} ({h['state']}{h_blk}){h_after}")
        for e in np_entries:
            e_blk = ", blocked" if e["blocked"] else ""
            e_after = f" <- after [{', '.join(e['after'])}]" if e["after"] else ""
            lines.append(f"  - {e['entry']} ({e['state']}{e_blk}){e_after}")

    return "\n".join(lines) if lines else "Roadmap is empty."


def render_roadmap_ascii(view: dict[str, Any], width: int = 100) -> str:
    """Render ASCII topological dependency box chart across phases, scopes, and intra-scope DAGs."""
    lines: list[str] = []

    def render_scope_box(sc: dict[str, Any]) -> list[str]:
        s_blk = "|blocked" if sc["blocked"] else ""
        hdr = f"{sc['full_id']} [{sc['state']}{s_blk}]"
        layers = _entry_topo_layers(sc["holds"])
        col_strs: list[str] = []
        for layer in layers:
            cells = [
                f"[{h['entry']} ({h['state']}{'|blk' if h['blocked'] else ''})]"
                for h in layer
            ]
            col_strs.append(" + ".join(cells))
        dag_line = " --> ".join(col_strs) if col_strs else "(no held entries)"
        inner_w = min(max(len(hdr), len(dag_line), 24), max(40, width - 6))
        border = "+" + "-" * (inner_w + 2) + "+"
        out = [
            f"  {border}",
            f"  | {hdr.ljust(inner_w)} |",
            f"  | {dag_line.ljust(inner_w)} |",
            f"  {border}",
        ]
        if sc["after"]:
            out.insert(0, f"  waits on: {', '.join(sc['after'])}")
        return out

    for ph in view["phases"]:
        blk = "|blocked" if ph["blocked"] else ""
        lines.append(f"=== {ph['name']} ({ph['type']} | {ph['state']}{blk}) ===")
        if not ph["scopes"]:
            lines.append("  (no scopes)")
        for sc in ph["scopes"]:
            lines.extend(render_scope_box(sc))
        lines.append("")

    if view["no_phase"]["scopes"] or view["no_phase"]["entries"]:
        lines.append("=== No phase ===")
        for sc in view["no_phase"]["scopes"]:
            lines.extend(render_scope_box(sc))
        for e in view["no_phase"]["entries"]:
            e_after = f" (after: {', '.join(e['after'])})" if e["after"] else ""
            lines.append(f"  * [{e['entry']} ({e['state']})]{e_after}")
    return "\n".join(lines).rstrip() if lines else "Roadmap is empty."


def roadmap_next_steps(main_top: Path, jobs: dict[str, Any]) -> list[str]:
    """Walk phases up to 'current' first, then loose staged/specs, and finally 'No phase' items last."""
    hints: list[str] = []
    if not (main_top / ".cjig" / "roadmap.json").is_file():
        return hints
    try:
        _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        view = derive_roadmap_view(main_top, jobs, parsed)
    except CjigError as exc:
        return [f"roadmap error: {exc}"]

    # 1. Active unblocked phases up to 'current'
    for ph in view["phases"]:
        if ph["state"] in {"done", "empty"} or ph["blocked"]:
            continue
        for sc in ph["scopes"]:
            if sc["state"] == "done" or sc["blocked"]:
                continue
            for h in sc["holds"]:
                if h["state"] == "waiting" and not h["blocked"]:
                    ekey = h["entry"]
                    if ekey.startswith("spec:"):
                        stem = ekey.split(":", 1)[1]
                        hints.append(
                            f"roadmap next ({sc['full_id']}): cjig open {stem} --spec .cjig/specs/{stem}.md"
                        )
                        return hints
                    sname = ekey.split(":", 1)[1]
                    hints.append(
                        f"roadmap next ({sc['full_id']}): cjig staging resolve {sname}"
                    )
                    return hints
        if ph["state"] == "current":
            break

    # 2. Unheld waiting specs on trunk (if unblocked)
    specs_dir = main_top / ".cjig" / "specs"
    held_spec_stems = {
        k.split(":", 1)[1] for k in parsed["all_entries"] if k.startswith("spec:")
    }
    active_stems = _under_way_spec_stems(jobs)
    if specs_dir.is_dir():
        for sp in sorted(specs_dir.glob("*.md")):
            if sp.stem not in held_spec_stems and sp.stem not in active_stems:
                unsat = unsatisfied_dependencies(main_top, jobs, f".cjig/specs/{sp.name}")
                if not unsat:
                    hints.append(f"waiting spec: cjig open {sp.stem} --spec .cjig/specs/{sp.name}")
                    return hints

    # 3. 'No phase' scopes and entries offered LAST (asking which phase they belong in)
    for sc in view["no_phase"]["scopes"]:
        if sc["state"] != "done":
            hints.append(
                f"unphased scope '{sc['full_id']}' waiting for phase placement: "
                f"run 'cjig roadmap place {sc['id']} <phase>' (or open after placing)"
            )
            return hints
    for e in view["no_phase"]["entries"]:
        if e["state"] == "waiting" and not e["blocked"]:
            hints.append(
                f"unphased entry '{e['entry']}' in No phase: place in a scope via 'cjig roadmap hold <phase>/<scope> {e['entry']}'"
            )
            return hints

    return hints


def _migrate_inbound_staged_to_cjig(main_top: Path, fname: str) -> Path:
    local_stg = main_top / ".cjig" / "staging" / fname
    if local_stg.is_file():
        return local_stg
    for cand in (
        main_top / ".jig" / "project" / "staging" / fname,
        main_top / ".jig" / "staging" / fname,
        feedback_dir() / fname,
    ):
        if cand.is_file():
            local_stg.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cand, local_stg)
            cand.unlink(missing_ok=True)
            return local_stg
    return local_stg


def _canonicalize_entry_arg(main_top: Path, raw_arg: str) -> tuple[str, list[str]]:
    """Normalize CLI entry argument into ('staged:<file.md>' | 'spec:<stem>', auto_after_list)."""
    s = raw_arg.strip()
    if s.startswith("staged:") or (s.endswith(".md") and not s.startswith(".cjig/specs/")):
        fname = s[len("staged:") :] if s.startswith("staged:") else Path(s).name
        if not fname.endswith(".md"):
            fname = f"{fname}.md"
        local_stg = _migrate_inbound_staged_to_cjig(main_top, fname)
        if not local_stg.is_file():
            raise CjigError(f"staged file not found: .cjig/staging/{fname}")
        rec = read_staged(local_stg)
        return f"staged:{fname}", list(rec.get("after", []))

    stem = s[len("spec:") :] if s.startswith("spec:") else Path(s).stem
    if stem.endswith(".md"):
        stem = stem[:-3]
    spec_fp = main_top / ".cjig" / "specs" / f"{stem}.md"
    if not spec_fp.is_file():
        raise CjigError(f"spec file not found: .cjig/specs/{stem}.md")
    hdrs = extract_spec_headers(spec_fp.read_text(encoding="utf-8", errors="ignore"))
    return f"spec:{stem}", list(hdrs["after"])


def _sync_held_files_on_disk(main_top: Path, parsed: dict[str, Any]) -> None:
    """Sync held specs' Scope: headers and `git add -f` held staged files (`finish_held`)."""
    for ekey, ent in parsed["all_entries"].items():
        holder = ent["holder"]
        if ekey.startswith("spec:"):
            stem = ekey.split(":", 1)[1]
            spec_fp = main_top / ".cjig" / "specs" / f"{stem}.md"
            if spec_fp.is_file():
                update_spec_scope_header(spec_fp, holder)
        elif ekey.startswith("staged:"):
            fname = ekey.split(":", 1)[1]
            stg_fp = _migrate_inbound_staged_to_cjig(main_top, fname)
            if stg_fp.is_file():
                run_git(main_top, "add", "-f", f".cjig/staging/{fname}", check=False)


def cmd_roadmap(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    trunk, _, _, jobs = load_board(main_top)
    rm_fp = main_top / ".cjig" / "roadmap.json"
    new_draft_fp = state_dir(main_top, create=False) / "roadmap-draft.json"
    legacy_draft_fp = common / "cjig" / "roadmap-draft.json"

    if args.draft:
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap --draft' on trunk")
        raw_doc, _ = load_roadmap_from_disk(main_top, validate_docs=False)
        draft_out = state_dir(main_top, create=True) / "roadmap-draft.json"
        write_json(draft_out, raw_doc)
        print(str(draft_out))
        return 0

    if args.edit:
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap --edit' on trunk")
        if args.file:
            src_fp = Path(args.file).expanduser().resolve()
        elif new_draft_fp.is_file():
            src_fp = new_draft_fp
        elif legacy_draft_fp.is_file():
            src_fp = legacy_draft_fp
        else:
            src_fp = new_draft_fp
        if not src_fp.is_file():
            die(f"roadmap draft file not found: {src_fp} (run 'cjig roadmap --draft' first)")
        new_doc = loads_strict_json(src_fp.read_text(encoding="utf-8"), str(src_fp))
        new_parsed = validate_roadmap_doc(new_doc, doc_exists_fn=lambda rel: (main_top / rel).is_file())
        if rm_fp.is_file():
            _, old_parsed = load_roadmap_from_disk(main_top, validate_docs=False)
            dropped = set(old_parsed["all_scopes"]) - set(new_parsed["all_scopes"])
            for dsc in sorted(dropped):
                specs_dir = main_top / ".cjig" / "specs"
                if specs_dir.is_dir():
                    for sp in sorted(specs_dir.glob("*.md")):
                        if extract_spec_headers(sp.read_text(encoding="utf-8", errors="ignore"))["scope"] == dsc:
                            die(f"cannot drop scope '{dsc}': still cited by .cjig/specs/{sp.name}")
                hdir = main_top / ".cjig" / "handoffs"
                if hdir.is_dir():
                    for hp in sorted(hdir.glob("*.md")):
                        if re.search(rf"^-\s+\*\*Scope:\*\*\s*{re.escape(dsc)}\s*$", hp.read_text(encoding="utf-8", errors="ignore"), re.M):
                            die(f"cannot drop scope '{dsc}': still cited by .cjig/handoffs/{hp.name}")
        write_json(rm_fp, new_doc)
        _sync_held_files_on_disk(main_top, new_parsed)
        if not args.file and src_fp in {new_draft_fp, legacy_draft_fp}:
            src_fp.unlink(missing_ok=True)
        print("cjig: validated and applied .cjig/roadmap.json")
        return 0

    sub = args.roadmap_cmd

    if sub == "show":
        _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        view = derive_roadmap_view(main_top, jobs, parsed)
        print(render_roadmap_ascii(view, width=args.width))
        return 0

    if sub == "hold":
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap hold' on trunk")
        if not args.holder or not args.entries:
            die("usage: cjig roadmap hold <holder> <entry>... [--after <dep>...]")
        raw_doc, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        holder_arg = args.holder.strip()

        # Resolve target holder container list & canonical holder_id
        target_holds_list: list[Any] | None = None
        canonical_holder = ""
        if holder_arg == "No phase":
            canonical_holder = "No phase"
            target_holds_list = raw_doc.setdefault("no_phase", [])
        elif holder_arg.startswith("No phase/"):
            sid = holder_arg.split("/", 1)[1].strip()
            canonical_holder = f"No phase/{sid}"
            np_list = raw_doc.setdefault("no_phase", [])
            for item in np_list:
                if isinstance(item, dict) and item.get("id") == sid:
                    target_holds_list = item.setdefault("holds", [])
                    break
            if target_holds_list is None:
                new_sc: dict[str, Any] = {"id": sid, "text": args.text or "", "holds": []}
                np_list.append(new_sc)
                target_holds_list = new_sc["holds"]
        elif "/" in holder_arg:
            ph_name, sid = holder_arg.split("/", 1)
            for ph in raw_doc.get("phases", []):
                if ph.get("name") == ph_name:
                    for sc in ph.get("scopes", []):
                        if sc.get("id") == sid:
                            canonical_holder = f"{ph_name}/{sid}"
                            target_holds_list = sc.setdefault("holds", [])
                            break
                    if target_holds_list is None and args.create_scope:
                        new_sc = {"id": sid, "text": args.text or "", "holds": []}
                        ph.setdefault("scopes", []).append(new_sc)
                        canonical_holder = f"{ph_name}/{sid}"
                        target_holds_list = new_sc["holds"]
                    break
            if target_holds_list is None:
                die(f"roadmap scope '{holder_arg}' not found (pass --create-scope if adding a new scope to an existing phase)")
        else:
            matches = parsed["short_scope_map"].get(holder_arg, [])
            if len(matches) == 1:
                canonical_holder = matches[0]
                if canonical_holder.startswith("No phase/"):
                    sid = canonical_holder.split("/", 1)[1]
                    for item in raw_doc.get("no_phase", []):
                        if isinstance(item, dict) and item.get("id") == sid:
                            target_holds_list = item.setdefault("holds", [])
                else:
                    ph_name, sid = canonical_holder.split("/", 1)
                    for ph in raw_doc.get("phases", []):
                        if ph.get("name") == ph_name:
                            for sc in ph.get("scopes", []):
                                if sc.get("id") == sid:
                                    target_holds_list = sc.setdefault("holds", [])
            elif len(matches) > 1:
                die(f"ambiguous scope '{holder_arg}': matches {', '.join(matches)}")
            else:
                die(f"unknown scope '{holder_arg}' (use 'No phase/<scope>' to create an unphased scope)")

        assert target_holds_list is not None

        def remove_existing_entry(ekey: str) -> list[str]:
            prior_after: list[str] = []
            for ph in raw_doc.get("phases", []):
                for sc in ph.get("scopes", []):
                    kept = []
                    for h in sc.get("holds", []):
                        n = normalize_entry_item(h)
                        if n["entry"] == ekey:
                            prior_after = n["after"]
                        else:
                            kept.append(h)
                    sc["holds"][:] = kept
            kept_np = []
            for item in raw_doc.get("no_phase", []):
                if isinstance(item, dict) and "id" in item:
                    kept_h = []
                    for h in item.get("holds", []):
                        n = normalize_entry_item(h)
                        if n["entry"] == ekey:
                            prior_after = n["after"]
                        else:
                            kept_h.append(h)
                    item["holds"][:] = kept_h
                    kept_np.append(item)
                else:
                    n = normalize_entry_item(item)
                    if n["entry"] == ekey:
                        prior_after = n["after"]
                    else:
                        kept_np.append(item)
            raw_doc["no_phase"][:] = kept_np
            return prior_after

        def rewrite_no_phase_refs(ekey: str, new_holder: str) -> None:
            stem = ekey.split(":", 1)[1]
            old_refs = {f"No phase/{ekey}", f"No phase/{stem}"}
            new_ref = f"{new_holder}/{ekey}" if new_holder != "No phase" else ekey
            for ph in raw_doc.get("phases", []):
                ph["after"] = [new_ref if a in old_refs else a for a in ph.get("after", [])]
                for sc in ph.get("scopes", []):
                    sc["after"] = [new_ref if a in old_refs else a for a in sc.get("after", [])]
                    for idx, h in enumerate(sc.get("holds", [])):
                        n = normalize_entry_item(h)
                        if any(a in old_refs for a in n["after"]):
                            n["after"] = [new_ref if a in old_refs else a for a in n["after"]]
                            sc["holds"][idx] = serialize_entry_item(n)

        canonical_batch = [_canonicalize_entry_arg(main_top, raw_ent) for raw_ent in args.entries]
        known_entries = set(parsed["all_entries"]) | {ek for ek, _ in canonical_batch}
        for ekey, auto_after in canonical_batch:
            prior_after = remove_existing_entry(ekey)
            merged_after: list[str] = []
            for a in [*prior_after, *auto_after, *(args.after or [])]:
                clean_a = f"staged:{a}" if a.endswith(".md") and f"staged:{a}" in known_entries else (a[:-3] if a.endswith(".md") else a)
                if clean_a and clean_a not in merged_after:
                    merged_after.append(clean_a)
            target_holds_list.append(serialize_entry_item({"entry": ekey, "after": merged_after, "note": ""}))
            if canonical_holder != "No phase":
                rewrite_no_phase_refs(ekey, canonical_holder)

        new_parsed = validate_roadmap_doc(raw_doc, doc_exists_fn=lambda rel: (main_top / rel).is_file())
        write_json(rm_fp, raw_doc)
        _sync_held_files_on_disk(main_top, new_parsed)
        print(f"cjig: held {len(args.entries)} entry(ies) under '{canonical_holder}'")
        return 0

    if sub == "unhold":
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap unhold' on trunk")
        raw_doc, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        to_remove: set[str] = set()
        for raw_ent in args.entries:
            s = raw_ent.strip()
            if s in parsed["all_entries"]:
                to_remove.add(s)
            elif s in parsed["stem_to_entry"]:
                to_remove.add(parsed["stem_to_entry"][s])
            elif f"staged:{s}" in parsed["all_entries"]:
                to_remove.add(f"staged:{s}")
            elif f"spec:{s}" in parsed["all_entries"]:
                to_remove.add(f"spec:{s}")
            else:
                die(f"entry '{s}' is not held in .cjig/roadmap.json")

        for ph in raw_doc.get("phases", []):
            for sc in ph.get("scopes", []):
                sc["holds"] = [h for h in sc.get("holds", []) if normalize_entry_item(h)["entry"] not in to_remove]
        new_np = []
        for item in raw_doc.get("no_phase", []):
            if isinstance(item, dict) and "id" in item:
                item["holds"] = [h for h in item.get("holds", []) if normalize_entry_item(h)["entry"] not in to_remove]
                new_np.append(item)
            elif normalize_entry_item(item)["entry"] not in to_remove:
                new_np.append(item)
        raw_doc["no_phase"] = new_np

        validate_roadmap_doc(raw_doc, doc_exists_fn=lambda rel: (main_top / rel).is_file())
        write_json(rm_fp, raw_doc)
        for ekey in to_remove:
            if ekey.startswith("spec:"):
                stem = ekey.split(":", 1)[1]
                update_spec_scope_header(main_top / ".cjig" / "specs" / f"{stem}.md", "No phase")
            elif ekey.startswith("staged:"):
                fname = ekey.split(":", 1)[1]
                run_git(main_top, "rm", "--cached", "--quiet", f".cjig/staging/{fname}", check=False)
        print(f"cjig: unheld {', '.join(sorted(to_remove))}")
        return 0

    if sub == "place":
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap place' on trunk")
        raw_doc, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        sc_arg = args.scope.strip()
        sid = sc_arg.split("/", 1)[1] if sc_arg.startswith("No phase/") else sc_arg
        old_full = f"No phase/{sid}"
        target_phase = args.target_phase.strip()
        new_full = f"{target_phase}/{sid}"

        moved_scope: dict[str, Any] | None = None
        kept_np: list[Any] = []
        for item in raw_doc.get("no_phase", []):
            if isinstance(item, dict) and item.get("id") == sid:
                moved_scope = item
            else:
                kept_np.append(item)
        if moved_scope is None:
            die(f"unphased scope '{old_full}' not found in no_phase")

        dest_ph: dict[str, Any] | None = None
        for ph in raw_doc.get("phases", []):
            if ph.get("name") == target_phase:
                dest_ph = ph
                break
        if dest_ph is None:
            die(f"phase '{target_phase}' not found in .cjig/roadmap.json")

        raw_doc["no_phase"] = kept_np
        dest_ph.setdefault("scopes", []).append(moved_scope)

        def rewrite_ref_str(r: str) -> str:
            if r == old_full:
                return new_full
            if r.startswith(old_full + "/"):
                return new_full + r[len(old_full) :]
            return r

        for ph in raw_doc.get("phases", []):
            ph["after"] = [rewrite_ref_str(a) for a in ph.get("after", [])]
            ph["needed_by"] = [rewrite_ref_str(a) for a in ph.get("needed_by", [])]
            for sc in ph.get("scopes", []):
                sc["after"] = [rewrite_ref_str(a) for a in sc.get("after", [])]
                sc["needed_by"] = [rewrite_ref_str(a) for a in sc.get("needed_by", [])]
                for idx, h in enumerate(sc.get("holds", [])):
                    n = normalize_entry_item(h)
                    n["after"] = [rewrite_ref_str(a) for a in n["after"]]
                    sc["holds"][idx] = serialize_entry_item(n)

        for item in raw_doc.get("no_phase", []):
            if isinstance(item, dict) and "id" in item:
                item["after"] = [rewrite_ref_str(a) for a in item.get("after", [])]

        new_parsed = validate_roadmap_doc(raw_doc, doc_exists_fn=lambda rel: (main_top / rel).is_file())
        write_json(rm_fp, raw_doc)
        _sync_held_files_on_disk(main_top, new_parsed)

        # Also update any completed handoff notes citing No phase/<sid>
        hdir = main_top / ".cjig" / "handoffs"
        if hdir.is_dir():
            for hp in hdir.glob("*.md"):
                htxt = hp.read_text(encoding="utf-8")
                updated = re.sub(
                    rf"^(-\s+\*\*Scope:\*\*\s*){re.escape(old_full)}\s*$",
                    rf"\g<1>{new_full}",
                    htxt,
                    flags=re.M,
                )
                if updated != htxt:
                    hp.write_text(updated, encoding="utf-8")

        print(f"cjig: placed '{old_full}' -> '{new_full}'")
        return 0

    # Default: query (`--json` / `--id` / text summary)
    _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
    view = derive_roadmap_view(main_top, jobs, parsed)

    if args.json_out:
        if args.item_id:
            q = args.item_id.strip()
            for ph in view["phases"]:
                if ph["name"] == q:
                    print(json.dumps(ph, indent=2, ensure_ascii=False))
                    return 0
                for sc in ph["scopes"]:
                    if sc["full_id"] == q or sc["id"] == q:
                        print(json.dumps(sc, indent=2, ensure_ascii=False))
                        return 0
                    for h in sc["holds"]:
                        if h["entry"] == q or h["entry"].split(":", 1)[1] == q:
                            print(json.dumps(h, indent=2, ensure_ascii=False))
                            return 0
            for sc in view["no_phase"]["scopes"]:
                if sc["full_id"] == q or sc["id"] == q:
                    print(json.dumps(sc, indent=2, ensure_ascii=False))
                    return 0
                for h in sc["holds"]:
                    if h["entry"] == q or h["entry"].split(":", 1)[1] == q:
                        print(json.dumps(h, indent=2, ensure_ascii=False))
                        return 0
            for e in view["no_phase"]["entries"]:
                if e["entry"] == q or e["entry"].split(":", 1)[1] == q:
                    print(json.dumps(e, indent=2, ensure_ascii=False))
                    return 0
            die(f"roadmap id '{q}' not found")
        print(json.dumps(view, indent=2, ensure_ascii=False))
        return 0

    print(
        render_roadmap_summary(
            view,
            phase_filter=args.phase,
            type_filter=args.rtype,
            state_filter=args.state,
            label_filter=args.label,
        )
    )
    return 0
