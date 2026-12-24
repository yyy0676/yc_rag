import json
import shutil
import stat
import unittest
import zipfile
from pathlib import Path

from support import WorkspaceTestCase, build_zip

from yc_rag.config import ConfigStore
from yc_rag.errors import ConflictError, ValidationError
from yc_rag.skills import SkillExecutionError, SkillManager, parse_skill_document
from yc_rag.tools import mcp_tool_name, skill_tool_name


class SkillParsingTests(unittest.TestCase):
    def test_parse_frontmatter_with_quotes_and_colons(self) -> None:
        fields, body = parse_skill_document(
            '\ufeff---\r\nname: "demo"\r\ndescription: \'A skill: with colon\'\r\nversion: 2.0.0\r\n---\r\n\r\n# Body\r\n\r\nUse it.\r\n'
        )
        self.assertEqual(fields["name"], "demo")
        self.assertEqual(fields["description"], "A skill: with colon")
        self.assertEqual(fields["version"], "2.0.0")
        self.assertEqual(body, "# Body\n\nUse it.")

    def test_parse_rejects_missing_frontmatter(self) -> None:
        with self.assertRaises(ValueError):
            parse_skill_document("# No frontmatter")
        with self.assertRaises(ValueError):
            parse_skill_document("---\nname: demo\n")
        with self.assertRaises(ValueError):
            parse_skill_document("---\nname demo\n---\nbody")

    def test_tool_name_sanitising_and_limits(self) -> None:
        self.assertEqual(skill_tool_name("echo"), "skill_echo")
        self.assertEqual(skill_tool_name("Echo"), "skill_echo")
        self.assertEqual(mcp_tool_name("demo", "echo"), "mcp__demo__echo")
        dashed = skill_tool_name("my-skill")
        self.assertTrue(dashed.startswith("skill_my_skill_"))
        self.assertLessEqual(len(dashed), 64)
        self.assertNotEqual(skill_tool_name("my-skill"), skill_tool_name("my_skill"))
        long_name = skill_tool_name("a" * 100)
        self.assertLessEqual(len(long_name), 64)
        self.assertNotEqual(long_name, skill_tool_name("a" * 99))
        unicode_name = skill_tool_name("技能")
        self.assertRegex(unicode_name, r"^[A-Za-z0-9_]{1,64}$")
        self.assertTrue(unicode_name.startswith("skill_"))
        self.assertLessEqual(len(mcp_tool_name("服务" * 20, "工具" * 20)), 64)


def write_skill(directory: Path, *, name: str, description: str = "desc", slash: str | None = None, version: str = "1.0.0", entry: str | None = None, body: str = "") -> None:
    directory.mkdir(parents=True, exist_ok=True)
    lines = ["---", f"name: {name}", f"description: {description}", f"version: {version}"]
    if slash is not None:
        lines.append(f"slash: {slash}")
    if entry is not None:
        lines.append(f"entry: {entry}")
    lines.extend(["---", "", body])
    (directory / "SKILL.md").write_text("\n".join(lines), encoding="utf-8")


class SkillManagerTests(WorkspaceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.skills_dir = self.root / "skills"
        self.skills_dir.mkdir()
        self.store = ConfigStore(self.root / "data" / "config.json")
        self.manager = SkillManager(self.skills_dir, self.store)

    def test_discover_default_slash_and_public_payloads(self) -> None:
        write_skill(self.skills_dir / "hello", name="Hello Skill", description="Say hi", body="Be friendly.")
        listing = self.manager.list_public()
        self.assertEqual(listing["errors"], [])
        self.assertEqual(len(listing["skills"]), 1)
        item = listing["skills"][0]
        self.assertEqual(item["id"], "hello")
        self.assertEqual(item["slash"], "/hello")
        self.assertEqual(item["version"], "1.0.0")
        self.assertEqual(item["kind"], "prompt")
        self.assertTrue(item["enabled"])
        self.assertNotIn("body", item)
        self.assertNotIn("content", item)
        detail = self.manager.get_public("hello")
        self.assertEqual(detail["body"], "Be friendly.")
        self.assertIn("name: Hello Skill", detail["content"])

    def test_invalid_skills_are_reported_without_crashing(self) -> None:
        (self.skills_dir / "broken").mkdir()
        (self.skills_dir / "broken" / "SKILL.md").write_text("not frontmatter", encoding="utf-8")
        write_skill(self.skills_dir / "escape", name="escape", entry="../outside.py", body="")
        write_skill(self.skills_dir / "missing", name="missing", entry="missing.py", body="")
        write_skill(self.skills_dir / "empty_prompt", name="empty_prompt", body="   ")
        listing = self.manager.list_public()
        self.assertEqual(listing["skills"], [])
        directories = {error["directory"] for error in listing["errors"]}
        self.assertEqual(directories, {"broken", "escape", "missing", "empty_prompt"})
        self.assertTrue(all(error["error"] for error in listing["errors"]))

    def test_duplicate_slash_is_reported(self) -> None:
        write_skill(self.skills_dir / "a", name="a", slash="/same", body="A")
        write_skill(self.skills_dir / "b", name="b", slash="/same", body="B")
        listing = self.manager.list_public()
        self.assertEqual([item["id"] for item in listing["skills"]], ["a"])
        self.assertEqual(listing["errors"][0]["directory"], "b")
        self.assertIn("冲突", listing["errors"][0]["error"])

    def test_script_execution_uses_stdin_json_skill_root_cwd_and_stdout(self) -> None:
        directory = self.skills_dir / "runner"
        write_skill(directory, name="runner", entry="scripts/main.py", body="Runs a script.")
        (directory / "scripts").mkdir()
        (directory / "marker.txt").write_text("root-marker", encoding="utf-8")
        (directory / "scripts" / "main.py").write_text(
            "import json, os, sys\n"
            "payload = json.loads(sys.stdin.read())\n"
            "marker = open('marker.txt', encoding='utf-8').read().strip()\n"
            "print(payload['input'] + '|' + marker + '|' + os.path.basename(os.getcwd()))\n",
            encoding="utf-8",
        )
        output = self.manager.execute("runner", "你好 skript")
        self.assertEqual(output, "你好 skript|root-marker|runner")

    def test_script_errors_and_timeout_are_readable(self) -> None:
        failing = self.skills_dir / "failing"
        write_skill(failing, name="failing", entry="main.py")
        (failing / "main.py").write_text("import sys\nprint('traceback detail', file=sys.stderr)\nsys.exit(3)\n", encoding="utf-8")
        with self.assertRaises(SkillExecutionError) as context:
            self.manager.execute("failing", "x")
        self.assertIn("退出码 3", str(context.exception))
        self.assertIn("traceback detail", str(context.exception))

        slow = self.skills_dir / "slow"
        write_skill(slow, name="slow", entry="main.py")
        (slow / "main.py").write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
        with self.assertRaises(SkillExecutionError) as context:
            self.manager.execute("slow", "x", timeout=0.2)
        self.assertIn("超时", str(context.exception))

        silent = self.skills_dir / "silent"
        write_skill(silent, name="silent", entry="main.py")
        (silent / "main.py").write_text("pass\n", encoding="utf-8")
        self.assertEqual(self.manager.execute("silent", ""), "技能运行完成，但没有输出。")

    def test_disable_persists_and_blocks_execution(self) -> None:
        directory = self.skills_dir / "echo_local"
        write_skill(directory, name="echo_local", entry="main.py")
        (directory / "main.py").write_text("print('local')\n", encoding="utf-8")
        updated = self.manager.set_enabled("echo_local", False)
        self.assertFalse(updated["enabled"])
        self.assertIn("echo_local", self.store.read()["disabled_skills"])
        self.assertFalse(self.manager.list_public()["skills"][0]["enabled"])
        with self.assertRaises(SkillExecutionError) as context:
            self.manager.execute("echo_local", "x")
        self.assertIn("已停用", str(context.exception))
        self.manager.set_enabled("echo_local", True)
        self.assertTrue(self.manager.execute("echo_local", "x") == "local")
        with self.assertRaises(Exception):
            self.manager.set_enabled("missing", False)

    def test_delete_only_removes_skill_directory(self) -> None:
        directory = self.skills_dir / "temp_skill"
        write_skill(directory, name="temp_skill", body="Temp")
        marker = self.root / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        self.manager.delete("temp_skill")
        self.assertFalse(directory.exists())
        self.assertTrue(marker.exists())
        with self.assertRaises(Exception):
            self.manager.delete("temp_skill")
        with self.assertRaises(Exception):
            self.manager.delete("../skills")

    def test_install_zip_valid_and_rejects_zip_slip(self) -> None:
        skill_md = "---\nname: zipped_skill\ndescription: From a ZIP\nslash: /zipped_skill\nversion: 1.2.3\nentry: main.py\n---\n\nZIP skill.\n"
        archive = build_zip({"zipped_skill/SKILL.md": skill_md, "zipped_skill/main.py": "import sys\nprint('zip-output:' + sys.stdin.read())\n"})
        installed = self.manager.install_zip(archive)
        self.assertEqual(installed["id"], "zipped_skill")
        self.assertEqual(installed["version"], "1.2.3")
        self.assertEqual(installed["kind"], "script")
        self.assertEqual(self.manager.execute("zipped_skill", "z"), 'zip-output:{"input": "z"}')
        with self.assertRaises(ConflictError):
            self.manager.install_zip(archive)

        evil = build_zip({"../evil.txt": "bad", "SKILL.md": skill_md})
        with self.assertRaises(ValidationError) as context:
            self.manager.install_zip(evil)
        self.assertIn("路径穿越", str(context.exception))
        self.assertFalse((self.root / "evil.txt").exists())
        self.assertFalse((self.skills_dir / "evil.txt").exists())

        absolute = build_zip({"/abs.txt": "bad", "SKILL.md": skill_md})
        with self.assertRaises(ValidationError):
            self.manager.install_zip(absolute)

        before = {entry.name for entry in self.skills_dir.iterdir()}
        missing_entry = build_zip({"bad_skill/SKILL.md": "---\nname: bad_skill\ndescription: bad\nentry: missing.py\n---\nbody"})
        with self.assertRaises(ValidationError):
            self.manager.install_zip(missing_entry)
        self.assertEqual({entry.name for entry in self.skills_dir.iterdir()}, before)

    def test_install_zip_detects_slash_conflict_and_symlink(self) -> None:
        write_skill(self.skills_dir / "existing", name="existing", slash="/shared", body="Existing")
        conflict = build_zip({"other_skill/SKILL.md": "---\nname: other_skill\ndescription: Other\nslash: /shared\n---\n\nBody"})
        with self.assertRaises(ConflictError):
            self.manager.install_zip(conflict)

        import io
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("symlink_skill/SKILL.md", "---\nname: symlink_skill\ndescription: Symlink\n---\n\nBody")
            info = zipfile.ZipInfo("symlink_skill/link.txt")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "../../outside.txt")
        with self.assertRaises(ValidationError) as context:
            self.manager.install_zip(buffer.getvalue())
        self.assertIn("符号链接", str(context.exception))

    def test_install_root_level_zip_uses_frontmatter_name(self) -> None:
        archive = build_zip({"SKILL.md": "---\nname: root_skill\ndescription: Root level\n---\n\nRoot body.", "extra.txt": "data"})
        installed = self.manager.install_zip(archive)
        self.assertEqual(installed["id"], "root_skill")
        self.assertEqual(self.manager.get_public("root_skill")["body"], "Root body.")
        self.assertTrue((self.skills_dir / "root_skill" / "extra.txt").is_file())


if __name__ == "__main__":
    unittest.main()
