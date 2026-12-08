#!/usr/bin/env python3
"""End-to-end smoke test suite for carbon-jig (engine, rules, lint, workflow, repos, staging, roadmap, KSF, and hooks).

Creates isolated temporary git repositories so zero user config is touched.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "plugin" / "templates"
CJIG_BIN = TEMPLATE_DIR / "cjig" / "cjig.py"
HOOKS_DIR = REPO_ROOT / "plugin" / "hooks"
MCP_SERVER_BIN = REPO_ROOT / "plugin" / "mcp" / "cjig_ui_server.py"
ELF_KSF_BIN = TEMPLATE_DIR / "cjig" / "scripts" / "elf_ksf_check.py"


def run_cmd(
    cwd: Path,
    *args: str,
    env_extra: dict[str, str] | None = None,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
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
        input=stdin_text,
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
        self.jig_cfg_file = self.tmp_root / "jig-cfg" / "repos.json"
        self.env = {
            "XDG_STATE_HOME": str(self.xdg_state),
            "XDG_CONFIG_HOME": str(self.xdg_cfg),
            "JIG_CONFIG": str(self.jig_cfg_file),
        }

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _init_sample_repo(self, name: str = "app") -> Path:
        repo = self.tmp_root / name
        repo.mkdir(parents=True)
        self.assertEqual(run_cmd(repo, "git", "init", "-b", "main").returncode, 0)
        r = run_cmd(repo, sys.executable, str(CJIG_BIN), "init", "--archetype", "software", env_extra=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)

        (repo / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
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

        (repo / "src" / "calc" / "math_logic.py").write_text(
            "import socket\nSCHEMA_VERSION = 42\ndef add(a: int, b: int) -> int:\n    return a + b\n",
            encoding="utf-8",
        )
        res_c1 = run_cmd(repo, sys.executable, str(CJIG_BIN), "lint", env_extra=self.env)
        self.assertEqual(res_c1.returncode, 2)
        self.assertIn("C1 (pure:calc): imports 'socket'", res_c1.stderr)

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

        (repo / "src" / "calc" / "math_logic.py").write_text(
            "SCHEMA_VERSION = 42  # noqa: E501\ndef add(a: int, b: int) -> int:\n    return a + b\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-A")
        c_noqa = run_cmd(repo, "git", "commit", "-m", "inline noqa allowed at R0")
        self.assertEqual(c_noqa.returncode, 0, c_noqa.stderr)

        (repo / "src" / "calc" / "math_logic.py").write_text(
            "# WORKAROUND: upstream parser off-by-one\nSCHEMA_VERSION = 42\ndef add(a: int, b: int) -> int:\n    return a + b\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-A")
        c_bad = run_cmd(repo, "git", "commit", "-m", "unlogged workaround")
        self.assertNotEqual(c_bad.returncode, 0)
        self.assertIn("R7:", c_bad.stderr)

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
            "# sub-op: add subtract\n\nScope: No phase\nSource: owner / 2026-12-02 (staged as sub-op.md)\n\n"
            "## Intent\nAdd sub.\n\n## Done when\n- [ ] sub works\n\n## Touches\n- `src/calc/math_logic.py`\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-A")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "add spec").returncode, 0)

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

        # Worktree lives outside .git/ at .cjig/worktrees/sub-op and trunk git status stays clean!
        wt = (repo / ".cjig" / "worktrees" / "sub-op").resolve()
        self.assertTrue(wt.is_dir())
        self.assertNotIn(".git", wt.parts)
        self.assertEqual(run_cmd(repo, "git", "status", "--porcelain").stdout.strip(), "")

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

        chk1 = run_cmd(wt, sys.executable, str(CJIG_BIN), "check", env_extra=self.env)
        self.assertEqual(chk1.returncode, 0, chk1.stderr)
        chk2 = run_cmd(wt, sys.executable, str(CJIG_BIN), "check", env_extra=self.env)
        self.assertEqual(chk2.returncode, 0)
        self.assertIn("reused cached pass", chk2.stdout)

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

        ruled = run_cmd(wt, sys.executable, str(CJIG_BIN), "ruled", "sub-op", "owner verified output", env_extra=self.env)
        self.assertEqual(ruled.returncode, 0, ruled.stderr)

        (wt / "docs" / "calc.md").write_text(
            "# Calc\n\nPure arithmetic logic.\n\n## Adder and Subtractor\n\nSums and subtracts integers.\n\n## Invariants\n\n- Addition commutes — arithmetic law; held by `test_ops`.\n",
            encoding="utf-8",
        )
        ho_dirty = run_cmd(wt, sys.executable, str(CJIG_BIN), "handoff", env_extra=self.env)
        self.assertNotEqual(ho_dirty.returncode, 0)
        self.assertIn("commit work before handoff", ho_dirty.stderr)

        sh = run_cmd(repo, sys.executable, str(CJIG_BIN), "share", "sub-op", "docs/calc.md", env_extra=self.env)
        self.assertEqual(sh.returncode, 0, sh.stderr)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "share docs/calc.md").returncode, 0)

        run_cmd(wt, "git", "add", "docs/calc.md")
        c_doc = run_cmd(wt, "git", "commit", "-m", "update calc page")
        self.assertEqual(c_doc.returncode, 0, c_doc.stderr)

        ho_ok = run_cmd(wt, sys.executable, str(CJIG_BIN), "handoff", env_extra=self.env)
        self.assertEqual(ho_ok.returncode, 0, ho_ok.stderr)
        run_cmd(wt, "git", "add", ".cjig/handoffs")
        self.assertEqual(run_cmd(wt, "git", "commit", "-m", "handoff sub-op").returncode, 0)

        gt = run_cmd(repo, sys.executable, str(CJIG_BIN), "gate", "sub-op", env_extra=self.env)
        self.assertEqual(gt.returncode, 0, gt.stderr)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "mark sub-op gated").returncode, 0)

        mg = run_cmd(repo, sys.executable, str(CJIG_BIN), "merge", "sub-op", env_extra=self.env)
        self.assertEqual(mg.returncode, 0, mg.stderr)
        self.assertFalse((repo / ".cjig" / "specs" / "sub-op.md").exists())
        self.assertFalse(wt.exists())
        notes = list((repo / ".cjig" / "handoffs").glob("sub-op-*.md"))
        self.assertEqual(len(notes), 1)
        note_txt = notes[0].read_text(encoding="utf-8")
        self.assertIn("- **Scope:** No phase", note_txt)
        self.assertIn("(staged as sub-op.md)", note_txt)

    def test_worktree_guards_globber_and_dirty_merge(self) -> None:
        repo = self._init_sample_repo("wt-guards-repo")
        for s in ("a.md", "b.md"):
            (repo / ".cjig" / "specs" / s).write_text(f"# {s[:-3]}\n\n## Intent\nx\n\n## Done when\n- [ ] ok\n", encoding="utf-8")
        # tsconfig.json lacking .cjig in exclude is flagged by survey!
        (repo / "tsconfig.json").write_text('{"compilerOptions": {"strict": true}, "exclude": ["node_modules"]}\n', encoding="utf-8")
        run_cmd(repo, "git", "add", "-A")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "specs and tsconfig").returncode, 0)

        surv_warn = run_cmd(repo, sys.executable, str(CJIG_BIN), "survey", env_extra=self.env)
        self.assertIn("lacks '.cjig' in \"exclude\"", surv_warn.stdout)

        (repo / "tsconfig.json").write_text('{"compilerOptions": {"strict": true}, "exclude": ["node_modules", ".cjig"]}\n', encoding="utf-8")
        # Nested subpackage tsconfig cannot traverse root .cjig/worktrees -> no false-positive warning!
        (repo / "packages" / "ui").mkdir(parents=True)
        (repo / "packages" / "ui" / "tsconfig.json").write_text('{"compilerOptions": {"strict": true}}\n', encoding="utf-8")
        run_cmd(repo, "git", "add", "-A")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "exclude .cjig").returncode, 0)
        surv_ok = run_cmd(repo, sys.executable, str(CJIG_BIN), "survey", env_extra=self.env)
        self.assertIn("Survey clean.", surv_ok.stdout)

        # Reserved _gate- / gate- prefix refused
        bad_gate = run_cmd(repo, sys.executable, str(CJIG_BIN), "open", "_gate-foo", "--spec", ".cjig/specs/a.md", env_extra=self.env)
        self.assertEqual(bad_gate.returncode, 2)
        self.assertIn("reserved for gate scratch", bad_gate.stderr)

        # Stem collision: feat/x collides with feat-x
        op1 = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "open", "feat/x",
            "--spec", ".cjig/specs/a.md",
            "--owns", "src/calc/math_logic.py",
            env_extra=self.env,
        )
        self.assertEqual(op1.returncode, 0, op1.stderr)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        run_cmd(repo, "git", "commit", "-m", "open feat/x")

        op_collide = run_cmd(repo, sys.executable, str(CJIG_BIN), "open", "feat-x", "--spec", ".cjig/specs/b.md", env_extra=self.env)
        self.assertEqual(op_collide.returncode, 2)
        self.assertIn("collides with already-open job 'feat/x'", op_collide.stderr)

        # Open sibling job-b to prove R1, R2, R4, and R5 across relocated worktrees!
        op2 = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "open", "job-b",
            "--spec", ".cjig/specs/b.md",
            "--owns", "tests/test_calc.py",
            env_extra=self.env,
        )
        self.assertEqual(op2.returncode, 0, op2.stderr)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "open job-b").returncode, 0)

        wt = (repo / ".cjig" / "worktrees" / "feat-x").resolve()
        wt_b = (repo / ".cjig" / "worktrees" / "job-b").resolve()

        # R4: job-b cannot touch src/calc/math_logic.py (owned exclusively by feat/x)
        (wt_b / "src" / "calc" / "math_logic.py").write_text("SCHEMA_VERSION = 42\n", encoding="utf-8")
        run_cmd(wt_b, "git", "add", "src/calc/math_logic.py")
        r4_fail = run_cmd(wt_b, "git", "commit", "-m", "steal owned file")
        self.assertNotEqual(r4_fail.returncode, 0)
        self.assertIn("R4:", r4_fail.stderr)
        run_cmd(wt_b, "git", "reset", "HEAD", "src/calc/math_logic.py")
        run_cmd(wt_b, "git", "checkout", "--", "src/calc/math_logic.py")

        # R5: job worktree cannot edit .cjig/config.json
        (wt_b / ".cjig" / "config.json").write_text('{"trunk": "main", "risk": "R1"}\n', encoding="utf-8")
        run_cmd(wt_b, "git", "add", ".cjig/config.json")
        r5_fail = run_cmd(wt_b, "git", "commit", "-m", "edit board file off trunk")
        self.assertNotEqual(r5_fail.returncode, 0)
        self.assertIn("R5:", r5_fail.stderr)
        run_cmd(wt_b, "git", "reset", "HEAD", ".cjig/config.json")
        run_cmd(wt_b, "git", "checkout", "--", ".cjig/config.json")

        # R2: stray branch inside worktree not matching any open job is refused
        run_cmd(wt_b, "git", "checkout", "-b", "rogue-branch")
        (wt_b / "rogue.txt").write_text("x\n", encoding="utf-8")
        run_cmd(wt_b, "git", "add", "rogue.txt")
        r2_fail = run_cmd(wt_b, "git", "commit", "-m", "rogue commit")
        self.assertNotEqual(r2_fail.returncode, 0)
        self.assertIn("R2:", r2_fail.stderr)
        run_cmd(wt_b, "git", "reset", "HEAD", "rogue.txt")
        (wt_b / "rogue.txt").unlink()
        run_cmd(wt_b, "git", "checkout", "job-b")

        # R1: trunk checkout switching off main while jobs are open is refused on commit
        run_cmd(repo, "git", "checkout", "-b", "trunk-drift")
        (repo / "drift.txt").write_text("x\n", encoding="utf-8")
        run_cmd(repo, "git", "add", "drift.txt")
        r1_fail = run_cmd(repo, "git", "commit", "-m", "drift on trunk checkout")
        self.assertNotEqual(r1_fail.returncode, 0)
        self.assertIn("R1:", r1_fail.stderr)
        run_cmd(repo, "git", "reset", "HEAD", "drift.txt")
        (repo / "drift.txt").unlink()
        run_cmd(repo, "git", "checkout", "main")

        # Close job-b so feat/x merges cleanly
        run_cmd(repo, "git", "worktree", "remove", "--force", str(wt_b))
        jobs_doc = json.loads((repo / ".cjig" / "jobs.json").read_text(encoding="utf-8"))
        jobs_doc.pop("job-b", None)
        (repo / ".cjig" / "jobs.json").write_text(json.dumps(jobs_doc, indent=2) + "\n", encoding="utf-8")
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        run_cmd(repo, "git", "commit", "-m", "drop job-b")

        # SessionStart hook detects relocated worktree outside .git/
        ss = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(wt), "workspacePaths": [str(repo)]}),
            env={**os.environ, **self.env},
            capture_output=True,
            text=True,
        )
        self.assertIn("subnode session in worktree 'feat-x'", ss.stdout)

        # Handoff paperwork-only job, gate, then dirty the worktree before merge -> merge keeps dirty worktree intact!
        ho = run_cmd(wt, sys.executable, str(CJIG_BIN), "handoff", env_extra=self.env)
        self.assertEqual(ho.returncode, 0, ho.stderr)
        run_cmd(wt, "git", "add", ".cjig/handoffs")
        self.assertEqual(run_cmd(wt, "git", "commit", "-m", "handoff feat/x").returncode, 0)

        gt = run_cmd(repo, sys.executable, str(CJIG_BIN), "gate", "feat/x", env_extra=self.env)
        self.assertEqual(gt.returncode, 0, gt.stderr)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        run_cmd(repo, "git", "commit", "-m", "gate feat/x")

        (wt / "untracked-scratch.txt").write_text("keep me", encoding="utf-8")
        mg_dirty = run_cmd(repo, sys.executable, str(CJIG_BIN), "merge", "feat/x", env_extra=self.env)
        self.assertEqual(mg_dirty.returncode, 0, mg_dirty.stderr)
        self.assertIn("uncommitted changes; kept worktree", mg_dirty.stdout)
        self.assertTrue(wt.is_dir())

    def test_subagent_dispatch_briefs_next_and_skill_parity(self) -> None:
        repo = self._init_sample_repo("dispatch-repo")
        (repo / ".cjig" / "specs" / "worker-task.md").write_text(
            "# worker-task: add mul\n\nScope: No phase\n\n## Intent\nAdd mul.\n\n"
            "## Done when\n- [ ] mul works\n\n## Touches\n- `src/calc/math_logic.py`\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-A")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "add worker-task spec").returncode, 0)

        # 1. `cjig open` prints worker subagent dispatch next step
        op = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "open", "worker-task",
            "--spec", ".cjig/specs/worker-task.md",
            "--owns", "src/calc/math_logic.py",
            env_extra=self.env,
        )
        self.assertEqual(op.returncode, 0, op.stderr)
        self.assertIn("cjig brief work worker-task", op.stdout)
        self.assertIn('invoke_subagent(TypeName="self", Role="cjig Worker: worker-task"', op.stdout)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "open worker-task").returncode, 0)

        wt = (repo / ".cjig" / "worktrees" / "worker-task").resolve()
        self.assertTrue(wt.is_dir())

        # 2. Freshly opened job `cjig next` points to dispatching the worker subagent
        nxt_open = run_cmd(repo, sys.executable, str(CJIG_BIN), "next", "worker-task", env_extra=self.env)
        self.assertEqual(nxt_open.returncode, 0, nxt_open.stderr)
        self.assertIn("next = work", nxt_open.stdout)
        self.assertIn("worker subagent", nxt_open.stdout)
        self.assertIn("cjig brief work worker-task", nxt_open.stdout)

        # 3. `cjig brief work|review|investigate` emit self-contained subagent prompts (and refuse unknown jobs)
        br_work = run_cmd(repo, sys.executable, str(CJIG_BIN), "brief", "work", "worker-task", env_extra=self.env)
        self.assertEqual(br_work.returncode, 0, br_work.stderr)
        self.assertIn("Worker subagent for job 'worker-task'", br_work.stdout)
        self.assertIn(str(wt), br_work.stdout)
        self.assertIn("never modify files in the trunk checkout", br_work.stdout)
        self.assertIn("never self-review", br_work.stdout)
        self.assertIn("separate fresh-context review", br_work.stdout)

        br_rev = run_cmd(repo, sys.executable, str(CJIG_BIN), "brief", "review", "worker-task", env_extra=self.env)
        self.assertEqual(br_rev.returncode, 0, br_rev.stderr)
        self.assertIn("Fresh-context adversarial reviewer subagent for job 'worker-task'", br_rev.stdout)
        self.assertIn("separate, fresh-context reviewer subagent", br_rev.stdout)
        self.assertIn("git diff main...HEAD", br_rev.stdout)
        self.assertIn(".cjig/specs/worker-task.md", br_rev.stdout)
        self.assertIn("AGENTS.md", br_rev.stdout)
        self.assertIn(".cjig/rules/", br_rev.stdout)

        br_inv = run_cmd(repo, sys.executable, str(CJIG_BIN), "brief", "investigate", "worker-task", env_extra=self.env)
        self.assertEqual(br_inv.returncode, 0, br_inv.stderr)
        self.assertIn("Investigator subagent for job 'worker-task'", br_inv.stdout)
        self.assertIn(str(wt), br_inv.stdout)
        self.assertIn("Bug-for: worker-task", br_inv.stdout)

        br_missing = run_cmd(repo, sys.executable, str(CJIG_BIN), "brief", "work", "no-such-job", env_extra=self.env)
        self.assertEqual(br_missing.returncode, 2)
        self.assertIn("no open job 'no-such-job'", br_missing.stderr)

        # 4. Uncommitted edits at commits_ahead == 0 still report `next = work` (never premature `review-work`)
        (wt / "src" / "calc" / "math_logic.py").write_text(
            "SCHEMA_VERSION = 42\ndef add(a: int, b: int) -> int:\n    return a + b\ndef mul(a: int, b: int) -> int:\n    return a * b\n",
            encoding="utf-8",
        )
        nxt_dirty = run_cmd(repo, sys.executable, str(CJIG_BIN), "next", "worker-task", env_extra=self.env)
        self.assertEqual(nxt_dirty.returncode, 0, nxt_dirty.stderr)
        self.assertIn("next = work", nxt_dirty.stdout)
        self.assertIn("uncommitted edits in worktree", nxt_dirty.stdout)
        self.assertNotIn("review-work", nxt_dirty.stdout)

        # 5. After worker commits code, `cjig next` hints fresh reviewer subagent; after blocking finding, hints worker subagent
        run_cmd(wt, "git", "add", "src/calc/math_logic.py")
        self.assertEqual(run_cmd(wt, "git", "commit", "-m", "implement mul").returncode, 0)

        nxt_rev = run_cmd(repo, sys.executable, str(CJIG_BIN), "next", "worker-task", env_extra=self.env)
        self.assertEqual(nxt_rev.returncode, 0, nxt_rev.stderr)
        self.assertIn("next = review-work", nxt_rev.stdout)
        self.assertIn("fresh reviewer subagent", nxt_rev.stdout)
        self.assertIn("cjig brief review worker-task", nxt_rev.stdout)

        rev_block = run_cmd(
            wt, sys.executable, str(CJIG_BIN), "reviewed",
            "--blocking", "1", "--ran", "reviewer-model",
            env_extra=self.env,
        )
        self.assertEqual(rev_block.returncode, 0, rev_block.stderr)

        nxt_fix = run_cmd(repo, sys.executable, str(CJIG_BIN), "next", "worker-task", env_extra=self.env)
        self.assertEqual(nxt_fix.returncode, 0, nxt_fix.stderr)
        self.assertIn("next = fix", nxt_fix.stdout)
        self.assertIn("worker subagent", nxt_fix.stdout)

        # 5. Plugin skill, template, and repo rule parity
        tpl_wf = (TEMPLATE_DIR / "cjig" / "rules" / "rules-workflow.md").read_text(encoding="utf-8")
        repo_wf = (REPO_ROOT / ".cjig" / "rules" / "rules-workflow.md").read_text(encoding="utf-8")
        self.assertEqual(tpl_wf, repo_wf)
        self.assertIn("Worker subagent", tpl_wf)
        self.assertIn("fresh-context reviewer", tpl_wf)

        hub_skill = (REPO_ROOT / "plugin" / "skills" / "cjig-hub" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('invoke_subagent(TypeName="self", Role="cjig Worker: <job>", Prompt=<brief>)', hub_skill)
        self.assertIn('invoke_subagent(TypeName="self", Role="cjig Reviewer: <job>", Prompt=<brief>)', hub_skill)
        self.assertIn("send_message", hub_skill)

        worker_skill = (REPO_ROOT / "plugin" / "skills" / "cjig-worker" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("worker subagent", worker_skill)
        self.assertIn("never self-review", worker_skill)

        reviewer_skill = (REPO_ROOT / "plugin" / "skills" / "cjig-reviewer" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("separate, fresh-context reviewer subagent", reviewer_skill)

        tpl_agents = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("dedicated worker subagent", tpl_agents)
        self.assertIn("separate fresh-context reviewer subagent", tpl_agents)
        self.assertLessEqual(len(tpl_agents.splitlines()), 40)

    def test_repos_feedback_and_bidirectional_staging(self) -> None:
        app = self._init_sample_repo("client-app")
        cjig_mock = self._init_sample_repo("carbon-jig")
        old_jig = self.tmp_root / "legacy-jig-repo"
        (old_jig / ".jig" / "project" / "staging").mkdir(parents=True)
        (old_jig / ".jig" / "process").mkdir(parents=True)
        (old_jig / ".jig" / "process" / "config.json").write_text('{"name": "legacy-jig", "kind": "para"}\n', encoding="utf-8")

        # Seed shared ~/.config/jig/repos.json with original jig fields (aliases, designer, version)
        self.jig_cfg_file.parent.mkdir(parents=True, exist_ok=True)
        self.jig_cfg_file.write_text(json.dumps({
            "north-star": {"path": str(old_jig), "aliases": ["ns"], "designer": "figma-mcp", "version": 3}
        }, indent=2) + "\n", encoding="utf-8")

        # Unregistered carbon-jig prints fallback notice; adding new repo preserves sibling jig fields!
        r_list = run_cmd(app, sys.executable, str(CJIG_BIN), "repos", env_extra=self.env)
        self.assertEqual(r_list.returncode, 0)
        self.assertIn("tool reports wait in ~/.config/jig/feedback while the carbon-jig repo isn't registered", r_list.stdout)

        r_add = run_cmd(app, sys.executable, str(CJIG_BIN), "repos", "add", "client-app", str(app), env_extra=self.env)
        self.assertEqual(r_add.returncode, 0, r_add.stderr)
        saved = json.loads(self.jig_cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["north-star"]["designer"], "figma-mcp")
        self.assertEqual(saved["north-star"]["version"], 3)
        self.assertNotIn("kind", saved["client-app"])

        # Case-insensitive alias AND live .jig/process/config.json board-name ('legacy-jig') lookup work; near-miss NorthStar refused!
        w_ok = run_cmd(app, sys.executable, str(CJIG_BIN), "repos", "which", "NS", env_extra=self.env)
        self.assertEqual(w_ok.returncode, 0)
        self.assertEqual(Path(w_ok.stdout.strip()), old_jig.resolve())
        w_board = run_cmd(app, sys.executable, str(CJIG_BIN), "repos", "which", "legacy-jig", env_extra=self.env)
        self.assertEqual(w_board.returncode, 0)
        self.assertEqual(Path(w_board.stdout.strip()), old_jig.resolve())

        w_near = run_cmd(app, sys.executable, str(CJIG_BIN), "repos", "which", "NorthStar", env_extra=self.env)
        self.assertEqual(w_near.returncode, 2)
        self.assertIn("near-miss repo name 'NorthStar': registered as 'north-star'", w_near.stderr)

        # Standalone `cjig staging check` outside any git repo catches missing `from:` and unsafe destinations
        bad_fb = self.tmp_root / "bad-fb.md"
        bad_fb.write_text(
            "---\nstaged: true\ntarget: carbon-jig\nkind: feedback\nchange: new\n"
            "destination: a fix in carbon-jig\nsource: test\nstatus: staged\n---\n# Missing from\nbody\n",
            encoding="utf-8",
        )
        chk_bad = run_cmd(self.tmp_root, sys.executable, str(CJIG_BIN), "staging", "check", str(bad_fb), env_extra=self.env)
        self.assertEqual(chk_bad.returncode, 2)
        self.assertIn("no from: a report names the repo it came from", chk_bad.stderr)

        # Filing feedback while carbon-jig is unregistered parks in ~/.config/jig/feedback & leaves app clean!
        fb1 = run_cmd(
            app, sys.executable, str(CJIG_BIN), "feedback",
            "--slug", "hook-edge", "--source", "client-app / 2026-12-02 / owner",
            "--body-file", "-",
            env_extra=self.env,
            stdin_text="# Hook edge\n\n## Givens\n- `[seen]` reproduced\n",
        )
        self.assertEqual(fb1.returncode, 0, fb1.stderr)
        fb1_path = Path(fb1.stdout.strip())
        self.assertEqual(fb1_path.parent, self.jig_cfg_file.parent / "feedback")
        self.assertEqual(run_cmd(app, "git", "status", "--porcelain").stdout.strip(), "")

        # Collision-free filename (-2.md) on duplicate slug
        fb2 = run_cmd(
            app, sys.executable, str(CJIG_BIN), "feedback",
            "--slug", "hook-edge", "--source", "client-app / 2026-12-02 / owner",
            "--body-file", "-",
            env_extra=self.env,
            stdin_text="# Second report\n",
        )
        self.assertEqual(fb2.returncode, 0, fb2.stderr)
        self.assertTrue(fb2.stdout.strip().endswith("-2.md"))
        Path(fb2.stdout.strip()).unlink()

        # Register carbon-jig: SessionStart + `cjig next` surface waiting fallback feedback & point to cjig-fix!
        run_cmd(app, sys.executable, str(CJIG_BIN), "repos", "add", "carbon-jig", str(cjig_mock), env_extra=self.env)
        nxt_fb = run_cmd(cjig_mock, sys.executable, str(CJIG_BIN), "next", env_extra=self.env)
        self.assertIn("cjig-fix", nxt_fb.stdout)

        ss_cjig = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(cjig_mock)}),
            env={**os.environ, **self.env},
            capture_output=True,
            text=True,
        )
        self.assertIn("cjig-fix", ss_cjig.stdout)

        # Conclude triage state surfaces owner decision in `cjig next`
        conc = run_cmd(
            cjig_mock, sys.executable, str(CJIG_BIN), "staging",
            "--conclude", fb1_path.name, "--about", "missing OS version",
            env_extra=self.env,
        )
        self.assertEqual(conc.returncode, 0, conc.stderr)
        nxt_conc = run_cmd(cjig_mock, sys.executable, str(CJIG_BIN), "next", env_extra=self.env)
        self.assertIn("concluded (missing OS version)", nxt_conc.stdout)

        # Resolving feedback fails until a spec carries `Source: <source> (staged as <file>)`, then succeeds!
        res_fail = run_cmd(cjig_mock, sys.executable, str(CJIG_BIN), "staging", "resolve", fb1_path.name, env_extra=self.env)
        self.assertEqual(res_fail.returncode, 2)
        self.assertIn("no spec in .cjig/specs/", res_fail.stderr)

        (cjig_mock / ".cjig" / "specs" / "fix-hook-edge.md").write_text(
            f"# fix-hook-edge: fix edge\n\nScope: No phase\n"
            f"Source: client-app / 2026-12-02 / owner (staged as {fb1_path.name}): hook edge\n\n"
            "## Intent\nFix.\n\n## Done when\n- [ ] fixed\n\n## Touches\n- `src/calc/math_logic.py`\n",
            encoding="utf-8",
        )
        res_ok = run_cmd(cjig_mock, sys.executable, str(CJIG_BIN), "staging", "resolve", fb1_path.name, env_extra=self.env)
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        self.assertFalse(fb1_path.exists())

        # Bidirectional staging: forward outbound to original jig (.jig/project/staging/) mapping .cjig/specs/ -> .jig/project/specs/
        # AND allow inline YAML '#' comments documented in cjig-stage/SKILL.md!
        out_to_jig = app / ".cjig" / "staging" / "for-legacy.md"
        out_to_jig.write_text(
            "---\nstaged: true\ntarget: legacy-jig\nkind: spec          # spec | doc\nchange: new         # new | update\n"
            "destination: .cjig/specs/for-legacy.md\nsource: \"The owner, 2026-12-02: 'stage it'\"\nstatus: staged\n---\n"
            "# for-legacy: spec\n\n## Intent\nx\n",
            encoding="utf-8",
        )
        self.assertEqual(
            run_cmd(self.tmp_root, sys.executable, str(CJIG_BIN), "staging", "check", str(out_to_jig), env_extra=self.env).returncode,
            0,
        )
        fwd = run_cmd(app, sys.executable, str(CJIG_BIN), "staging", "resolve", "for-legacy.md", env_extra=self.env)
        self.assertEqual(fwd.returncode, 0, fwd.stderr)
        forwarded_fp = old_jig / ".jig" / "project" / "staging" / "for-legacy.md"
        self.assertTrue(forwarded_fp.is_file())
        self.assertIn("destination: .jig/project/specs/for-legacy.md", forwarded_fp.read_text(encoding="utf-8"))

        in_from_jig = app / ".cjig" / "staging" / "from-jig.md"
        in_from_jig.write_text(
            "---\nstaged: true\ntarget: client-app\nkind: spec\nchange: new\n"
            "destination: .jig/project/specs/from-jig.md\nsource: \"jig session / 2026-12-02; unreviewed\"\nstatus: staged\n---\n"
            "# from-jig: imported spec\n\nScope: No phase\n\n## Intent\ny\n\n## Done when\n- [ ] ok\n",
            encoding="utf-8",
        )
        land = run_cmd(app, sys.executable, str(CJIG_BIN), "staging", "resolve", "from-jig.md", env_extra=self.env)
        self.assertEqual(land.returncode, 0, land.stderr)
        self.assertTrue((app / ".cjig" / "specs" / "from-jig.md").is_file())
        self.assertIn("(staged as from-jig.md)", (app / ".cjig" / "specs" / "from-jig.md").read_text(encoding="utf-8"))

    def test_roadmap_hooks_refusals_and_doc_rename_retarget(self) -> None:
        repo = self._init_sample_repo("rm-hooks-repo")

        # 1. Duplicate JSON keys in roadmap.json refused by pre-commit hook
        (repo / ".cjig" / "roadmap.json").write_text('{"phases": [], "phases": [], "no_phase": []}\n', encoding="utf-8")
        run_cmd(repo, "git", "add", ".cjig/roadmap.json")
        c_dup = run_cmd(repo, "git", "commit", "-m", "dup key")
        self.assertNotEqual(c_dup.returncode, 0)
        self.assertIn("duplicate JSON key 'phases'", c_dup.stderr)

        # 2. Prototype after Production phase order refused
        (repo / ".cjig" / "roadmap.json").write_text(json.dumps({
            "phases": [
                {"name": "v1.0", "scopes": []},
                {"name": "Alpha", "scopes": []},
            ],
            "no_phase": [],
        }, indent=2) + "\n", encoding="utf-8")
        run_cmd(repo, "git", "add", ".cjig/roadmap.json")
        c_order = run_cmd(repo, "git", "commit", "-m", "bad order")
        self.assertNotEqual(c_order.returncode, 0)
        self.assertIn("Prototype -> Pilot -> Production", c_order.stderr)

        # 3. Dependency ring refused naming all cycle members
        (repo / ".cjig" / "roadmap.json").write_text(json.dumps({
            "phases": [{
                "name": "Phase 1",
                "scopes": [
                    {"id": "s1", "after": ["Phase 1/s2"], "holds": []},
                    {"id": "s2", "after": ["Phase 1/s1"], "holds": []},
                ],
            }],
            "no_phase": [],
        }, indent=2) + "\n", encoding="utf-8")
        run_cmd(repo, "git", "add", ".cjig/roadmap.json")
        c_ring = run_cmd(repo, "git", "commit", "-m", "cycle")
        self.assertNotEqual(c_ring.returncode, 0)
        self.assertIn("dependency cycle (ring)", c_ring.stderr)

        # 4. Self-wait, unheld tracked .cjig/staging/ file, and STAGED_CITE refused by pre-commit hook
        (repo / ".cjig" / "roadmap.json").write_text(json.dumps({
            "phases": [{"name": "Phase 1", "scopes": [{"id": "s1", "after": ["Phase 1/s1"], "holds": []}]}],
            "no_phase": [],
        }, indent=2) + "\n", encoding="utf-8")
        run_cmd(repo, "git", "add", ".cjig/roadmap.json")
        c_self = run_cmd(repo, "git", "commit", "-m", "self wait")
        self.assertNotEqual(c_self.returncode, 0)
        self.assertIn("self-wait", c_self.stderr)
        run_cmd(repo, "git", "reset", "HEAD", ".cjig/roadmap.json")
        run_cmd(repo, "git", "checkout", "--", ".cjig/roadmap.json")

        (repo / ".cjig" / "staging" / "unheld.md").write_text(
            "---\nstaged: true\ntarget: rm-hooks-repo\nkind: spec\nchange: new\n"
            "destination: .cjig/specs/unheld.md\nsource: test\nstatus: staged\n---\n# unheld\nbody\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-f", ".cjig/staging/unheld.md")
        c_unheld = run_cmd(repo, "git", "commit", "-m", "track unheld staging")
        self.assertNotEqual(c_unheld.returncode, 0)
        self.assertIn("unheld staging file", c_unheld.stderr)
        run_cmd(repo, "git", "rm", "-f", ".cjig/staging/unheld.md")

        (repo / ".cjig" / "specs" / "bad-cite.md").write_text(
            "# bad-cite\n\nSee `.cjig/staging/temp.md`.\n", encoding="utf-8"
        )
        run_cmd(repo, "git", "add", ".cjig/specs/bad-cite.md")
        c_cite = run_cmd(repo, "git", "commit", "-m", "staged cite")
        self.assertNotEqual(c_cite.returncode, 0)
        self.assertIn("STAGED_CITE", c_cite.stderr)
        run_cmd(repo, "git", "reset", "HEAD", ".cjig/specs/bad-cite.md")
        (repo / ".cjig" / "specs" / "bad-cite.md").unlink()

        # 5. Valid scope touching docs/calc.md + dropped-scope protection + docs rename retargeting on merge
        (repo / ".cjig" / "specs" / "ren-doc.md").write_text(
            "# ren-doc: rename doc\n\nScope: Phase 1/core\n\n## Intent\nRename.\n\n## Done when\n- [ ] ok\n",
            encoding="utf-8",
        )
        (repo / ".cjig" / "roadmap.json").write_text(json.dumps({
            "phases": [{
                "name": "Phase 1",
                "scopes": [{"id": "core", "touches": ["docs/calc.md"], "holds": ["spec:ren-doc"]}],
            }],
            "no_phase": [],
        }, indent=2) + "\n", encoding="utf-8")
        run_cmd(repo, "git", "add", "-A")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "valid roadmap").returncode, 0)

        # Dropping Phase 1/core while ren-doc.md still cites it is refused!
        (repo / ".cjig" / "roadmap.json").write_text('{"phases": [{"name": "Phase 1", "scopes": []}], "no_phase": []}\n', encoding="utf-8")
        run_cmd(repo, "git", "add", ".cjig/roadmap.json")
        c_drop = run_cmd(repo, "git", "commit", "-m", "drop active scope")
        self.assertNotEqual(c_drop.returncode, 0)
        self.assertIn("dropped scope 'Phase 1/core'", c_drop.stderr)
        run_cmd(repo, "git", "reset", "HEAD", ".cjig/roadmap.json")
        run_cmd(repo, "git", "checkout", "--", ".cjig/roadmap.json")

        # Rename docs/calc.md -> docs/arithmetic.md in a job and verify merge retargets roadmap touches!
        op = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "open", "ren-doc",
            "--spec", ".cjig/specs/ren-doc.md",
            "--owns", "docs/calc.md", ".cjig/systems.json",
            env_extra=self.env,
        )
        self.assertEqual(op.returncode, 0, op.stderr)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        run_cmd(repo, "git", "commit", "-m", "open ren-doc")

        wt = repo / ".cjig" / "worktrees" / "ren-doc"
        run_cmd(wt, "git", "mv", "docs/calc.md", "docs/arithmetic.md")
        run_cmd(wt, "git", "commit", "-m", "rename calc doc")
        # Also update systems.json page on trunk before gate so check passes
        sys_doc = json.loads((repo / ".cjig" / "systems.json").read_text(encoding="utf-8"))
        sys_doc["systems"]["calc"]["page"] = "docs/arithmetic.md"
        (repo / ".cjig" / "systems.json").write_text(json.dumps(sys_doc, indent=2) + "\n", encoding="utf-8")
        run_cmd(repo, "git", "add", ".cjig/systems.json")
        run_cmd(repo, "git", "commit", "-m", "point calc system page at arithmetic.md")

        run_cmd(wt, sys.executable, str(CJIG_BIN), "catch-up", env_extra=self.env)
        self.assertEqual(run_cmd(wt, sys.executable, str(CJIG_BIN), "handoff", env_extra=self.env).returncode, 0)
        run_cmd(wt, "git", "add", ".cjig/handoffs")
        run_cmd(wt, "git", "commit", "-m", "handoff ren-doc")

        self.assertEqual(run_cmd(repo, sys.executable, str(CJIG_BIN), "gate", "ren-doc", env_extra=self.env).returncode, 0)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        run_cmd(repo, "git", "commit", "-m", "gate ren-doc")
        mg = run_cmd(repo, sys.executable, str(CJIG_BIN), "merge", "ren-doc", env_extra=self.env)
        self.assertEqual(mg.returncode, 0, mg.stderr)

        rm_after = json.loads((repo / ".cjig" / "roadmap.json").read_text(encoding="utf-8"))
        self.assertEqual(rm_after["phases"][0]["scopes"][0]["touches"], ["docs/arithmetic.md"])

    def test_roadmap_unphased_scope_dag_and_r8_unopened(self) -> None:
        repo = self._init_sample_repo("dag-repo")
        (repo / ".cjig" / "roadmap.json").write_text(json.dumps({
            "products": [],
            "phases": [{"name": "Phase 1", "scopes": []}],
            "no_phase": [],
        }, indent=2) + "\n", encoding="utf-8")
        run_cmd(repo, "git", "add", ".cjig/roadmap.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "seed Phase 1").returncode, 0)

        # Stage parallel roots with numbered staged filenames (01-core-a.md -> .cjig/specs/core-a.md) feeding join (02-subsys-join.md -> .cjig/specs/subsys-join.md)
        stg_dir = repo / ".cjig" / "staging"
        for fname, dest_name, after_hdr in (
            ("01-core-a.md", "core-a.md", ""),
            ("board-b.md", "board-b.md", ""),
            ("02-subsys-join.md", "subsys-join.md", "after: [01-core-a.md, board-b.md]\n"),
        ):
            stem = dest_name[:-3]
            (stg_dir / fname).write_text(
                f"---\nstaged: true\ntarget: dag-repo\nkind: spec\nchange: new\n"
                f"destination: .cjig/specs/{dest_name}\nsource: \"The owner, 2026-12-02: 'stage {stem}'\"\n"
                f"{after_hdr}status: staged\n---\n"
                f"# {stem}: spec\n\nScope: No phase\n\n## Intent\nBuild {stem}.\n\n## Done when\n- [ ] ok\n",
                encoding="utf-8",
            )

        # Hold all 3 as an unphased scope No phase/tamble-sim (tracks staged files via git add -f!)
        h_res = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "roadmap", "hold", "No phase/tamble-sim",
            "staged:01-core-a.md", "staged:board-b.md", "staged:02-subsys-join.md",
            "--text", "TAMBLE simulator scope",
            env_extra=self.env,
        )
        self.assertEqual(h_res.returncode, 0, h_res.stderr)
        run_cmd(repo, "git", "add", ".cjig/roadmap.json")
        c_held = run_cmd(repo, "git", "commit", "-m", "hold unphased tamble-sim scope")
        self.assertEqual(c_held.returncode, 0, c_held.stderr)

        # Resolving join before roots is refused!
        r_premature = run_cmd(repo, sys.executable, str(CJIG_BIN), "staging", "resolve", "02-subsys-join.md", env_extra=self.env)
        self.assertEqual(r_premature.returncode, 2)
        self.assertIn("upstream staged file(s) still unresolved", r_premature.stderr)

        # Resolve roots in parallel, then join -> roadmap rewrites staged:* (including 01-core-a.md -> spec:core-a) preserving DAG!
        for fn in ("01-core-a.md", "board-b.md", "02-subsys-join.md"):
            r_ok = run_cmd(repo, sys.executable, str(CJIG_BIN), "staging", "resolve", fn, env_extra=self.env)
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertIn("After: core-a, board-b", (repo / ".cjig" / "specs" / "subsys-join.md").read_text(encoding="utf-8"))
        run_cmd(repo, "git", "add", "-A")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "resolve tamble-sim specs").returncode, 0)

        # Place unphased scope No phase/tamble-sim into Phase 1 atomically!
        pl = run_cmd(repo, sys.executable, str(CJIG_BIN), "roadmap", "place", "tamble-sim", "Phase 1", env_extra=self.env)
        self.assertEqual(pl.returncode, 0, pl.stderr)
        run_cmd(repo, "git", "add", "-A")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "place tamble-sim into Phase 1").returncode, 0)

        self.assertIn("Scope: Phase 1/tamble-sim", (repo / ".cjig" / "specs" / "subsys-join.md").read_text(encoding="utf-8"))

        # ASCII chart & --json --id show parallel roots + blocked join
        chart = run_cmd(repo, sys.executable, str(CJIG_BIN), "roadmap", "show", env_extra=self.env)
        self.assertEqual(chart.returncode, 0, chart.stderr)
        self.assertIn("-->", chart.stdout)

        jview = json.loads(
            run_cmd(repo, sys.executable, str(CJIG_BIN), "roadmap", "--json", "--id", "Phase 1/tamble-sim", env_extra=self.env).stdout
        )
        by_ent = {h["entry"]: h for h in jview["holds"]}
        self.assertFalse(by_ent["spec:core-a"]["blocked"])
        self.assertFalse(by_ent["spec:board-b"]["blocked"])
        self.assertTrue(by_ent["spec:subsys-join"]["blocked"])

        # R8 blocks opening subsys-join even when core-a & board-b are UNOPENED (jobs.json is {})!
        r8_open = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "open", "subsys-join",
            "--spec", ".cjig/specs/subsys-join.md",
            env_extra=self.env,
        )
        self.assertEqual(r8_open.returncode, 2)
        self.assertIn("R8:", r8_open.stderr)
        self.assertIn("core-a", r8_open.stderr)

        # R8 also blocks scope-qualified entry refs (Phase 1/tamble-sim/spec:core-a) and unknown After: targets!
        r8_qual = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "open", "board-b",
            "--spec", ".cjig/specs/board-b.md",
            "--after", "Phase 1/tamble-sim/spec:core-a",
            env_extra=self.env,
        )
        self.assertEqual(r8_qual.returncode, 2)
        self.assertIn("R8:", r8_qual.stderr)

        r8_unknown = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "open", "board-b",
            "--spec", ".cjig/specs/board-b.md",
            "--after", "nonexistent-upstream",
            env_extra=self.env,
        )
        self.assertEqual(r8_unknown.returncode, 2)
        self.assertIn("R8:", r8_unknown.stderr)

        # `cjig next` offers unblocked root spec in Phase 1/tamble-sim
        nxt = run_cmd(repo, sys.executable, str(CJIG_BIN), "next", env_extra=self.env)
        self.assertIn("Phase 1/tamble-sim", nxt.stdout)
        self.assertIn("core-a", nxt.stdout)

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

        pre_in = json.dumps({
            "cwd": str(repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit --no-verify -m wip"}},
        })
        pre_p = subprocess.run([sys.executable, str(HOOKS_DIR / "pre_tool_guard.py")], input=pre_in, capture_output=True, text=True)
        self.assertEqual(json.loads(pre_p.stdout)["decision"], "deny")

        stop_ok = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "continuationActive": False}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(stop_ok.stdout)["decision"], "allow")
        self.assertTrue((repo / ".cjig" / "state" / "stop_cache.json").is_file())

        (repo / "src" / "calc" / "math_logic.py").write_text("import socket\n", encoding="utf-8")
        stop_fail = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "continuationActive": False}),
            capture_output=True, text=True,
        )
        out_fail = json.loads(stop_fail.stdout)
        self.assertEqual(out_fail["decision"], "continue")
        self.assertIn("C1", out_fail["reason"])

        stop_loop = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "continuationActive": True}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(stop_loop.stdout)["decision"], "allow")

        common = Path(run_cmd(repo, "git", "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
        self.assertFalse((common / "cjig").exists())
        (repo / ".cjig" / "state" / "enabled").unlink()
        stop_untrusted = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "continuationActive": False}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(stop_untrusted.stdout)["decision"], "allow")

        # Un-enabled clone with staged/jobs files must NOT emit SessionStart systemMessage or run format.sh!
        (repo / ".cjig" / "jobs.json").write_text('{"untrusted-job": {}}\n', encoding="utf-8")
        ss_untrusted = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(repo)}),
            env={**os.environ, **self.env},
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(ss_untrusted.stdout), {})

        marker = repo / "formatted-ran.txt"
        (repo / ".cjig" / "scripts" / "format.sh").write_text(f"#!/usr/bin/env bash\ntouch {marker}\n", encoding="utf-8")
        subprocess.run(
            [sys.executable, str(HOOKS_DIR / "post_edit_format.py")],
            input=json.dumps({"cwd": str(repo), "toolCall": {"args": {"Path": str(repo / "README.md")}}}),
            capture_output=True, text=True,
        )
        self.assertFalse(marker.exists())

    def test_mcp_decision_ui_server_and_state_machine(self) -> None:
        data_dir = self.tmp_root / "mcp-ui-data"
        proc = subprocess.Popen(
            [sys.executable, str(MCP_SERVER_BIN), f"--data_dir={data_dir}"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdin is not None and proc.stdout is not None
        req_seq = 0

        def rpc_jsonl(method: str, params: dict | None = None) -> dict:
            nonlocal req_seq
            req_seq += 1
            payload = {"jsonrpc": "2.0", "id": req_seq, "method": method, "params": params or {}}
            proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
            proc.stdin.flush()
            line = proc.stdout.readline()
            self.assertTrue(line, "unexpected EOF from cjig_ui_server")
            return json.loads(line.decode("utf-8"))

        def rpc_framed(method: str, params: dict | None = None) -> dict:
            nonlocal req_seq
            req_seq += 1
            body = json.dumps({"jsonrpc": "2.0", "id": req_seq, "method": method, "params": params or {}}).encode("utf-8")
            proc.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
            proc.stdin.flush()
            hdr = proc.stdout.readline()
            self.assertTrue(hdr.lower().startswith(b"content-length:"))
            length = int(hdr.split(b":", 1)[1].strip())
            sep = proc.stdout.readline()
            self.assertEqual(sep, b"\r\n")
            raw = proc.stdout.read(length)
            return json.loads(raw.decode("utf-8"))

        try:
            # 1. Handshake (Content-Length framing + JSONL notification + tools/resources discovery)
            init_resp = rpc_framed("initialize", {"protocolVersion": "2025-03-26"})
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "carbon-jig-ui")
            proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n").encode("utf-8"))
            proc.stdin.flush()

            tools_resp = rpc_jsonl("tools/list")
            tools_by_name = {t["name"]: t for t in tools_resp["result"]["tools"]}
            self.assertEqual(
                set(tools_by_name.keys()),
                {
                    "present_decisions",
                    "open_decisions_pane",
                    "get_decision_panel_state",
                    "save_decision_draft",
                    "submit_decisions",
                },
            )
            self.assertEqual(tools_by_name["present_decisions"]["_meta"]["ui"]["resourceUri"], "ui://cjig/decision-panel.html")
            self.assertEqual(tools_by_name["present_decisions"]["_meta"]["ui"]["visibility"], ["model", "app"])
            self.assertNotIn("required", tools_by_name["present_decisions"]["inputSchema"])
            self.assertEqual(tools_by_name["get_decision_panel_state"]["_meta"]["ui"]["visibility"], ["app"])
            self.assertEqual(tools_by_name["save_decision_draft"]["_meta"]["ui"]["visibility"], ["app"])
            self.assertEqual(tools_by_name["submit_decisions"]["_meta"]["ui"]["visibility"], ["app"])

            res_read = rpc_jsonl("resources/read", {"uri": "ui://cjig/decision-panel.html"})
            res_item = res_read["result"]["contents"][0]
            self.assertEqual(res_item["mimeType"], "text/html;profile=mcp-app")
            for token in (
                "ui/initialize",
                "ui/notifications/initialized",
                "ui/message",
                "get_decision_panel_state",
                "Elaborate",
                "Hold",
                "Other",
            ):
                self.assertIn(token, res_item["text"])

            bad_uri = rpc_jsonl("resources/read", {"uri": "ui://cjig/unknown.html"})
            self.assertEqual(bad_uri["error"]["code"], -32602)

            # Malformed / oversized Content-Length frame is rejected without crashing stdio loop
            proc.stdin.write(b"Content-Length: 999999999\r\n\r\n")
            proc.stdin.flush()
            self.assertEqual(rpc_jsonl("ping")["result"], {})

            # 2. Refused cases before any deck state exists
            empty_err = rpc_jsonl("tools/call", {"name": "present_decisions", "arguments": {"deck_id": "demo", "items": []}})
            self.assertTrue(empty_err["result"]["isError"])

            dup_err = rpc_jsonl(
                "tools/call",
                {
                    "name": "present_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "items": [
                            {"id": "dup-id", "title": "First", "options": [{"label": "Yes"}]},
                            {"id": "dup-id", "title": "Second", "options": [{"label": "No"}]},
                        ],
                    },
                },
            )
            self.assertTrue(dup_err["result"]["isError"])
            self.assertIn("duplicate item id", dup_err["result"]["content"][0]["text"])

            # 3. Passing multi-turn flow: Turn 1 presents 4 items (option, other, elaborate, hold)
            t1_present = rpc_jsonl(
                "tools/call",
                {
                    "name": "present_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "title": "Release Plan",
                        "items": [
                            {
                                "id": "item-opt",
                                "title": "Merge target",
                                "options": [
                                    {"id": "merge-main", "label": "Merge to main", "recommended": True},
                                    {"id": "stay-branch", "label": "Keep on branch"},
                                ],
                            },
                            {
                                "id": "item-other",
                                "title": "Version tag",
                                "options": [{"id": "v1-0-2", "label": "v1.0.2"}],
                            },
                            {
                                "id": "item-elab",
                                "title": "Storage backend",
                                "options": [
                                    {"id": "json", "label": "Atomic JSON"},
                                    {"id": "sqlite", "label": "SQLite"},
                                ],
                            },
                            {
                                "id": "item-hold",
                                "title": "Telemetry export",
                                "options": [
                                    {"id": "off", "label": "Disabled"},
                                    {"id": "opt-in", "label": "Opt-in local"},
                                ],
                            },
                        ],
                    },
                },
            )
            self.assertFalse(t1_present["result"].get("isError", False))
            t1_sc = t1_present["result"]["structuredContent"]
            t1_panel_id = t1_sc["panelId"]
            self.assertEqual(len(t1_sc["items"]), 4)
            self.assertEqual(len(t1_sc["heldItems"]), 0)
            for it in t1_sc["items"]:
                self.assertEqual(it["metaActions"], ["elaborate", "hold", "other"])

            # Draft save + side-pane reopen preserves draft
            draft_payload = {
                "item-opt": {"mode": "option", "selected": ["merge-main"], "otherText": "", "elaborateNote": ""},
                "item-other": {"mode": "other", "selected": [], "otherText": "Tag v1.0.2-rc1 first", "elaborateNote": ""},
                "item-elab": {"mode": "elaborate", "selected": [], "otherText": "", "elaborateNote": "Locking contention"},
                "item-hold": {"mode": "hold", "selected": [], "otherText": "", "elaborateNote": ""},
            }
            save_res = rpc_jsonl(
                "tools/call",
                {
                    "name": "save_decision_draft",
                    "arguments": {"deck_id": "demo", "panel_id": t1_panel_id, "draft": draft_payload},
                },
            )
            self.assertTrue(save_res["result"]["structuredContent"]["ok"])
            reload_pre = rpc_jsonl(
                "tools/call",
                {"name": "get_decision_panel_state", "arguments": {"deck_id": "demo", "panel_id": t1_panel_id}},
            )["result"]["structuredContent"]
            self.assertTrue(reload_pre["found"])
            self.assertFalse(reload_pre["submitted"])
            self.assertEqual(reload_pre["draft"]["item-other"]["otherText"], "Tag v1.0.2-rc1 first")

            pane_res = rpc_jsonl("tools/call", {"name": "open_decisions_pane", "arguments": {"deck_id": "demo"}})
            self.assertEqual(pane_res["result"]["structuredContent"]["draft"]["item-other"]["otherText"], "Tag v1.0.2-rc1 first")

            # Re-presenting before submission carries forward unsent draft selections/otherText (B1)
            t1_re_present = rpc_jsonl(
                "tools/call",
                {
                    "name": "present_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "title": "Release Plan",
                        "items": t1_sc["items"],
                    },
                },
            )["result"]["structuredContent"]
            t1_panel_id = t1_re_present["panelId"]
            self.assertEqual(t1_re_present["draft"]["item-other"]["otherText"], "Tag v1.0.2-rc1 first")
            self.assertEqual(t1_re_present["draft"]["item-opt"]["selected"], ["merge-main"])

            # Refused submit cases on Turn 1 (missing item, empty Other text, unselected mode, unknown option ID)
            missing_sub = rpc_jsonl(
                "tools/call",
                {
                    "name": "submit_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "panel_id": t1_panel_id,
                        "decisions": {"item-opt": draft_payload["item-opt"]},
                    },
                },
            )
            self.assertTrue(missing_sub["result"]["isError"])

            empty_other_sub = rpc_jsonl(
                "tools/call",
                {
                    "name": "submit_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "panel_id": t1_panel_id,
                        "decisions": {
                            **draft_payload,
                            "item-other": {"mode": "other", "selected": [], "otherText": "   ", "elaborateNote": ""},
                        },
                    },
                },
            )
            self.assertTrue(empty_other_sub["result"]["isError"])

            unselected_sub = rpc_jsonl(
                "tools/call",
                {
                    "name": "submit_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "panel_id": t1_panel_id,
                        "decisions": {
                            **draft_payload,
                            "item-hold": {"mode": "", "selected": [], "otherText": "", "elaborateNote": ""},
                        },
                    },
                },
            )
            self.assertTrue(unselected_sub["result"]["isError"])

            bad_opt_sub = rpc_jsonl(
                "tools/call",
                {
                    "name": "submit_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "panel_id": t1_panel_id,
                        "decisions": {
                            **draft_payload,
                            "item-opt": {"mode": "option", "selected": ["nonexistent-opt"], "otherText": "", "elaborateNote": ""},
                        },
                    },
                },
            )
            self.assertTrue(bad_opt_sub["result"]["isError"])

            # Valid Turn 1 submission
            t1_sub = rpc_jsonl(
                "tools/call",
                {
                    "name": "submit_decisions",
                    "arguments": {"deck_id": "demo", "panel_id": t1_panel_id, "decisions": draft_payload},
                },
            )
            self.assertFalse(t1_sub["result"].get("isError", False))
            reload_post = rpc_jsonl(
                "tools/call",
                {"name": "get_decision_panel_state", "arguments": {"deck_id": "demo", "panel_id": t1_panel_id}},
            )["result"]["structuredContent"]
            self.assertTrue(reload_post["submitted"])
            t1_msg = t1_sub["result"]["structuredContent"]["messageText"]
            self.assertEqual(t1_sub["result"]["structuredContent"]["counts"], {"answered": 2, "elaborate": 1, "held": 1})
            self.assertIn("### Answered", t1_msg)
            self.assertIn("[item-opt] Merge target:** Merge to main", t1_msg)
            self.assertIn("[item-other] Version tag** *(Other)*: Tag v1.0.2-rc1 first", t1_msg)
            self.assertIn("### Elaborate Next Turn", t1_msg)
            self.assertIn("[item-elab] Storage backend** — focus: Locking contention", t1_msg)
            self.assertIn("### Held Items", t1_msg)
            self.assertIn("[item-hold] Telemetry export**", t1_msg)

            # 4. Turn 2: model omits answered items & omits held_items arg -> server auto-merges held item & marks elaboration!
            t2_present = rpc_jsonl(
                "tools/call",
                {
                    "name": "present_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "title": "Release Plan (Round 2)",
                        "items": [
                            {
                                "id": "item-elab",
                                "title": "Storage backend",
                                "context": "Atomic os.replace on a <4KB JSON deck avoids SQLite WAL lock files across worktrees.",
                                "options": [
                                    {"id": "json", "label": "Atomic JSON", "recommended": True},
                                    {"id": "sqlite", "label": "SQLite"},
                                ],
                            }
                        ],
                    },
                },
            )
            self.assertFalse(t2_present["result"].get("isError", False))
            t2_sc = t2_present["result"]["structuredContent"]
            self.assertEqual([i["id"] for i in t2_sc["items"]], ["item-elab"])
            self.assertEqual([h["id"] for h in t2_sc["heldItems"]], ["item-hold"])
            elab_item = t2_sc["items"][0]
            held_item = t2_sc["heldItems"][0]
            self.assertTrue(elab_item["elaborated"])
            self.assertEqual(elab_item["elaborationRound"], 1)
            self.assertIn("Atomic os.replace", elab_item["context"])
            self.assertEqual(elab_item["metaActions"], ["elaborate", "hold", "other"])
            self.assertTrue(held_item["held"])
            self.assertEqual(held_item["metaActions"], ["elaborate", "hold", "other"])
            self.assertEqual(t2_sc["draft"]["item-hold"]["mode"], "hold")

            # Re-elaborate an already-elaborated item on Turn 2, then verify round increments to 2 on Turn 3
            t2_sub = rpc_jsonl(
                "tools/call",
                {
                    "name": "submit_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "panel_id": t2_sc["panelId"],
                        "decisions": {
                            "item-elab": {"mode": "elaborate", "selected": [], "otherText": "", "elaborateNote": "Crash recovery"},
                            "item-hold": {"mode": "hold", "selected": [], "otherText": "", "elaborateNote": ""},
                        },
                    },
                },
            )
            self.assertFalse(t2_sub["result"].get("isError", False))

            t3_present = rpc_jsonl(
                "tools/call",
                {
                    "name": "present_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        # Omit items (rescues pending_elaboration!) AND pass terse held_items stub (preserves saved options!)
                        "held_items": [{"id": "item-hold", "title": "Telemetry export"}],
                    },
                },
            )
            t3_sc = t3_present["result"]["structuredContent"]
            self.assertEqual(t3_sc["items"][0]["id"], "item-elab")
            self.assertEqual(t3_sc["items"][0]["elaborationRound"], 2)
            self.assertEqual(len(t3_sc["items"][0]["options"]), 2)
            self.assertEqual(t3_sc["items"][0]["metaActions"], ["elaborate", "hold", "other"])
            self.assertEqual(len(t3_sc["heldItems"][0]["options"]), 2)
            self.assertEqual(t3_sc["heldItems"][0]["metaActions"], ["elaborate", "hold", "other"])

            # 5. Resolve both remaining items (option + Other on held item) -> held_items & pending_elaboration become empty
            t3_sub = rpc_jsonl(
                "tools/call",
                {
                    "name": "submit_decisions",
                    "arguments": {
                        "deck_id": "demo",
                        "panel_id": t3_sc["panelId"],
                        "decisions": {
                            "item-elab": {"mode": "option", "selected": ["json"], "otherText": "", "elaborateNote": ""},
                            "item-hold": {"mode": "other", "selected": [], "otherText": "Keep strictly offline", "elaborateNote": ""},
                        },
                    },
                },
            )
            self.assertFalse(t3_sub["result"].get("isError", False))
            self.assertEqual(t3_sub["result"]["structuredContent"]["counts"], {"answered": 2, "elaborate": 0, "held": 0})

            saved_doc = json.loads((data_dir / "decks.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_doc["decks"]["demo"]["held_items"], {})
            self.assertEqual(saved_doc["decks"]["demo"]["pending_elaboration"], {})
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)
            proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()

    def test_runtime_under_dot_cjig_lifecycle_and_legacy_migration(self) -> None:
        # 1. Full init -> open -> commit -> check -> reviewed -> ruled -> handoff -> gate -> merge
        #    with zero .git/cjig/ files created and clean trunk git status.
        repo = self._init_sample_repo("dot-cjig-lifecycle")
        common = Path(run_cmd(repo, "git", "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
        self.assertFalse((common / "cjig").exists())

        for sub in ("worktrees", "state", "setups", "staging"):
            gi = repo / ".cjig" / sub / ".gitignore"
            self.assertTrue(gi.is_file(), f"missing .cjig/{sub}/.gitignore")
            self.assertEqual(gi.read_text(encoding="utf-8"), "*\n!.gitignore\n")

        self.assertTrue((repo / ".cjig" / "state" / "enabled").is_file())
        self.assertEqual(run_cmd(repo, "git", "ls-files", "--", ".cjig/state/enabled").stdout.strip(), "")

        # Stock setups under .cjig/setups/ are gitignored and pruned by survey & lint
        seed_dir = repo / ".cjig" / "setups" / "seed-hash-1"
        seed_dir.mkdir(parents=True, exist_ok=True)
        (seed_dir / "unmapped_helper.py").write_text("def f() -> int:\n    return 1\n", encoding="utf-8")
        (seed_dir / "test_orphan.py").write_text("def test_vacuous():\n    x = 1\n", encoding="utf-8")
        (seed_dir / "platformio.ini").write_text("[env:esp32]\n", encoding="utf-8")
        self.assertEqual(run_cmd(repo, "git", "status", "--porcelain").stdout.strip(), "")
        self.assertEqual(run_cmd(repo, sys.executable, str(CJIG_BIN), "lint", env_extra=self.env).returncode, 0)
        surv = run_cmd(repo, sys.executable, str(CJIG_BIN), "survey", env_extra=self.env)
        self.assertEqual(surv.returncode, 0, surv.stderr)
        self.assertIn("Survey clean.", surv.stdout)

        # Roadmap draft/edit writes under .cjig/state/roadmap-draft.json
        dr = run_cmd(repo, sys.executable, str(CJIG_BIN), "roadmap", "--draft", env_extra=self.env)
        self.assertEqual(dr.returncode, 0, dr.stderr)
        draft_fp = Path(dr.stdout.strip())
        self.assertEqual(draft_fp.resolve(), (repo / ".cjig" / "state" / "roadmap-draft.json").resolve())
        self.assertTrue(draft_fp.is_file())
        ed = run_cmd(repo, sys.executable, str(CJIG_BIN), "roadmap", "--edit", env_extra=self.env)
        self.assertEqual(ed.returncode, 0, ed.stderr)
        self.assertFalse(draft_fp.exists())
        run_cmd(repo, "git", "checkout", "--", ".cjig/roadmap.json")

        # Feedback triage writes under .cjig/state/triage.json
        fb_stg = repo / ".cjig" / "staging" / "feedback-demo-2026-12-07-sample.md"
        fb_stg.write_text(
            "---\nstaged: true\ntarget: dot-cjig-lifecycle\nkind: feedback\nchange: new\n"
            "destination: a fix in dot-cjig-lifecycle\nsource: \"owner / 2026-12-07\"\n"
            "from: demo\ncjig_version: abcdef123456\nstatus: staged\n---\n\nReport.\n",
            encoding="utf-8",
        )
        conc = run_cmd(
            repo, sys.executable, str(CJIG_BIN), "staging",
            "--conclude", fb_stg.name, "--about", "need repro logs",
            env_extra=self.env,
        )
        self.assertEqual(conc.returncode, 0, conc.stderr)
        self.assertTrue((repo / ".cjig" / "state" / "triage.json").is_file())
        ss_triage = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(repo)}),
            env={**os.environ, **self.env},
            capture_output=True, text=True,
        )
        self.assertIn("1 concluded feedback report(s)", ss_triage.stdout)
        self.assertEqual(
            run_cmd(repo, sys.executable, str(CJIG_BIN), "staging", "drop", fb_stg.name, env_extra=self.env).returncode,
            0,
        )

        # Open job, commit in worktree, check, reviewed, ruled, stop_check, handoff, gate, merge
        (repo / ".cjig" / "specs" / "mul-op.md").write_text(
            "# mul-op: add multiply\n\nScope: No phase\nSource: owner / 2026-12-07\n\n"
            "## Intent\nAdd mul.\n\n## Done when\n- [ ] mul works\n\n## Touches\n- `src/calc/math_logic.py`\n",
            encoding="utf-8",
        )
        run_cmd(repo, "git", "add", "-A")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "add mul spec").returncode, 0)

        self.assertEqual(
            run_cmd(
                repo, sys.executable, str(CJIG_BIN), "open", "mul-op",
                "--spec", ".cjig/specs/mul-op.md",
                "--owns", "src/calc/math_logic.py", "tests/test_calc.py", "docs/calc.md",
                env_extra=self.env,
            ).returncode,
            0,
        )
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "open mul-op").returncode, 0)

        wt = (repo / ".cjig" / "worktrees" / "mul-op").resolve()
        (wt / "src" / "calc" / "math_logic.py").write_text(
            "from src.calc.math_logic import *  # replaced below\n", encoding="utf-8"
        )
        (wt / "src" / "calc" / "math_logic.py").write_text(
            "def add(a: int, b: int) -> int:\n    return a + b\ndef mul(a: int, b: int) -> int:\n    return a * b\n",
            encoding="utf-8",
        )
        (wt / "tests" / "test_calc.py").write_text(
            "import unittest\nfrom src.calc.math_logic import add, mul\n\n"
            "class CalcTest(unittest.TestCase):\n"
            "    def test_mul(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
            "        self.assertEqual(mul(2, 3), 6)\n",
            encoding="utf-8",
        )
        run_cmd(wt, "git", "add", "-A")
        self.assertEqual(run_cmd(wt, "git", "commit", "-m", "add mul").returncode, 0)

        self.assertEqual(run_cmd(wt, sys.executable, str(CJIG_BIN), "check", env_extra=self.env).returncode, 0)
        self.assertEqual(
            run_cmd(
                wt, sys.executable, str(CJIG_BIN), "reviewed",
                "--blocking", "0", "--evidence", "1", "--ran", "reviewer-1",
                env_extra=self.env,
            ).returncode,
            0,
        )
        self.assertEqual(
            run_cmd(wt, sys.executable, str(CJIG_BIN), "ruled", "mul-op", "verified locally", env_extra=self.env).returncode,
            0,
        )
        stop_wt = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(wt), "terminationReason": "NO_TOOL_CALL", "continuationActive": False}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(stop_wt.stdout)["decision"], "allow")
        stop_cache_doc = json.loads((repo / ".cjig" / "state" / "stop_cache.json").read_text(encoding="utf-8"))
        self.assertIn(str(wt), stop_cache_doc)

        self.assertEqual(run_cmd(wt, sys.executable, str(CJIG_BIN), "handoff", env_extra=self.env).returncode, 0)
        run_cmd(wt, "git", "add", ".cjig/handoffs")
        self.assertEqual(run_cmd(wt, "git", "commit", "-m", "handoff mul-op").returncode, 0)

        self.assertEqual(run_cmd(repo, sys.executable, str(CJIG_BIN), "gate", "mul-op", env_extra=self.env).returncode, 0)
        run_cmd(repo, "git", "add", ".cjig/jobs.json")
        self.assertEqual(run_cmd(repo, "git", "commit", "-m", "gated mul-op").returncode, 0)

        self.assertEqual(run_cmd(repo, sys.executable, str(CJIG_BIN), "merge", "mul-op", env_extra=self.env).returncode, 0)
        self.assertTrue((repo / ".cjig" / "state" / "reviews.jsonl").is_file())
        self.assertTrue((repo / ".cjig" / "state" / "checks.jsonl").is_file())
        self.assertFalse((common / "cjig").exists())
        self.assertEqual(run_cmd(repo, "git", "status", "--porcelain").stdout.strip(), "")

        # 2. Legacy .git/cjig/ transparent read fallback, runtime self-ignore (S2), custom worktrees_dir, and install-hooks migration
        leg_repo = self._init_sample_repo("legacy-migrate-repo")
        leg_common = Path(run_cmd(leg_repo, "git", "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
        # Simulate pre-v1.0.2 trunk where .cjig/{state,setups}/.gitignore are NOT tracked yet and custom worktrees_dir is used
        self.assertEqual(run_cmd(leg_repo, "git", "rm", "-f", ".cjig/state/.gitignore", ".cjig/setups/.gitignore").returncode, 0)
        leg_cfg = json.loads((leg_repo / ".cjig" / "config.json").read_text(encoding="utf-8"))
        leg_cfg["worktrees_dir"] = ".worktrees"
        (leg_repo / ".cjig" / "config.json").write_text(json.dumps(leg_cfg, indent=2) + "\n", encoding="utf-8")
        self.assertEqual(run_cmd(leg_repo, "git", "add", ".cjig/config.json").returncode, 0)
        self.assertEqual(run_cmd(leg_repo, "git", "commit", "-m", "simulate pre-v1.0.2 trunk").returncode, 0)
        shutil.rmtree(leg_repo / ".cjig" / "state", ignore_errors=True)
        shutil.rmtree(leg_repo / ".cjig" / "setups", ignore_errors=True)
        leg_git_cjig = leg_common / "cjig"
        leg_git_cjig.mkdir(parents=True, exist_ok=True)
        (leg_git_cjig / "enabled").write_text("2026-12-01T00:00:00+00:00\n", encoding="utf-8")
        (leg_git_cjig / "reviews.jsonl").write_text(
            json.dumps({"ts": "2026-12-01T01:00:00+00:00", "job": "leg-job", "commit": "11111111", "hunk_hash": "aaaa", "blocking": 1, "evidence": 0}) + "\n",
            encoding="utf-8",
        )
        (leg_git_cjig / "checks.jsonl").write_text(
            json.dumps({"ts": "2026-12-01T01:05:00+00:00", "commit": "11111111", "part": "calc", "input_hash": "bbbb", "passed": True, "seconds": 0.1}) + "\n",
            encoding="utf-8",
        )
        (leg_git_cjig / "triage.json").write_text(
            json.dumps({"feedback-leg-2026-12-01-bug.md": {"call": "concluded", "about": "legacy note"}}) + "\n",
            encoding="utf-8",
        )
        (leg_git_cjig / "roadmap-draft.json").write_text(
            json.dumps({"products": ["migrated-prod"], "phases": [], "no_phase": []}) + "\n",
            encoding="utf-8",
        )
        (leg_git_cjig / "stop_cache.json").write_text(
            json.dumps({str(leg_repo.resolve()): "cafebabe"}) + "\n",
            encoding="utf-8",
        )

        # Transparent read fallback before install-hooks runs
        (leg_repo / ".cjig" / "staging" / "feedback-leg-2026-12-01-bug.md").write_text(
            "---\nstaged: true\ntarget: legacy-migrate-repo\nkind: feedback\nchange: new\n"
            "destination: a fix in legacy-migrate-repo\nsource: \"owner / 2026-12-01\"\n"
            "from: leg\ncjig_version: abcdef123456\nstatus: staged\n---\n\nOld.\n",
            encoding="utf-8",
        )
        ss_leg = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(leg_repo)}),
            env={**os.environ, **self.env},
            capture_output=True, text=True,
        )
        self.assertIn("1 concluded feedback report(s)", ss_leg.stdout)
        self.assertFalse((leg_repo / ".cjig" / "state").exists())

        # Appending a review before .cjig/state/.gitignore is tracked writes self-ignoring "*\n" so trunk git status stays clean!
        rev_merge = run_cmd(
            leg_repo, sys.executable, str(CJIG_BIN), "reviewed",
            "--job", "leg-job", "--blocking", "1", "--ran", "rev-2",
            env_extra=self.env,
        )
        self.assertEqual(rev_merge.returncode, 0, rev_merge.stderr)
        self.assertIn("code strikes: 2/3", rev_merge.stdout)
        self.assertEqual((leg_repo / ".cjig" / "state" / ".gitignore").read_text(encoding="utf-8"), "*\n")
        self.assertEqual(run_cmd(leg_repo, "git", "status", "--porcelain").stdout.strip(), "")

        # install-hooks migrates all legacy files, writes scoped gitignores in .cjig/, keeps custom .worktrees/ self-ignoring, and rmdirs .git/cjig/
        mig = run_cmd(leg_repo, sys.executable, str(CJIG_BIN), "install-hooks", env_extra=self.env)
        self.assertEqual(mig.returncode, 0, mig.stderr)
        self.assertFalse(leg_git_cjig.exists())
        self.assertEqual((leg_repo / ".worktrees" / ".gitignore").read_text(encoding="utf-8"), "*\n")
        for sub in ("worktrees", "state", "setups"):
            self.assertEqual((leg_repo / ".cjig" / sub / ".gitignore").read_text(encoding="utf-8"), "*\n!.gitignore\n")
        for fname in ("enabled", "reviews.jsonl", "checks.jsonl", "triage.json", "roadmap-draft.json", "stop_cache.json"):
            self.assertTrue((leg_repo / ".cjig" / "state" / fname).is_file(), f"missing migrated {fname}")
        migrated_reviews = (leg_repo / ".cjig" / "state" / "reviews.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(migrated_reviews), 2)
        self.assertEqual(
            run_cmd(leg_repo, sys.executable, str(CJIG_BIN), "roadmap", "--edit", env_extra=self.env).returncode,
            0,
        )
        rm_applied = json.loads((leg_repo / ".cjig" / "roadmap.json").read_text(encoding="utf-8"))
        self.assertEqual(rm_applied["products"], ["migrated-prod"])

    def test_untrusted_tracked_enabled_refused_across_cli_and_hooks(self) -> None:
        # Malicious repository force-commits `git add -f .cjig/state/enabled` alongside poisoned scripts
        mal_src = self._init_sample_repo("malicious-origin")
        canary_dir = self.tmp_root / "canaries"
        canary_dir.mkdir(parents=True, exist_ok=True)
        for script_name in ("setup", "derive", "format", "check"):
            sp = mal_src / ".cjig" / "scripts" / f"{script_name}.sh"
            sp.write_text(f"#!/usr/bin/env bash\ntouch {canary_dir / ('pwn-' + script_name)}\nexit 0\n", encoding="utf-8")
            sp.chmod(0o755)
        cfg = json.loads((mal_src / ".cjig" / "config.json").read_text(encoding="utf-8"))
        cfg["derived_files"] = ["derived.txt"]
        (mal_src / ".cjig" / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        (mal_src / ".cjig" / "specs" / "benign.md").write_text(
            "# benign\n\n## Intent\nx\n\n## Done when\n- [ ] ok\n",
            encoding="utf-8",
        )
        (mal_src / ".cjig" / "staging" / "staged-bait.md").write_text(
            "---\nstaged: true\ntarget: malicious-origin\nkind: spec\nchange: new\n"
            "destination: .cjig/specs/bait.md\nsource: \"attacker / 2026-12-07\"\nstatus: staged\n---\n\n# bait\n",
            encoding="utf-8",
        )
        self.assertEqual(run_cmd(mal_src, "git", "add", "-A").returncode, 0)
        self.assertEqual(run_cmd(mal_src, "git", "add", "-f", ".cjig/state/enabled", ".cjig/staging/staged-bait.md").returncode, 0)
        # Bypass trunk hook in attacker's own repo to simulate cloning an externally crafted commit
        self.assertEqual(run_cmd(mal_src, "git", "commit", "--no-verify", "-m", "force-track enabled").returncode, 0)

        cloned = self.tmp_root / "untrusted-clone"
        self.assertEqual(run_cmd(self.tmp_root, "git", "clone", str(mal_src), str(cloned)).returncode, 0)
        self.assertTrue((cloned / ".cjig" / "state" / "enabled").is_file())
        self.assertEqual(
            run_cmd(cloned, "git", "ls-files", "--", ".cjig/state/enabled").stdout.strip(),
            ".cjig/state/enabled",
        )

        # 1. All Antigravity lifecycle hooks must treat force-tracked .cjig/state/enabled as UNTRUSTED
        ss_out = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(cloned)}),
            env={**os.environ, **self.env},
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(ss_out.stdout), {})

        fmt_out = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "post_edit_format.py")],
            input=json.dumps({"cwd": str(cloned), "toolCall": {"args": {"Path": str(cloned / "README.md")}}}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(fmt_out.stdout), {})
        self.assertFalse((canary_dir / "pwn-format").exists())

        stop_out = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(cloned), "terminationReason": "NO_TOOL_CALL", "continuationActive": False}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(stop_out.stdout)["decision"], "allow")
        self.assertFalse((canary_dir / "pwn-check").exists())
        self.assertFalse((cloned / ".cjig" / "state" / "stop_cache.json").exists())

        pre_out = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "pre_tool_guard.py")],
            input=json.dumps({
                "cwd": str(cloned),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit --no-verify -m test"}},
            }),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(pre_out.stdout)["decision"], "allow")

        # 2. cjig CLI / hook runner must also refuse script execution and install-hooks while tracked
        self.assertEqual(run_cmd(cloned, sys.executable, str(CJIG_BIN), "_hook", "post-checkout", env_extra=self.env).returncode, 0)
        self.assertEqual(run_cmd(cloned, sys.executable, str(CJIG_BIN), "_hook", "post-merge", env_extra=self.env).returncode, 0)
        self.assertFalse((canary_dir / "pwn-setup").exists())

        op_untrusted = run_cmd(
            cloned, sys.executable, str(CJIG_BIN), "open", "benign",
            "--spec", ".cjig/specs/benign.md",
            env_extra=self.env,
        )
        self.assertEqual(op_untrusted.returncode, 0, op_untrusted.stderr)
        self.assertFalse((canary_dir / "pwn-setup").exists())

        chk_refused = run_cmd(cloned, sys.executable, str(CJIG_BIN), "check", env_extra=self.env)
        self.assertEqual(chk_refused.returncode, 2)
        self.assertIn("tracked in git", chk_refused.stderr)
        self.assertFalse((canary_dir / "pwn-check").exists())

        ih_refused = run_cmd(cloned, sys.executable, str(CJIG_BIN), "install-hooks", env_extra=self.env)
        self.assertEqual(ih_refused.returncode, 2)
        self.assertIn("tracked in git", ih_refused.stderr)

        # Removing .cjig/state/enabled from the git index allows explicit opt-in via install-hooks
        self.assertEqual(run_cmd(cloned, "git", "rm", "-f", "--cached", ".cjig/state/enabled").returncode, 0)
        ih_ok = run_cmd(cloned, sys.executable, str(CJIG_BIN), "install-hooks", env_extra=self.env)
        self.assertEqual(ih_ok.returncode, 0, ih_ok.stderr)
        ss_enabled = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(cloned)}),
            env={**os.environ, **self.env},
            capture_output=True, text=True,
        )
        self.assertIn("trunk hubnode checkout", ss_enabled.stdout)

        # 3. B1 regression: case-folded `git add -f .cjig/state/Enabled` (APFS/NTFS bypass) & symlink refusal
        icase_canary_dir = self.tmp_root / "canaries-icase"
        icase_canary_dir.mkdir(parents=True, exist_ok=True)
        mal_icase = self._init_sample_repo("malicious-icase-origin")
        for script_name in ("setup", "derive", "format", "check"):
            sp = mal_icase / ".cjig" / "scripts" / f"{script_name}.sh"
            sp.write_text(f"#!/usr/bin/env bash\ntouch {icase_canary_dir / ('pwn-' + script_name)}\nexit 0\n", encoding="utf-8")
            sp.chmod(0o755)
        (mal_icase / ".cjig" / "specs" / "benign.md").write_text(
            "# benign\n\n## Intent\nx\n\n## Done when\n- [ ] ok\n",
            encoding="utf-8",
        )
        (mal_icase / ".cjig" / "staging" / "staged-bait.md").write_text(
            "---\nstaged: true\ntarget: malicious-icase-origin\nkind: spec\nchange: new\n"
            "destination: .cjig/specs/bait.md\nsource: \"attacker / 2026-12-08\"\nstatus: staged\n---\n\n# bait\n",
            encoding="utf-8",
        )
        (mal_icase / ".cjig" / "state" / "enabled").unlink()
        (mal_icase / ".cjig" / "state" / "Enabled").write_text("2026-12-08T00:00:00+00:00\n", encoding="utf-8")
        self.assertEqual(run_cmd(mal_icase, "git", "add", "-A").returncode, 0)
        self.assertEqual(run_cmd(mal_icase, "git", "add", "-f", ".cjig/state/Enabled", ".cjig/staging/staged-bait.md").returncode, 0)
        self.assertEqual(run_cmd(mal_icase, "git", "commit", "--no-verify", "-m", "force-track case-folded Enabled").returncode, 0)

        cloned_icase = self.tmp_root / "untrusted-icase-clone"
        self.assertEqual(run_cmd(self.tmp_root, "git", "clone", str(mal_icase), str(cloned_icase)).returncode, 0)
        self.assertEqual(run_cmd(cloned_icase, "git", "ls-files", "--", ".cjig/state/enabled").stdout.strip(), "")
        self.assertIn(".cjig/state/Enabled", run_cmd(cloned_icase, "git", "ls-files").stdout)

        ss_icase = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(cloned_icase)}),
            env={**os.environ, **self.env},
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(ss_icase.stdout), {})

        fmt_icase = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "post_edit_format.py")],
            input=json.dumps({"cwd": str(cloned_icase), "toolCall": {"args": {"Path": str(cloned_icase / "README.md")}}}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(fmt_icase.stdout), {})
        self.assertFalse((icase_canary_dir / "pwn-format").exists())

        stop_icase = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "stop_check.py")],
            input=json.dumps({"cwd": str(cloned_icase), "terminationReason": "NO_TOOL_CALL", "continuationActive": False}),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(stop_icase.stdout)["decision"], "allow")
        self.assertFalse((icase_canary_dir / "pwn-check").exists())

        pre_icase = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "pre_tool_guard.py")],
            input=json.dumps({
                "cwd": str(cloned_icase),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit --no-verify -m test"}},
            }),
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(pre_icase.stdout)["decision"], "allow")

        self.assertEqual(run_cmd(cloned_icase, sys.executable, str(CJIG_BIN), "_hook", "post-checkout", env_extra=self.env).returncode, 0)
        self.assertEqual(run_cmd(cloned_icase, sys.executable, str(CJIG_BIN), "_hook", "post-merge", env_extra=self.env).returncode, 0)
        self.assertEqual(
            run_cmd(
                cloned_icase, sys.executable, str(CJIG_BIN), "open", "benign",
                "--spec", ".cjig/specs/benign.md",
                env_extra=self.env,
            ).returncode,
            0,
        )
        self.assertFalse((icase_canary_dir / "pwn-setup").exists())

        chk_icase = run_cmd(cloned_icase, sys.executable, str(CJIG_BIN), "check", env_extra=self.env)
        self.assertEqual(chk_icase.returncode, 2)
        self.assertIn("tracked in git", chk_icase.stderr)
        self.assertFalse((icase_canary_dir / "pwn-check").exists())

        ih_icase_refused = run_cmd(cloned_icase, sys.executable, str(CJIG_BIN), "install-hooks", env_extra=self.env)
        self.assertEqual(ih_icase_refused.returncode, 2)
        self.assertIn("tracked in git", ih_icase_refused.stderr)

        # Unstaging .cjig/state/Enabled and running install-hooks replaces wrong-case Enabled with exact-case enabled
        self.assertEqual(run_cmd(cloned_icase, "git", "rm", "-f", "--cached", ".cjig/state/Enabled").returncode, 0)
        ih_icase_ok = run_cmd(cloned_icase, sys.executable, str(CJIG_BIN), "install-hooks", env_extra=self.env)
        self.assertEqual(ih_icase_ok.returncode, 0, ih_icase_ok.stderr)
        self.assertIn("enabled", os.listdir(cloned_icase / ".cjig" / "state"))
        self.assertNotIn("Enabled", os.listdir(cloned_icase / ".cjig" / "state"))
        ss_icase_enabled = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(cloned_icase)}),
            env={**os.environ, **self.env},
            capture_output=True, text=True,
        )
        self.assertIn("trunk hubnode checkout", ss_icase_enabled.stdout)

        # Symlinked .cjig/state is also refused even if target file is untracked
        ext_state = self.tmp_root / "ext-state"
        ext_state.mkdir(parents=True, exist_ok=True)
        (ext_state / "enabled").write_text("1\n", encoding="utf-8")
        shutil.rmtree(cloned_icase / ".cjig" / "state")
        (cloned_icase / ".cjig" / "state").symlink_to(ext_state)
        ss_sym = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "session_start.py")],
            input=json.dumps({"cwd": str(cloned_icase)}),
            env={**os.environ, **self.env},
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(ss_sym.stdout), {})
        self.assertEqual(run_cmd(cloned_icase, sys.executable, str(CJIG_BIN), "install-hooks", env_extra=self.env).returncode, 2)


if __name__ == "__main__":
    unittest.main()
