"""All three entry points must ship the same version of the shared protocol."""
import hashlib
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODEX = ROOT / "plugins/codex-sci-loop/scripts"
OPENCODE = ROOT / "plugins/long-conversation-loop/exchange"
SKILL = ROOT / "skills/project-loop"


class DistributionParity(unittest.TestCase):
    def test_packaged_protocol(self):
        skill_pin = json.loads((SKILL / "upstream.json").read_text(encoding="utf-8"))
        required = {"exchange.py", "project_loop.py", "project_store.py", "worktree_links.py", "project_mcp.py"}
        self.assertEqual(set(skill_pin["files"]), required)
        for name, reference in skill_pin["files"].items():
            with self.subTest(script=name):
                canonical = (CODEX / name).read_bytes()
                self.assertEqual(hashlib.sha256(canonical).hexdigest(), reference["sha256"])
                self.assertEqual((SKILL / "scripts" / name).read_bytes(), canonical)
                if name != "project_mcp.py":
                    self.assertEqual((OPENCODE / name).read_bytes(), canonical)
        for name in ("upstream.json", "project-upstream.json"):
            pin = json.loads((OPENCODE / name).read_text(encoding="utf-8"))
            self.assertEqual(pin["revision"], skill_pin["revision"])


if __name__ == "__main__":
    unittest.main()
