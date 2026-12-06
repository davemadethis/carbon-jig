#!/usr/bin/env python3
"""Zero-dependency stdlib-Python MCP App server for Carbon Jig's visual decision panel.

Serves `ui://cjig/decision-panel.html` (`text/html;profile=mcp-app`) and tools:
- `present_decisions`: inline unified button panel for questions & proposed paths forward
- `open_decisions_pane`: side-pane / global view entrypoint for active decisions & held items
- `get_decision_panel_state` (app-only): hydrates saved draft & submitted status across inline iframe reloads
- `save_decision_draft` (app-only): eager draft persistence across iframe reloads
- `submit_decisions` (app-only): validates choices, updates held/elaboration state, formats user turn message
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SERVER_NAME = "carbon-jig-ui"
SERVER_VERSION = "1.0.2"
DEFAULT_PROTOCOL_VERSION = "2025-03-26"
APP_RESOURCE_URI = "ui://cjig/decision-panel.html"
APP_MIME_TYPE = "text/html;profile=mcp-app"
MAX_STDIO_FRAME_BYTES = 16 * 1024 * 1024


class DeckStore:
    """Persistent JSON store for held items, pending elaborations, and active panel drafts."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.state_file = data_dir / "decks.json"

    def load(self) -> dict[str, Any]:
        if not self.state_file.is_file():
            return {"decks": {}, "last_deck_id": "default"}
        try:
            doc = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(doc, dict) and isinstance(doc.get("decks"), dict):
                return doc
        except (OSError, json.JSONDecodeError) as exc:
            sys.stderr.write(f"cjig-ui: failed reading {self.state_file}, resetting state: {exc}\n")
        return {"decks": {}, "last_deck_id": "default"}

    def save(self, doc: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_name(f"{self.state_file.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_file)

    def get_deck(self, doc: dict[str, Any], deck_id: str) -> dict[str, Any]:
        decks = doc.setdefault("decks", {})
        if deck_id not in decks or not isinstance(decks[deck_id], dict):
            decks[deck_id] = {
                "held_items": {},
                "pending_elaboration": {},
                "drafts": {},
                "submitted_panels": {},
                "last_panel": None,
            }
        deck = decks[deck_id]
        deck.setdefault("held_items", {})
        deck.setdefault("pending_elaboration", {})
        deck.setdefault("drafts", {})
        deck.setdefault("submitted_panels", {})
        deck.setdefault("last_panel", None)
        return deck


def _slugify(raw: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
    return s or fallback


def _normalize_options(raw_options: Any, item_id: str) -> list[dict[str, Any]]:
    if raw_options is None:
        return []
    if not isinstance(raw_options, list):
        raise ValueError(f"item '{item_id}': 'options' must be a list")
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, raw_opt in enumerate(raw_options, 1):
        if isinstance(raw_opt, str):
            label = raw_opt.strip()
            if not label:
                continue
            oid = _slugify(label, f"opt-{idx}")
            desc = ""
            rec = False
        elif isinstance(raw_opt, dict):
            label = str(raw_opt.get("label", "") or "").strip()
            if not label:
                raise ValueError(f"item '{item_id}': option #{idx} requires non-empty 'label'")
            oid = str(raw_opt.get("id", "") or "").strip() or _slugify(label, f"opt-{idx}")
            desc = str(raw_opt.get("description", "") or "").strip()
            rec = bool(raw_opt.get("recommended", False))
        else:
            raise ValueError(f"item '{item_id}': option #{idx} must be an object or string")
        base_oid = oid
        suffix = 2
        while oid in seen_ids:
            oid = f"{base_oid}-{suffix}"
            suffix += 1
        seen_ids.add(oid)
        out.append({
            "id": oid,
            "label": label,
            "description": desc,
            "recommended": rec,
        })
    return out


def _normalize_item(
    raw: Any,
    idx: int,
    *,
    is_held: bool,
    pending_elab: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"item #{idx} must be an object")
    title = str(raw.get("title", "") or raw.get("question", "") or "").strip()
    if not title:
        raise ValueError(f"item #{idx} requires non-empty 'title'")
    raw_id = str(raw.get("id", "") or "").strip()
    item_id = raw_id or _slugify(title[:48], f"item-{idx}")
    summary = str(raw.get("summary", "") or "").strip()
    context = str(raw.get("context", "") or raw.get("background", "") or "").strip()
    elab_rec = pending_elab.get(item_id) if isinstance(pending_elab.get(item_id), dict) else None
    elaborated = bool(raw.get("elaborated", False)) or bool(context) or (elab_rec is not None)
    explicit_round = int(raw.get("elaboration_round", 0) or 0)
    inferred_round = int(elab_rec.get("round", 1)) if elab_rec else (1 if elaborated else 0)
    elab_round = max(explicit_round, inferred_round)
    options = _normalize_options(raw.get("options", []), item_id)
    return {
        "id": item_id,
        "title": title,
        "summary": summary,
        "context": context,
        "elaborated": elaborated,
        "elaborationRound": elab_round,
        "held": is_held,
        "multiSelect": bool(raw.get("multi_select", raw.get("multiSelect", False))),
        "options": options,
        "metaActions": ["elaborate", "hold", "other"],
    }


def _tool_error(msg: str) -> dict[str, Any]:
    return {
        "isError": True,
        "content": [{"type": "text", "text": f"cjig-ui error: {msg}"}],
    }


def _merge_saved_item_fields(item: dict[str, Any], saved: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(saved, dict):
        return item
    if not item.get("options") and isinstance(saved.get("options"), list):
        item["options"] = list(saved["options"])
    if not item.get("summary") and saved.get("summary"):
        item["summary"] = str(saved["summary"])
    if not item.get("context") and saved.get("context"):
        item["context"] = str(saved["context"])
    item["elaborated"] = bool(item.get("elaborated", False) or saved.get("elaborated", False) or bool(item.get("context")))
    item["elaborationRound"] = max(int(item.get("elaborationRound", 0) or 0), int(saved.get("elaborationRound", 0) or 0))
    item["multiSelect"] = bool(item.get("multiSelect", False) or saved.get("multiSelect", False))
    return item


def _seed_item_draft(item: dict[str, Any], default_mode: str, prev_entry: Any) -> dict[str, Any]:
    base = {
        "mode": default_mode,
        "selected": [],
        "otherText": "",
        "elaborateNote": "",
    }
    if not isinstance(prev_entry, dict):
        return base
    base["otherText"] = str(prev_entry.get("otherText", "") or "")
    base["elaborateNote"] = str(prev_entry.get("elaborateNote", "") or "")
    pmode = str(prev_entry.get("mode", "") or "").strip()
    if pmode == "option":
        valid_ids = {str(o["id"]) for o in item.get("options", []) if isinstance(o, dict) and "id" in o}
        psel = [str(s) for s in (prev_entry.get("selected") or []) if str(s) and (not valid_ids or str(s) in valid_ids)]
        if psel:
            base["mode"] = "option"
            base["selected"] = psel
    elif pmode in {"other", "elaborate", "hold"}:
        base["mode"] = pmode
    return base


def handle_present_decisions(store: DeckStore, args: dict[str, Any]) -> dict[str, Any]:
    deck_id = str(args.get("deck_id", "") or "default").strip() or "default"
    title = str(args.get("title", "") or "Decisions & Paths Forward").strip()
    raw_items = args.get("items") or []
    raw_held = args.get("held_items") or []
    resolved_ids = {str(x).strip() for x in (args.get("resolved_ids") or []) if str(x).strip()}

    if not isinstance(raw_items, list) or not isinstance(raw_held, list):
        return _tool_error("'items' and 'held_items' must be arrays")

    doc = store.load()
    doc["last_deck_id"] = deck_id
    deck = store.get_deck(doc, deck_id)
    persisted_held: dict[str, dict[str, Any]] = deck["held_items"]
    pending_elab: dict[str, Any] = deck["pending_elaboration"]

    for rid in resolved_ids:
        persisted_held.pop(rid, None)
        pending_elab.pop(rid, None)

    seen_ids: set[str] = set()
    norm_items: list[dict[str, Any]] = []
    try:
        for idx, raw_it in enumerate(raw_items, 1):
            it = _normalize_item(raw_it, idx, is_held=False, pending_elab=pending_elab)
            if it["id"] in seen_ids:
                return _tool_error(f"duplicate item id '{it['id']}' in panel")
            elab_saved = (pending_elab.get(it["id"]) or {}).get("item") if isinstance(pending_elab.get(it["id"]), dict) else None
            _merge_saved_item_fields(it, elab_saved or persisted_held.get(it["id"]))
            seen_ids.add(it["id"])
            norm_items.append(it)

        explicit_held_map: dict[str, dict[str, Any]] = {}
        for idx, raw_h in enumerate(raw_held, 1):
            hit = _normalize_item(raw_h, idx, is_held=True, pending_elab=pending_elab)
            if hit["id"] in seen_ids or hit["id"] in explicit_held_map:
                if hit["id"] in seen_ids:
                    continue  # Promoted into active/elaborated items for this turn
                return _tool_error(f"duplicate held item id '{hit['id']}'")
            explicit_held_map[hit["id"]] = hit
    except ValueError as exc:
        return _tool_error(str(exc))

    # Rescue any pending elaboration item omitted by the caller so Elaborate items are never dropped
    for eid, erec in list(pending_elab.items()):
        if eid in seen_ids or eid in explicit_held_map or eid in resolved_ids:
            continue
        saved_eitem = erec.get("item") if isinstance(erec, dict) else None
        if isinstance(saved_eitem, dict) and saved_eitem.get("id") and saved_eitem.get("title"):
            rescued = dict(saved_eitem)
            rescued["held"] = False
            rescued["elaborated"] = True
            rescued["elaborationRound"] = max(int(rescued.get("elaborationRound", 0) or 0), int(erec.get("round", 1) or 1))
            rescued["metaActions"] = ["elaborate", "hold", "other"]
            seen_ids.add(eid)
            norm_items.append(rescued)

    # Merge persisted held items non-destructively so options/context are never wiped by terse stubs
    merged_held_map: dict[str, dict[str, Any]] = {}
    for hid, saved_item in persisted_held.items():
        if hid in seen_ids or hid in resolved_ids:
            continue
        if isinstance(saved_item, dict):
            copied = dict(saved_item)
            copied["held"] = True
            copied["metaActions"] = ["elaborate", "hold", "other"]
            merged_held_map[hid] = copied

    for hid, hit in explicit_held_map.items():
        if hid not in seen_ids and hid not in resolved_ids:
            merged_held_map[hid] = _merge_saved_item_fields(hit, merged_held_map.get(hid))

    merged_held = list(merged_held_map.values())
    if not norm_items and not merged_held:
        return _tool_error("at least one item must be provided in 'items' or 'held_items'")

    # Carry forward unsent draft choices when replacing an unsubmitted panel on the same deck
    unsent_draft: dict[str, Any] = {}
    prev_panel = deck.get("last_panel")
    if isinstance(prev_panel, dict):
        prev_pid = str(prev_panel.get("panelId", "") or "")
        was_submitted = bool(prev_panel.get("submitted", False) or deck.get("submitted_panels", {}).get(prev_pid, False))
        if not was_submitted:
            cand = deck.get("drafts", {}).get(prev_pid) or prev_panel.get("draft") or {}
            if isinstance(cand, dict):
                unsent_draft = cand

    # Persist current held map and clear consumed elaboration markers now reflected on norm_items
    deck["held_items"] = {h["id"]: h for h in merged_held}
    for it in norm_items:
        pending_elab.pop(it["id"], None)

    fingerprint_src = json.dumps(
        {"deck": deck_id, "items": [i["id"] for i in norm_items], "held": [h["id"] for h in merged_held], "ts": dt.datetime.now(dt.timezone.utc).isoformat()},
        sort_keys=True,
    )
    panel_id = "panel-" + hashlib.sha256(fingerprint_src.encode("utf-8")).hexdigest()[:12]

    initial_draft: dict[str, dict[str, Any]] = {}
    for it in norm_items:
        initial_draft[it["id"]] = _seed_item_draft(it, "", unsent_draft.get(it["id"]))
    for hit in merged_held:
        initial_draft[hit["id"]] = _seed_item_draft(hit, "hold", unsent_draft.get(hit["id"]))

    deck["drafts"][panel_id] = initial_draft
    deck["submitted_panels"][panel_id] = False
    # Keep at most 16 recent panel drafts per deck
    if len(deck["drafts"]) > 16:
        oldest_keys = list(deck["drafts"].keys())[:-16]
        for ok in oldest_keys:
            deck["drafts"].pop(ok, None)
            deck["submitted_panels"].pop(ok, None)

    structured = {
        "panelId": panel_id,
        "deckId": deck_id,
        "title": title,
        "items": norm_items,
        "heldItems": merged_held,
        "draft": initial_draft,
        "submitted": False,
    }
    deck["last_panel"] = structured
    store.save(doc)

    summary_txt = (
        f"Rendered Carbon Jig Decision Panel '{title}' (deck='{deck_id}': "
        f"{len(norm_items)} active/elaborated item(s), {len(merged_held)} held item(s)). "
        f"End your turn now and wait for the user's panel submission."
    )
    return {
        "content": [{"type": "text", "text": summary_txt}],
        "structuredContent": structured,
    }


def handle_open_decisions_pane(store: DeckStore, args: dict[str, Any]) -> dict[str, Any]:
    doc = store.load()
    deck_id = str(args.get("deck_id", "") or doc.get("last_deck_id") or "default").strip()
    deck = store.get_deck(doc, deck_id)
    last_panel = deck.get("last_panel")
    if isinstance(last_panel, dict):
        pid = str(last_panel.get("panelId", ""))
        saved_draft = deck.get("drafts", {}).get(pid)
        out = dict(last_panel)
        if isinstance(saved_draft, dict):
            out["draft"] = saved_draft
        out["submitted"] = bool(deck.get("submitted_panels", {}).get(pid, out.get("submitted", False)))
        return {
            "content": [{"type": "text", "text": f"Opened Carbon Jig Decision Panel for deck '{deck_id}'."}],
            "structuredContent": out,
        }
    held_list = list(deck.get("held_items", {}).values())
    empty_state = {
        "panelId": "panel-empty",
        "deckId": deck_id,
        "title": "Decisions & Paths Forward",
        "items": [],
        "heldItems": held_list,
        "draft": {h["id"]: {"mode": "hold", "selected": [], "otherText": "", "elaborateNote": ""} for h in held_list if isinstance(h, dict) and "id" in h},
        "submitted": False,
    }
    return {
        "content": [{"type": "text", "text": f"Opened Carbon Jig Decision Panel (held={len(held_list)})."}],
        "structuredContent": empty_state,
    }


def handle_get_decision_panel_state(store: DeckStore, args: dict[str, Any]) -> dict[str, Any]:
    deck_id = str(args.get("deck_id", "") or "default").strip() or "default"
    panel_id = str(args.get("panel_id", "") or "").strip()
    if not panel_id:
        return _tool_error("'panel_id' is required")
    doc = store.load()
    deck = store.get_deck(doc, deck_id)
    saved_draft = deck.get("drafts", {}).get(panel_id)
    last_panel = deck.get("last_panel")
    matches_last = isinstance(last_panel, dict) and last_panel.get("panelId") == panel_id
    if not isinstance(saved_draft, dict) and matches_last and isinstance(last_panel.get("draft"), dict):
        saved_draft = last_panel["draft"]
    submitted = bool(
        deck.get("submitted_panels", {}).get(panel_id, False)
        or (matches_last and bool(last_panel.get("submitted", False)))
    )
    found = isinstance(saved_draft, dict) or matches_last
    return {
        "content": [{"type": "text", "text": "ok"}],
        "structuredContent": {
            "found": found,
            "deckId": deck_id,
            "panelId": panel_id,
            "draft": saved_draft if isinstance(saved_draft, dict) else None,
            "submitted": submitted,
        },
    }


def handle_save_decision_draft(store: DeckStore, args: dict[str, Any]) -> dict[str, Any]:
    deck_id = str(args.get("deck_id", "") or "default").strip() or "default"
    panel_id = str(args.get("panel_id", "") or "").strip()
    draft = args.get("draft")
    if not panel_id or not isinstance(draft, dict):
        return _tool_error("'panel_id' and object 'draft' are required")
    doc = store.load()
    deck = store.get_deck(doc, deck_id)
    deck["drafts"][panel_id] = draft
    if "submitted" in args:
        deck["submitted_panels"][panel_id] = bool(args["submitted"])
    if isinstance(deck.get("last_panel"), dict) and deck["last_panel"].get("panelId") == panel_id:
        deck["last_panel"]["draft"] = draft
        if "submitted" in args:
            deck["last_panel"]["submitted"] = bool(args["submitted"])
    store.save(doc)
    return {
        "content": [{"type": "text", "text": "saved"}],
        "structuredContent": {"ok": True, "panelId": panel_id},
    }


def handle_submit_decisions(store: DeckStore, args: dict[str, Any]) -> dict[str, Any]:
    deck_id = str(args.get("deck_id", "") or "default").strip() or "default"
    panel_id = str(args.get("panel_id", "") or "").strip()
    decisions = args.get("decisions")
    if not isinstance(decisions, dict):
        return _tool_error("'decisions' object is required")

    doc = store.load()
    deck = store.get_deck(doc, deck_id)
    last_panel = deck.get("last_panel") if isinstance(deck.get("last_panel"), dict) else {}

    # Reconstruct full item catalog from panel args or saved last_panel
    catalog: dict[str, dict[str, Any]] = {}
    for src_list in (
        args.get("items") or last_panel.get("items") or [],
        args.get("held_items") or last_panel.get("heldItems") or [],
        list(deck["held_items"].values()),
    ):
        if isinstance(src_list, list):
            for it in src_list:
                if isinstance(it, dict) and it.get("id") and it["id"] not in catalog:
                    catalog[str(it["id"])] = it

    if not decisions:
        return _tool_error("no item decisions supplied")

    expected_ids: list[str] = []
    panel_matches_last = bool(last_panel) and (not panel_id or panel_id == last_panel.get("panelId"))
    active_src = args.get("items") if isinstance(args.get("items"), list) else (last_panel.get("items") if panel_matches_last else [])
    held_src = args.get("held_items") if isinstance(args.get("held_items"), list) else (last_panel.get("heldItems") if panel_matches_last else [])
    for src_list in (active_src or [], held_src or []):
        if isinstance(src_list, list):
            for it in src_list:
                if isinstance(it, dict) and it.get("id"):
                    iid = str(it["id"])
                    if iid not in expected_ids:
                        expected_ids.append(iid)

    for req_id in expected_ids:
        if req_id not in decisions:
            req_title = catalog.get(req_id, {}).get("title", req_id)
            return _tool_error(f"missing decision for item '{req_title}' ({req_id})")

    answered_lines: list[str] = []
    elaborate_lines: list[str] = []
    held_lines: list[str] = []

    next_held: dict[str, dict[str, Any]] = dict(deck["held_items"])
    next_elab: dict[str, Any] = dict(deck["pending_elaboration"])

    for item_id, choice in decisions.items():
        if not isinstance(choice, dict):
            return _tool_error(f"item '{item_id}': decision must be an object")
        mode = str(choice.get("mode", "") or "").strip()
        if mode not in {"option", "elaborate", "hold", "other"}:
            item_title = catalog.get(item_id, {}).get("title", item_id)
            return _tool_error(f"select an option, Elaborate, Hold, or Other for '{item_title}'")

        item_obj = catalog.get(item_id, {"id": item_id, "title": item_id, "options": [], "metaActions": ["elaborate", "hold", "other"]})
        title = str(item_obj.get("title", item_id))
        opt_lookup = {
            str(o.get("id")): str(o.get("label", o.get("id")))
            for o in (item_obj.get("options") or [])
            if isinstance(o, dict)
        }

        if mode == "option":
            sel_ids = [str(s) for s in (choice.get("selected") or []) if str(s).strip()]
            if not sel_ids:
                return _tool_error(f"item '{title}': no option selected")
            if opt_lookup:
                unknown = [sid for sid in sel_ids if sid not in opt_lookup]
                if unknown:
                    return _tool_error(f"item '{title}': unknown option id(s): {', '.join(unknown)}")
            labels = [opt_lookup.get(sid, sid) for sid in sel_ids]
            answered_lines.append(f"- **[{item_id}] {title}:** {', '.join(labels)}")
            next_held.pop(item_id, None)
            next_elab.pop(item_id, None)

        elif mode == "other":
            other_txt = str(choice.get("otherText", "") or "").strip()
            if not other_txt:
                return _tool_error(f"item '{title}': enter a response in the 'Other' text box before submitting")
            answered_lines.append(f"- **[{item_id}] {title}** *(Other)*: {other_txt}")
            next_held.pop(item_id, None)
            next_elab.pop(item_id, None)

        elif mode == "elaborate":
            elab_note = str(choice.get("elaborateNote", "") or "").strip()
            prev_round = int((next_elab.get(item_id) or {}).get("round", int(item_obj.get("elaborationRound", 0) or 0)))
            next_elab[item_id] = {
                "round": prev_round + 1,
                "note": elab_note,
                "item": item_obj,
            }
            next_held.pop(item_id, None)
            note_sfx = f" — focus: {elab_note}" if elab_note else ""
            elaborate_lines.append(f"- **[{item_id}] {title}**{note_sfx}")

        elif mode == "hold":
            held_copy = dict(item_obj)
            held_copy["held"] = True
            held_copy["metaActions"] = ["elaborate", "hold", "other"]
            next_held[item_id] = held_copy
            next_elab.pop(item_id, None)
            held_lines.append(f"- **[{item_id}] {title}**")

    deck["held_items"] = next_held
    deck["pending_elaboration"] = next_elab

    if panel_id:
        deck["drafts"][panel_id] = decisions
        deck["submitted_panels"][panel_id] = True
        if isinstance(deck.get("last_panel"), dict) and deck["last_panel"].get("panelId") == panel_id:
            deck["last_panel"]["draft"] = decisions
            deck["last_panel"]["submitted"] = True

    store.save(doc)

    sections: list[str] = [f"Decisions submitted (`deck: {deck_id}`):"]
    if answered_lines:
        sections.append(
            "\n### Answered (act on these right away; omit from the next panel)\n" + "\n".join(answered_lines)
        )
    if elaborate_lines:
        sections.append(
            "\n### Elaborate Next Turn (re-present in `present_decisions` with deeper `context` & background, keeping all options + Elaborate / Hold / Other)\n"
            + "\n".join(elaborate_lines)
        )
    if held_lines:
        sections.append(
            "\n### Held Items (keep in `held_items` on the next `present_decisions` panel with all options + Elaborate / Hold / Other)\n"
            + "\n".join(held_lines)
        )

    message_text = "\n".join(sections).strip()
    result_payload = {
        "ok": True,
        "deckId": deck_id,
        "panelId": panel_id,
        "counts": {
            "answered": len(answered_lines),
            "elaborate": len(elaborate_lines),
            "held": len(held_lines),
        },
        "messageText": message_text,
    }
    return {
        "content": [{"type": "text", "text": message_text}],
        "structuredContent": result_payload,
    }


ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["id", "title"],
    "properties": {
        "id": {"type": "string", "description": "Stable kebab-case identifier carried across turns when elaborated or held."},
        "title": {"type": "string", "description": "Concise question or proposed path forward."},
        "summary": {"type": "string", "description": "Short 1-2 sentence overview of the choice."},
        "context": {"type": "string", "description": "Expanded background, trade-offs, and file/spec context (required when re-presenting an Elaborate item)."},
        "elaborated": {"type": "boolean", "description": "True when re-presenting an item the user asked to elaborate."},
        "multi_select": {"type": "boolean", "description": "Allow selecting multiple concrete options for this item."},
        "options": {
            "type": "array",
            "description": "Concrete answer buttons for this item (Elaborate, Hold, and Other are added automatically to every item).",
            "items": {
                "type": "object",
                "required": ["label"],
                "properties": {
                    "id": {"type": "string"},
                    "label": {"type": "string"},
                    "description": {"type": "string"},
                    "recommended": {"type": "boolean"},
                },
            },
        },
    },
}


def build_tools_manifest() -> list[dict[str, Any]]:
    return [
        {
            "name": "present_decisions",
            "title": "Decisions & Paths Forward",
            "description": (
                "Render all open questions and proposed paths forward in one visual button panel. "
                "Every item automatically includes Elaborate, Hold, and Other (with per-item text input) alongside its concrete option buttons. "
                "Omit items that were already answered (via an option or Other), expand items marked Elaborate with deeper context/background, "
                "and pass (or let deck_id persist) Held items so they remain visible and actionable."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "deck_id": {"type": "string", "description": "Workspace or topic key used to persist held items across turns (default: 'default')."},
                    "title": {"type": "string", "description": "Heading displayed at the top of the panel."},
                    "items": {"type": "array", "items": ITEM_SCHEMA, "description": "Active and newly elaborated items to present this turn."},
                    "held_items": {"type": "array", "items": ITEM_SCHEMA, "description": "Held items carried from prior turns (merged automatically with persisted held items for deck_id)."},
                    "resolved_ids": {"type": "array", "items": {"type": "string"}, "description": "Item IDs answered out-of-band in plain chat to clear from held state."},
                },
            },
            "_meta": {
                "ui": {
                    "resourceUri": APP_RESOURCE_URI,
                    "visibility": ["model", "app"],
                }
            },
        },
        {
            "name": "open_decisions_pane",
            "title": "Decisions",
            "description": "Open the active Carbon Jig decision & held-items board in the side pane.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "deck_id": {"type": "string"},
                },
            },
            "_meta": {
                "ui": {
                    "resourceUri": APP_RESOURCE_URI,
                    "visibility": ["model", "app"],
                },
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "aux_pane", "title": "Decisions"},
                        {"type": "global", "title": "Decisions"},
                    ]
                },
            },
        },
        {
            "name": "get_decision_panel_state",
            "title": "Get Decision Panel State",
            "description": "App-only helper that hydrates saved draft selections and submitted status across inline view reloads.",
            "inputSchema": {
                "type": "object",
                "required": ["panel_id"],
                "properties": {
                    "deck_id": {"type": "string"},
                    "panel_id": {"type": "string"},
                },
            },
            "_meta": {
                "ui": {
                    "visibility": ["app"],
                }
            },
        },
        {
            "name": "save_decision_draft",
            "title": "Save Decision Draft",
            "description": "App-only helper that persists in-progress button selections and Other text inputs.",
            "inputSchema": {
                "type": "object",
                "required": ["panel_id", "draft"],
                "properties": {
                    "deck_id": {"type": "string"},
                    "panel_id": {"type": "string"},
                    "draft": {"type": "object"},
                    "submitted": {"type": "boolean"},
                },
            },
            "_meta": {
                "ui": {
                    "visibility": ["app"],
                }
            },
        },
        {
            "name": "submit_decisions",
            "title": "Submit Decisions",
            "description": "App-only helper that validates choices, updates held/elaboration state, and returns the user turn message.",
            "inputSchema": {
                "type": "object",
                "required": ["decisions"],
                "properties": {
                    "deck_id": {"type": "string"},
                    "panel_id": {"type": "string"},
                    "items": {"type": "array"},
                    "held_items": {"type": "array"},
                    "decisions": {"type": "object"},
                },
            },
            "_meta": {
                "ui": {
                    "visibility": ["app"],
                }
            },
        },
    ]


class McpUiServer:
    def __init__(self, store: DeckStore, html_path: Path) -> None:
        self.store = store
        self.html_path = html_path

    def _read_panel_html(self) -> str:
        override = os.environ.get("CJIG_PANEL_HTML", "").strip()
        target = Path(override).expanduser() if override else self.html_path
        return target.read_text(encoding="utf-8")

    def handle_request(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method", "")
        msg_id = msg.get("id")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # Notifications carry no id and expect no response
        if msg_id is None:
            return None

        try:
            if method == "initialize":
                client_ver = str(params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION)
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": client_ver,
                        "capabilities": {
                            "tools": {"listChanged": False},
                            "resources": {"subscribe": False, "listChanged": False},
                        },
                        "serverInfo": {
                            "name": SERVER_NAME,
                            "version": SERVER_VERSION,
                        },
                    },
                }

            if method == "ping":
                return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

            if method == "prompts/list":
                return {"jsonrpc": "2.0", "id": msg_id, "result": {"prompts": []}}

            if method == "resources/list":
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "resources": [
                            {
                                "uri": APP_RESOURCE_URI,
                                "name": "Carbon Jig Decision Panel",
                                "description": "Interactive panel for answering, elaborating, holding, or writing custom responses to proposed paths forward.",
                                "mimeType": APP_MIME_TYPE,
                                "_meta": {"ui": {"prefersBorder": True}},
                            }
                        ]
                    },
                }

            if method == "resources/read":
                uri = str(params.get("uri", "") or "")
                if uri != APP_RESOURCE_URI:
                    return {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": -32602, "message": f"Unknown resource URI: {uri}"},
                    }
                html_text = self._read_panel_html()
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "contents": [
                            {
                                "uri": APP_RESOURCE_URI,
                                "mimeType": APP_MIME_TYPE,
                                "text": html_text,
                                "_meta": {"ui": {"prefersBorder": True}},
                            }
                        ]
                    },
                }

            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": build_tools_manifest()}}

            if method == "tools/call":
                tname = str(params.get("name", "") or "")
                targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                if tname == "present_decisions":
                    res = handle_present_decisions(self.store, targs)
                elif tname == "open_decisions_pane":
                    res = handle_open_decisions_pane(self.store, targs)
                elif tname == "get_decision_panel_state":
                    res = handle_get_decision_panel_state(self.store, targs)
                elif tname == "save_decision_draft":
                    res = handle_save_decision_draft(self.store, targs)
                elif tname == "submit_decisions":
                    res = handle_submit_decisions(self.store, targs)
                else:
                    return {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": -32601, "message": f"Unknown tool: {tname}"},
                    }
                return {"jsonrpc": "2.0", "id": msg_id, "result": res}

            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32603, "message": str(exc)},
            }


def _read_stdio_message(stdin_buf: Any) -> tuple[dict[str, Any] | None, str]:
    """Read one JSON-RPC message supporting both newline-delimited JSON and Content-Length framing."""
    while True:
        line = stdin_buf.readline()
        if not line:
            return None, "eof"
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            if length < 0 or length > MAX_STDIO_FRAME_BYTES:
                raise ValueError(f"Content-Length {length} out of bounds (max {MAX_STDIO_FRAME_BYTES})")
            while True:
                hdr = stdin_buf.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stdin_buf.read(length)
            if not body or len(body) < length:
                return None, "eof"
            return json.loads(body.decode("utf-8")), "framing"
        return json.loads(stripped.decode("utf-8")), "jsonl"


def _write_stdio_message(stdout_buf: Any, payload: dict[str, Any], mode: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if mode == "framing":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stdout_buf.write(header + encoded)
    else:
        stdout_buf.write(encoded + b"\n")
    stdout_buf.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Carbon Jig MCP App Decision Server")
    parser.add_argument(
        "--data_dir",
        "--data-dir",
        dest="data_dir",
        default=str(Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))) / "cjig" / "ui"),
    )
    parser.add_argument(
        "--html",
        default=str(Path(__file__).resolve().with_name("cjig_panel.html")),
    )
    args = parser.parse_args(argv)

    server = McpUiServer(DeckStore(Path(args.data_dir).expanduser()), Path(args.html).expanduser())
    stdin_buf = sys.stdin.buffer
    stdout_buf = sys.stdout.buffer

    while True:
        try:
            msg, mode = _read_stdio_message(stdin_buf)
        except (json.JSONDecodeError, ValueError, UnicodeDecodeError) as exc:
            sys.stderr.write(f"cjig-ui: invalid frame on stdin: {exc}\n")
            continue
        if msg is None:
            break
        if isinstance(msg, list):
            responses = [r for sub in msg if isinstance(sub, dict) and (r := server.handle_request(sub)) is not None]
            if responses:
                _write_stdio_message(stdout_buf, responses, mode)  # type: ignore[arg-type]
        elif isinstance(msg, dict):
            resp = server.handle_request(msg)
            if resp is not None:
                _write_stdio_message(stdout_buf, resp, mode)
    return 0


if __name__ == "__main__":
    sys.exit(main())
