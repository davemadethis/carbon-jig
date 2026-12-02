#!/usr/bin/env python3
"""End-to-end smoke test suite for carbon-jig (engine, rules, lint, workflow, KSF, and Antigravity hooks).

Creates isolated temporary git repositories so zero user config is touched.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "plugin" / "templates"
CJIG_BIN = TEMPLATE_DIR / "cjig" / "cjig.py"
HOOKS_DIR = REPO_ROOT / "plugin" / "hooks"
ELF_KSF_BIN = TEMPLATE_DIR / "cjig" / "scripts" / "elf_ksf_check.py"


def run_cmd(cwd: Path, *args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["CARBON_JIG_TEMPLATE_DIR"] = str(TEMPLATE_DIR)
    env["GIT_AUTHOR_NAME"] = "Test Owner"
    env["GIT_AUTHOR_EMAIL"] = "test@example.com"
    env["GIT_COMMITTER_NAME"] = "Test Owner"
    env["GIT_COMMITTER_EMAIL"] = "test@example.com"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        list(args),
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class CarbonJigSmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cjig-smoke-")
        self.tmp_root = Path(self._tmp.name)
        self.xdg_state = self.tmp_root / "state"
        self.xdg_cfg = self.tmp_root / "cfg"
        self.env = {
            "XDG_STATE_HOME": str(self.xdg_state),
            "XDG_CONFIG_HOME": str(self.xdg_cfg),
        }

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _init_sample_repo(self, name: str = "app") -> Path:
        repo = self.tmp_root / name
        repo.mkdir(parents=True)
        self.assertEqual(run_cmd(repo, "git", "init", "-b", "main").returncode, 0)
        r = run_cmd(repo, sys.executable, str(CJIG_BIN), "init", "--archetype", "software", env_extra=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)

        # Create a pure core system ("calc") and shell system ("cli")
        (repo / "src" / "calc").mkdir(parents=True)
        (repo / "src" / "calc" / "math_logic.py").write_text(
            "SCHEMA_VERSION = 42\n\ndef add(a: int, b: int) -> int:\n    return a + b\n",
            encoding="utf-8",
        )
        (repo / "tests").mkdir(parents=True)
        (repo / "tests" / "test_calc.py").write_text(
            "import unittest\nfrom src.calc.math_logic import SCHEMA_VERSION, add\n\n"
            "class CalcTest(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
            "        self.assertEqual(SCHEMA_VERSION, SCHEMA_VERSION)\n",
            encoding="utf-8",
        )
        (repo / "docs").mkdir(parents=True)
        (repo / "docs" / "calc.md").write_text(
            "# Calc\n\nPure arithmetic logic.\n\n## Adder\n\nSums integers.\n\n## Invariants\n\n- Addition commutes — arithmetic law; held by `test_add`.\n",
            encoding="utf-8",
        )
        (repo / ".cjig" / "systems.json").write_text(json.dumps({
            "systems": {
                "calc": {
                    "page": "docs/calc.md",
                    "code": ["src/calc/**"],
                    "tests": ["tests/test_calc.py"],
                    "pure": True,
                }
            },
            "boards": [],
            "deep_subsystems": {},
            "not_docs": [],
        }, indent=2) + "\n", encoding="utf-8")
        cfg = json.loads((repo / ".cjig" / "config.json").read_text(encoding="utf-8"))
        cfg["reserve"] = {
            "mig": {"pattern": r"^-- mig (\d+)", "files": ["migrations/*.sql"], "unique": True}
        }
        (repo / ".cjig" / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        (repo / ".cjig" / "scripts" / "check.sh").write_text(
            "#!/usr/bin/env bash\nset -e\npython3 .cjig/cjig.py lint\nPYTHONPATH=. python3 -m unittest discover -s tests\n",
            encoding="utf-8",
        )

        self.assertEqual(run_cmd(repo, "git", "add", "-A").returncode, 0)
        c = run_cmd(repo, "git", "commit", "-m", "initial commit")
        self.assertEqual(c.returncode, 0, c.stderr)
        return repo

    def test_c1_pure_boundary_and_t1_t3_lint(self) -> None:
        repo = self._init_sample_repo("lint-repo")
        self.assertEqual(run_cmd(repo, sys.executable, str(CJIG_BIN), "lint", env_extra=self.env).returncode, 0)

        # 1. Violate C1 ("pure": true) by importing socket
        (repo / "src" / "calc" / "math_logic.py").write_text(
            "import socket\nSCHEMA_VERSION = 42\ndef add(a: int, b: int) -> int:\n    return a + b\n",
            encoding="utf-8",
        )
        res_c1 = run_cmd(repo, sys.executable, str(CJIG_BIN), "lint", env_extra=self.env)
        self.assertEqual(res_c1.returncode, 2)
        self.assertIn("C1 (pure:calc): imports 'socket'", res_c1.stderr)

        # Restore pure code, then test T1 (vacuous assertion-free test) and T3 (duplicated magic stamp 42)
        (repo / "src" / "calc" / "math_logic.py").write_text(
            "SCHEMA_VERSION = 42\ndef add(a: int, b: int) -> int:\n    return a + b\n",
            encoding="utf-8",
        )
        (repo / "tests" / "test_calc.py").write_text(
            "def test_nothing():\n    x = 1 + 1\n\ndef test_magic():\n    assert 42 == 42\n",
            encoding="utf-8",
        )
        res_t = run_cmd(repo, sys.executable, str(CJIG_BIN), "lint", env_extra=self.env)
        self.assertEqual(res_t.returncode, 2)
        self.assertIn("T1: 'test_nothing' executes no assertion", res_t.stderr)
        self.assertIn("T3: hard-codes '42' matching SCHEMA_VERSION", res_t.stderr)

    def test_r7_workaround_and_r0_inline_disable(self) -> None:
        repo = self._init_sample_repo("r7-repo")

        # Inline `# noqa: F401` at R0 needs NO workaround file
        (repo / "src" / "calc" / "math_logic.py").write_text(
            "SCHEMA_VERSION = 42  # noqa: E501\ndef add(a: int, b: int) -> int:\n    return a + b\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-A")
        c_noqa = run_cmd(repo, "git", "commit", "-m", "inline noqa allowed at R0")
        self.assertEqual(c_noqa.returncode, 0, c_noqa.stderr)

        # WORKAROUND: comment WITHOUT ledger file is refused by R7
        (repo / "src" / "calc" / "math_logic.py").write_text(
            "# WORKAROUND: upstream parser off-by-one\nSCHEMA_VERSION = 42\ndef add(a: int, b: int) -> int:\n    return a + b\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-A")
        c_bad = run_cmd(repo, "git", "commit", "-m", "unlogged workaround")
        self.assertNotEqual(c_bad.returncode, 0)
        self.assertIn("R7:", c_bad.stderr)

        # Adding matching .cjig/workarounds/?-parser.md succeeds
        (repo / ".cjig" / "workarounds" / "?-parser.md").write_text(
            "# ?. Upstream parser off-by-one\n\n- **Date:** 2026-12-01\n- **Status:** in force\n"
            "- **Where:** src/calc/math_logic.py\n\n## Context\nx\n## Patch\ny\n## Consequences\nz\n## Alternative rejected\nw `[seen]`\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-A")
        c_good = run_cmd(repo, "git", "commit", "-m", "logged workaround")
        self.assertEqual(c_good.returncode, 0, c_good.stderr)

    def test_workflow_evidence_and_paperwork_hash_stability(self) -> None:
        repo = self._init_sample_repo("flow-repo")
        (repo / "src" / "other.py").write_text("def untouched() -> int:\n    return 1\n", encoding="utf-8")
        sys_doc = json.loads((repo / ".cjig" / "systems.json").read_text(encoding="utf-8"))
        sys_doc["systems"]["calc"]["code"].append("src/other.py")
        (repo / ".cjig" / "systems.json").write_text(json.dumps(sys_doc, indent=2) + "\n", encoding="utf-8")
        (repo / ".cjig" / "specs" / "sub-op.md").write_text(
            "# sub-op: add subtract\n\n## Intent\nAdd sub.\n\n## Done when\n- [ ] sub works\n\n## Touches\n- `src/calc/math_logic.py`\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-A")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "add spec").returncode, 0)

        # Open job owning ONLY src/calc/math_logic.py and tests/test_calc.py + reserving mig=1
        op = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "open", "sub-op",
            "--spec", ".cjig/specs/sub-op.md",
            "--owns", "src/calc/math_logic.py", "tests/test_calc.py",
            "--reserve", "mig",
            env_extra=self.env,
        )
        self.assertEqual(op.returncode, 0, op.stderr)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "open sub-op").returncode, 0)

        common = Path(run_cmd(repo, "git", "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
        wt = common / "cjig" / "worktrees" / "sub-op"
        self.assertTrue(wt.is_dir())

        # R3 refusal: editing src/other.py (not in owns/shares) is blocked by trunk hook!
        (wt / "src" / "other.py").write_text("def untouched() -> int:\n    return 2\n", encoding="utf-8")
        run_cmd(wt, "git", "add", "src/other.py")
        r3_fail = run_cmd(wt, "git", "commit", "-m", "stray edit")
        self.assertNotEqual(r3_fail.returncode, 0)
        self.assertIn("R3:", r3_fail.stderr)
        run_cmd(wt, "git", "reset", "HEAD", "src/other.py")
        run_cmd(wt, "git", "checkout", "--", "src/other.py")

        # R6 refusal: taking mig=2 when job holds mig=1 is blocked!
        (wt / "migrations").mkdir(exist_ok=True)
        (wt / "migrations" / "002.sql").write_text("-- mig 2\nCREATE TABLE t(x INT);\n", encoding="utf-8")
        run_cmd(wt, "git", "add", "migrations/002.sql")
        r6_fail = run_cmd(wt, "git", "commit", "-m", "wrong mig")
        self.assertNotEqual(r6_fail.returncode, 0)
        self.assertIn("R6:", r6_fail.stderr)
        run_cmd(wt, "git", "reset", "HEAD", "migrations/002.sql")
        (wt / "migrations" / "002.sql").unlink()

        # Valid edit in owned files + mig=1
        (wt / "migrations" / "001.sql").write_text("-- mig 1\nCREATE TABLE t(x INT);\n", encoding="utf-8")
        (wt / "src" / "calc" / "math_logic.py").write_text(
            "SCHEMA_VERSION = 42\ndef add(a: int, b: int) -> int:\n    return a + b\ndef sub(a: int, b: int) -> int:\n    return a - b\n",
            encoding="utf-8",
        )
        (wt / "tests" / "test_calc.py").write_text(
            "import unittest\nfrom src.calc.math_logic import add, sub\n"
            "class CalcTest(unittest.TestCase):\n"
            "    def test_ops(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
            "        self.assertEqual(sub(5, 3), 2)\n",
            encoding="utf-8",
        )
        run_cmd(wt, "git", "add", "-A")
        self.assertEqual(run_cmd(wt, "git", "commit", "-m", "implement sub").returncode, 0)

        # Proportional check passes and caches system input hash
        chk1 = run_cmd(wt, sys.executable, str(CJIG_BIN), "check", env_extra=self.env)
        self.assertEqual(chk1.returncode, 0, chk1.stderr)
        chk2 = run_cmd(wt, sys.executable, str(CJIG_BIN), "check", env_extra=self.env)
        self.assertEqual(chk2.returncode, 0)
        self.assertIn("reused cached pass", chk2.stdout)

        # Review with --evidence 1 blocks handoff WITHOUT adding a strike!
        rev = run_cmd(
            wt, sys.executable, str(CJIG_BIN), "reviewed",
            "--blocking", "0", "--evidence", "1", "--ran", "gemini-pro",
            env_extra=self.env,
        )
        self.assertEqual(rev.returncode, 0, rev.stderr)
        self.assertIn("code strikes: 0/3", rev.stdout)

        ho_blocked = run_cmd(wt, sys.executable, str(CJIG_BIN), "handoff", env_extra=self.env)
        self.assertNotEqual(ho_blocked.returncode, 0)
        self.assertIn("open evidence gap", ho_blocked.stderr)

        # Owner ruling clears evidence with ZERO re-review!
        ruled = run_cmd(wt, sys.executable, str(CJIG_BIN), "ruled", "sub-op", "owner verified output", env_extra=self.env)
        self.assertEqual(ruled.returncode, 0, ruled.stderr)

        # Editing docs/calc.md AFTER review preserves Code-Hunk-Hash!
        (wt / "docs" / "calc.md").write_text(
            "# Calc\n\nPure arithmetic logic.\n\n## Adder and Subtractor\n\nSums and subtracts integers.\n\n## Invariants\n\n- Addition commutes — arithmetic law; held by `test_ops`.\n",
            encoding="utf-8",
        )
        # Handoff refuses uncommitted doc edit first (handoff commit purity!)
        ho_dirty = run_cmd(wt, sys.executable, str(CJIG_BIN), "handoff", env_extra=self.env)
        self.assertNotEqual(ho_dirty.returncode, 0)
        self.assertIn("commit work before handoff", ho_dirty.stderr)

        # Hubnode grants shared access to docs/calc.md via `cjig share`
        sh = run_cmd(repo, sys.executable, str(CJIG_BIN), "share", "sub-op", "docs/calc.md", env_extra=self.env)
        self.assertEqual(sh.returncode, 0, sh.stderr)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "share docs/calc.md").returncode, 0)

        run_cmd(wt, "git", "add", "docs/calc.md")
        c_doc = run_cmd(wt, "git", "commit", "-m", "update calc page")
        self.assertEqual(c_doc.returncode, 0, c_doc.stderr)

        # Now handoff succeeds WITHOUT needing a second review because Code-Hunk-Hash is unchanged!
        ho_ok = run_cmd(wt, sys.executable, str(CJIG_BIN), "handoff", env_extra=self.env)
        self.assertEqual(ho_ok.returncode, 0, ho_ok.stderr)
        run_cmd(wt, "git", "add", ".cjig/handoffs")
        self.assertEqual(run_cmd(wt, "git", "commit", "-m", "handoff sub-op").returncode, 0)

        # Gate and merge on trunk succeed cleanly!
        gt = run_cmd(repo, sys.executable, str(CJIG_BIN), "gate", "sub-op", env_extra=self.env)
        self.assertEqual(gt.returncode, 0, gt.stderr)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "mark sub-op gated").returncode, 0)

        mg = run_cmd(repo, sys.executable, str(CJIG_BIN), "merge", "sub-op", env_extra=self.env)
        self.assertEqual(mg.returncode, 0, mg.stderr)
        self.assertFalse((repo / ".cjig" / "specs" / "sub-op.md").exists())
        self.assertEqual(json.loads((repo / ".cjig" / "jobs.json").read_text(encoding="utf-8")), {})

    def test_elf_ksf_brace_accuracy(self) -> None:
        c_file = self.tmp_root / "nested.c"
        c_file.write_text(
            "static int prv_state = 0;\n"
            "int compute(int x) {\n"
            "    int local_a = x + 1;\n"
            "    if (local_a > 10) {\n"
            "        int inner = 2;\n"
            "        local_a += inner;\n"
            "    }\n"
            "    int local_b = local_a * 2;\n"
            "    return local_b + prv_state;\n"
            "}\n",
            encoding="utf-8",
        )
        res = run_cmd(self.tmp_root, sys.executable, str(ELF_KSF_BIN), str(c_file), "--max-ksf", "10")
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_antigravity_hooks_opt_in_and_loop_guard(self) -> None:
        repo = self._init_sample_repo("hooks-repo")

        # 1. PreToolUse denies `git commit --no-verify` in enabled repo
        pre_in = json.dumps({
            "cwd": str(repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit --no-verify -m wip"}},
        })
        pre_p = subprocess.run([sys.executable, str(HOOKS_DIR / "pre_tool_guard.py")], input=pre_in, capture_output=True, text=True)
        self.assertEqual(json.loads(pre_p.stdout)["decision"], "deny")

        # 2. Stop hook allows when quick check passes, continues when broken, and ALWAYS allows if continuationActive=true
        stop_ok = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "continuationActive": False}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(stop_ok.stdout)["decision"], "allow")

        # Break C1 in working tree -> Stop hook asks agent to continue and fix!
        (repo / "src" / "calc" / "math_logic.py").write_text("import socket\n", encoding="utf-8")
        stop_fail = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "continuationActive": False}),
            capture_output=True, text=True,
        )
        out_fail = json.loads(stop_fail.stdout)
        self.assertEqual(out_fail["decision"], "continue")
        self.assertIn("C1", out_fail["reason"])

        # With continuationActive=True, Stop hook immediately returns allow (zero infinite loop!)
        stop_loop = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "continuationActive": True}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(stop_loop.stdout)["decision"], "allow")

        # Removing .git/cjig/enabled disables script execution completely (untrusted clone protection!)
        common = Path(run_cmd(repo, "git", "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
        (common / "cjig" / "enabled").unlink()
        stop_untrusted = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "continuationActive": False}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(stop_untrusted.stdout)["decision"], "allow")


if __name__ == "__main__":
    unittest.main()
