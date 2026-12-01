#!/usr/bin/env python3
"""Zero-network unit tests for dotfiles-sync/scripts/sync.py."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parent / "sync.py"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _run_sync(repo: Path, pi: Path, gemini: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        "-B",
        str(SCRIPT),
        "--repo",
        str(repo),
        "--pi-dir",
        str(pi),
        "--gemini-dir",
        str(gemini),
        "--no-audit",
        "--skip-npm",
        *extra,
    ]
    return subprocess.run(cmd, capture_output=True, text=True)


class TestDotfilesSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.repo = root / "repo"
        self.pi = root / "pi_agent"
        self.gemini = root / "gemini_skills"

        agent = self.repo / "pi-agent" / "Pi_Config" / "agent"
        _write(agent / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\n---\n# Alpha v1\n")
        _write(agent / "skills" / "alpha" / "scripts" / "__pycache__" / "junk.pyc", "bad")
        _write(agent / "skills" / "beta" / "SKILL.md", "---\nname: beta\n---\n# Beta v1\n")
        _write(agent / "extensions" / "ext.ts", "export const v = 1;\n")
        _write(agent / "prompts" / "p.md", "prompt\n")
        _write(agent / "APPEND_SYSTEM.md", "system\n")
        _write(agent / "settings.json", '{"theme": "dark"}\n')
        _write(agent / "npm" / "package.json", '{"name": "pi-ext"}\n')
        _write(agent / "npm" / "node_modules" / "pkg" / "index.js", "skip me")

        # Seed runtime-only files that must NEVER be deleted
        _write(self.pi / "auth.json", '{"token": "keep"}\n')
        _write(self.pi / "sessions" / "s1.jsonl", "{}\n")
        _write(self.pi / "npm" / "node_modules" / "live" / "index.js", "keep live")
        _write(self.pi / "npm" / "package-lock.json", "{}")
        # Seed a stale file inside a skill folder that MUST be pruned on mirror
        _write(self.gemini / "alpha" / "stale_old.md", "old")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_check_detects_drift_then_full_push_syncs_and_preserves_runtime_state(self) -> None:
        chk = _run_sync(self.repo, self.pi, self.gemini, "--check", "--json")
        self.assertEqual(chk.returncode, 1)
        data = json.loads(chk.stdout)
        self.assertFalse(data["in_sync"])
        self.assertIn("gemini:skills/alpha/stale_old.md", data["deleted"])

        push = _run_sync(self.repo, self.pi, self.gemini, "--json")
        self.assertEqual(push.returncode, 0, push.stderr)
        pdata = json.loads(push.stdout)
        self.assertIn("gemini:skills/alpha/stale_old.md", pdata["deleted"])

        # Runtime-only files preserved; excluded caches never copied
        self.assertTrue((self.pi / "auth.json").is_file())
        self.assertTrue((self.pi / "sessions" / "s1.jsonl").is_file())
        self.assertTrue((self.pi / "npm" / "node_modules" / "live" / "index.js").is_file())
        self.assertFalse((self.pi / "npm" / "node_modules" / "pkg").exists())
        self.assertFalse((self.pi / "skills" / "alpha" / "scripts" / "__pycache__").exists())
        self.assertFalse((self.gemini / "alpha" / "stale_old.md").exists())

        # Subsequent --check is 100% clean
        chk2 = _run_sync(self.repo, self.pi, self.gemini, "--check", "--json")
        self.assertEqual(chk2.returncode, 0, chk2.stdout)
        self.assertTrue(json.loads(chk2.stdout)["in_sync"])

    def test_single_skill_push_and_reverse_pull(self) -> None:
        res = _run_sync(self.repo, self.pi, self.gemini, "--skill", "alpha")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((self.pi / "skills" / "alpha" / "SKILL.md").is_file())
        self.assertTrue((self.gemini / "alpha" / "SKILL.md").is_file())
        self.assertFalse((self.pi / "skills" / "beta").exists())

        # Simulate editing live Pi skill and pulling back into dotfiles
        _write(self.pi / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\n---\n# Alpha live edit\n")
        pull_chk = _run_sync(self.repo, self.pi, self.gemini, "--pull", "--check", "--skill", "alpha", "--json")
        self.assertEqual(pull_chk.returncode, 1)
        self.assertIn("repo:skills/alpha/SKILL.md", json.loads(pull_chk.stdout)["updated"])

        pull = _run_sync(self.repo, self.pi, self.gemini, "--pull", "--skill", "alpha")
        self.assertEqual(pull.returncode, 0, pull.stderr)
        repo_text = (self.repo / "pi-agent" / "Pi_Config" / "agent" / "skills" / "alpha" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("Alpha live edit", repo_text)


if __name__ == "__main__":
    unittest.main()
