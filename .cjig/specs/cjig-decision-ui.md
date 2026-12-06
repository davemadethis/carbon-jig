# cjig-decision-ui: visual button-based decision & path-forward MCP App panel for `carbon-jig`

Scope: No phase
Source: The owner, 2026-12-06: "When the model finishes a turn and proposes paths forward or asks questions, I want that to happen through a visual button-based UI via cjig when cjig is installed. It should show all options in one panel, and each item should have an \"elaborate\", \"hold\", and \"other\" option such that the next turn shows each \"elaborate\" item with more context and background and shows a list of \"held\" items. The \"other\" option should allow the user to input a response into their own text box for that item. Each turn should show all three options even on previously elaborated or held items. An item that selects an answer or \"other\" is answered and can be left out of the next turn and instead can be acted on right away."

## Intent

Ship a zero-dependency native Antigravity **MCP App** (`plugin/mcp_config.json` + `plugin/mcp/cjig_ui_server.py` + `plugin/mcp/cjig_panel.html`) paired with an always-on plugin rule (`plugin/rules/AGENTS.md`) so that whenever `carbon-jig` is installed and enabled, end-of-turn questions and proposed paths forward render in one unified interactive button panel supporting concrete option buttons plus **`Elaborate`**, **`Hold`**, and per-item **`Other`** free-text inputs across turns.

## Design

1. **Always-On Plugin Rule (`plugin/rules/AGENTS.md`):**
   - Active automatically whenever `carbon-jig` is enabled in Antigravity (and disabled automatically if the plugin is turned off).
   - Directs the agent to call `present_decisions` at the end of any turn that proposes paths forward or asks questions (replacing prose option walls and plain `ask_question`).
   - Enforces the turn-to-turn contract:
     - **Answered (`option` or `Other`):** act immediately on the next turn and omit from subsequent panels.
     - **`Elaborate`:** re-present on the next turn (`elaborated: true`) with expanded `context` & background while keeping all concrete options plus `Elaborate`, `Hold`, and `Other`.
     - **`Hold`:** display in the panel's **Held Items** list on subsequent turns, keeping all concrete options plus `Elaborate`, `Hold`, and `Other`.

2. **Stdlib-Python MCP App Server (`plugin/mcp/cjig_ui_server.py` + `plugin/mcp_config.json`):**
   - Zero third-party dependencies (stdlib Python `>=3.10` over stdio JSON-RPC 2.0).
   - Serves `ui://cjig/decision-panel.html` (`text/html;profile=mcp-app`) and tools:
     - `present_decisions` (`INLINE` UI resource `ui://cjig/decision-panel.html`, visible to `["model", "app"]`): validates `items` and `held_items`, merges persisted `held_items` from `${PLUGIN_DATA}/decks.json` keyed by `deck_id` so held items are never lost across turns, and restores any unsent draft state.
     - `open_decisions_pane` (`aux_pane` + `global` entrypoints, visible to `["model", "app"]`): opens the current deck in the side pane on demand.
     - `save_decision_draft` (`visibility: ["app"]`): eagerly persists per-item button selections and `Other` text drafts to `${PLUGIN_DATA}/decks.json`.
     - `submit_decisions` (`visibility: ["app"]`): validates submissions (refusing empty `Other` text), updates persistent `held_items` / `pending_elaboration` state (removing answered/other items), and formats the structured user message posted back into the conversation.

3. **Self-Contained SEP-1865 Panel UI (`plugin/mcp/cjig_panel.html`):**
   - Implements the MCP Apps JSON-RPC `postMessage` bridge (`ui/initialize`, `ui/notifications/initialized`, `ui/notifications/tool-input`, `ui/notifications/tool-result`, `ui/notifications/host-context-changed`, `ui/notifications/size-changed` via `ResizeObserver`, `ping`, `tools/call`, `ui/message`, and `ui/update-model-context` fallback) with host theme CSS variables (`--color-*`).
   - Renders all active/elaborated items and the **Held Items** list in **one unified panel**.
   - Every item — new, previously elaborated, or previously held — renders all concrete option buttons alongside **`Elaborate`**, **`Hold`**, and **`Other`** (with its own dedicated `<textarea>` per item when **`Other`** is selected; previously held items default to `Hold` until changed so un-touched held items stay held effortlessly).
   - Clicking **Submit** calls `submit_decisions` and `ui/message` (`role: "user"`) to resume the conversation immediately.

## Done when

- [ ] `plugin/mcp_config.json` and `plugin/mcp/cjig_ui_server.py` implement a zero-dependency stdlib-Python MCP server serving `ui://cjig/decision-panel.html` (`text/html;profile=mcp-app`), `present_decisions`, `open_decisions_pane`, `save_decision_draft`, and `submit_decisions`, persisting held and draft state under `--data_dir`.
- [ ] `plugin/mcp/cjig_panel.html` renders all active, elaborated (with expanded context/background), and held items in a single panel; shows concrete option buttons plus `Elaborate`, `Hold`, and per-item `Other` text boxes on **every** item (including previously elaborated and previously held items); eagerly saves drafts; and posts the structured user message via `ui/message` on submit.
- [ ] `plugin/rules/AGENTS.md` instructs the model to use `present_decisions` whenever finishing a turn with proposed paths forward or questions, acting immediately on answered/`Other` items (omitting them next turn), expanding `Elaborate` items with deeper context/background, and carrying `Hold` items in the held list.
- [ ] `install.sh`, `.cjig/scripts/check.sh`, `docs/plugin.md`, `plugin/README.md`, and `README.md` are updated (`D1`/`D2` compliant, `plugin/` 100% generic).
- [ ] `tests/smoke.py` verifies both passing and refused cases over real stdio JSON-RPC against `cjig_ui_server.py`: `initialize`, `tools/list`, `resources/read`, multi-turn `answer` + `other` + `elaborate` + `hold` lifecycle (proving answered/`other` items drop out, `elaborate` items carry expanded context, `hold` items persist automatically into `heldItems`, and all three meta-options remain available on elaborated and held items), plus refused invalid/empty-`Other` inputs.
- [ ] `python3 .cjig/cjig.py check --full` exits `0`.

## Out of scope

- Requiring Node/npm or third-party Python packages on user machines.
- Modifying `.cjig/cjig.py` repo-local git hook engine (the visual session UI belongs in `plugin/`).

## Touches

- `.cjig/systems.json`
- `plugin/mcp_config.json`, `plugin/mcp/cjig_ui_server.py`, `plugin/mcp/cjig_panel.html`
- `plugin/rules/AGENTS.md`
- `plugin/README.md`, `docs/plugin.md`, `README.md`, `install.sh`, `.cjig/scripts/check.sh`
- `tests/smoke.py`

## Alternatives considered

- **Use built-in `ask_question` tool** — rejected: lacks persistent `Hold` lists across turns, lacks structured `Elaborate` rounds with inline context callouts, and cannot render active + held items together in a custom single-panel layout (`[seen]`).
- **Use plain `<agent-embed>` Generative UI HTML artifacts** — rejected: sandboxed client-side `<agent-embed>` iframes cannot call `ui/message` (`sendMessage`) or server tools to submit responses directly back into the conversation (`[seen]` in `generative_ui/SKILL.md` vs. `mcp-app-development/SKILL.md`).
- **Require `fastmcp` / `pip` or `npm` at runtime** — rejected: breaks `carbon-jig`'s zero-dependency stdlib-Python install guarantee (`./install.sh` works out of the box on any machine with `python3`). `[seen]`
