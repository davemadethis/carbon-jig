# Handoff: cjig-decision-ui

- **Spec:** .cjig/specs/cjig-decision-ui.md
- **Scope:** No phase
- **Source:** The owner, 2026-12-06: "When the model finishes a turn and proposes paths forward or asks questions, I want that to happen through a visual button-based UI via cjig when cjig is installed. It should show all options in one panel, and each item should have an \"elaborate\", \"hold\", and \"other\" option such that the next turn shows each \"elaborate\" item with more context and background and shows a list of \"held\" items. The \"other\" option should allow the user to input a response into their own text box for that item. Each turn should show all three options even on previously elaborated or held items. An item that selects an answer or \"other\" is answered and can be left out of the next turn and instead can be acted on right away."
- **Commit:** 8244bd76baf5c42321652f4d5d2289730d3213d9
- **Code-Hunk-Hash:** 30803e1d94cd0f0b
- **Partial:** no
- **Deferred:** none

## Summary
Shipped `carbon-jig`'s zero-dependency SEP-1865 MCP App decision panel (`plugin/mcp_config.json`, `plugin/mcp/cjig_ui_server.py`, `plugin/mcp/cjig_panel.html`) and always-on plugin rule (`plugin/rules/AGENTS.md`) so end-of-turn questions and proposed paths forward render in one unified panel where every item (new, elaborated with expanded context/background, or held) provides concrete option buttons plus `Elaborate`, `Hold`, and a per-item `Other` text input, with persistent held-item state and reload draft hydration (`get_decision_panel_state` / `save_decision_draft` / `submit_decisions`).

## Evidence
- `bash .cjig/scripts/check.sh --full` exited `0` (`Ran 10 tests in 32.320s — OK`, including `test_mcp_decision_ui_server_and_state_machine` over real stdio JSON-RPC covering `Content-Length` + JSONL framing, multi-turn `option` / `other` / `elaborate` / `hold` lifecycle, reload draft/submitted hydration, unsent draft carry-over, non-destructive `held_items` merge, omitted `pending_elaboration` rescue, and refused invalid/empty-`Other`/duplicate/oversized inputs).
- `grep -RniE 'northstar|north-star' plugin/` exited `1` (`0` matches).
- Fresh-context adversarial review (`cjig-reviewer` + `review-change` on `8244bd7`): `blocking=0, should_fix=0, optional=0, evidence=0` (`hunk=30803e1d94cd0f0b`).

## Fold-in
- [x] docs/plugin.md: updated with `Decision Panel MCP App and Rule` section and persisted held-items invariant (`D1`/`D2` clean)
