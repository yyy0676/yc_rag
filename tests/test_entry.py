import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_ROOT = REPO_ROOT / "yc_rag"
if str(SKILLS_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILLS_ROOT))

from yc_rag.skills import skill_command


class FrozenSkillEntryTests(unittest.TestCase):
    def test_run_skill_flag_executes_python_entry_from_stdin(self) -> None:
        entry = REPO_ROOT / "skills" / "echo" / "main.py"
        completed = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "yc_rag", "--run-skill", str(entry)],
            input=json.dumps({"input": "冬天来了"}, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=str(REPO_ROOT),
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "Echo: 冬天来了")
        self.assertNotIn("YC-RAG 本地知识助手已启动", completed.stdout)

    def test_run_skill_flag_reports_missing_script(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "yc_rag", "--run-skill", str(REPO_ROOT / "skills" / "no_such_script.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=str(REPO_ROOT),
            timeout=30,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("找不到技能脚本", completed.stderr)

    def test_skill_command_prefers_system_python_when_frozen(self) -> None:
        entry = REPO_ROOT / "skills" / "echo" / "main.py"
        self.assertEqual(skill_command(entry), [sys.executable, str(entry)])
        sys.frozen = True
        try:
            with patch.dict(os.environ, {"YC_RAG_PYTHON": r"C:\custom\python.exe"}):
                self.assertEqual(skill_command(entry), [r"C:\custom\python.exe", str(entry)])
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("YC_RAG_PYTHON", None)
                with patch("yc_rag.skills.shutil.which", return_value=r"C:\PATH\python.exe"):
                    self.assertEqual(skill_command(entry), [r"C:\PATH\python.exe", str(entry)])
                with patch("yc_rag.skills.shutil.which", return_value=None):
                    self.assertEqual(skill_command(entry), [sys.executable, "--run-skill", str(entry)])
        finally:
            del sys.frozen


if __name__ == "__main__":
    unittest.main()
