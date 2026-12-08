# Deferred: runtime-under-dot-cjig

- **From commit:** 819295c9cc318351d73cd820749eeb47660db2a3 (`hunk=5b247f25328da212`)
- **Rule:** One should-fix round (`O <= S`, Round 2 had `S = 0, O = 1`)

## Items

- **O1 (`plugin/hooks/{session_start,pre_tool_guard,post_edit_format,stop_check}.py` — `PYTHONSAFEPATH=1` import resilience):** Prepend `str(Path(__file__).resolve().parent)` to `sys.path` if missing before `from _common import ...` so hooks remain fail-open under `PYTHONSAFEPATH=1`.
